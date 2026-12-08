"""Pruebas sin red de los PDF adjuntos."""
from app.adjuntos import MB, preparar_adjuntos
from app.config import Settings
from app.notify import build_message, render_novedades
from app.siugj_client import Instancia, Item, parse_adjuntos
from app.store import Novedad, Store

PDF = b"%PDF-1.5 contenido"


def test_parse_adjuntos():
    detalle = ("Folio: 1, Asunto: SIUGJ- Comunicación\nDestinatarios:\nX (x@y.co)\n"
               "Documentos Adjuntos:\n13AutoQueCalifica.pdf\nAnexo 2.PDF")
    assert parse_adjuntos(detalle) == ["13AutoQueCalifica.pdf", "Anexo 2.PDF"]
    assert parse_adjuntos("Sin adjuntos") == []


def test_store_relaciona_pdf_de_documentos_y_actuaciones(tmp_path):
    st = Store(tmp_path / "db.sqlite")
    st.aplicar_snapshot([Instancia("C1", "1", "J1", "L")])  # línea base
    doc_pdf = Item("documento", "10", "2026-01-02", "13Auto.pdf", tamano=1000)
    doc_xls = Item("documento", "11", "2026-01-02", "indice.xls", tamano=500)
    act = Item("actuacion", "20", "2026-01-02", "[810] NOTIFICACIÓN",
               adjuntos=["13auto.PDF", "falta.pdf", "hoja.xls"])
    otro = Instancia("C2", "2", "T1", "L", items=[Item("documento", "30", "2026-01-01", "falta.pdf", tamano=9)])
    r = st.aplicar_snapshot([Instancia("C1", "1", "J1", "L", items=[doc_pdf, doc_xls, act]), otro])
    por_tipo = {(n.tipo, n.cup, n.titulo): n.adjuntos for n in r.novedades}
    assert por_tipo[("documento", "C1", "13Auto.pdf")] == [{"id": "10", "nombre": "13Auto.pdf", "tamano": 1000}]
    assert por_tipo[("documento", "C1", "indice.xls")] == []
    assert por_tipo[("actuacion", "C1", "[810] NOTIFICACIÓN")] == [
        {"id": "10", "nombre": "13Auto.pdf", "tamano": 1000},      # misma instancia, sin importar mayúsculas
        {"id": "30", "nombre": "falta.pdf", "tamano": 9},          # encontrado en otra instancia
    ]


class FakeClient:
    def __init__(self, archivos):
        self.archivos, self.descargas = archivos, []

    def descargar_documento(self, id_doc):
        self.descargas.append(id_doc)
        datos = self.archivos[id_doc]
        if isinstance(datos, Exception):
            raise datos
        return datos, "application/pdf"


def _nov(*refs):
    return Novedad("actuacion", "C1", "J1", adjuntos=[{"id": i, "nombre": n, "tamano": t} for i, n, t in refs])


def test_preparar_adjuntos_limites_y_errores():
    client = FakeClient({"1": PDF, "2": PDF, "3": b"<html>error", "4": RuntimeError("red"), "5": PDF})
    novs = [
        _nov(("1", "a.pdf", 100), ("2", "grande.pdf", 11 * MB)),
        _nov(("1", "a.pdf", 100), ("3", "html.pdf", 50), ("4", "red.pdf", 50), ("", "nofound.pdf", 0)),
        _nov(("5", "a.pdf", 100)),  # mismo nombre, otro documento → nombre único
    ]
    adj, estado = preparar_adjuntos(client, novs, max_archivo_mb=10, max_total_mb=15)
    assert [a.nombre for a in adj] == ["a.pdf", "a (2).pdf"]
    assert client.descargas == ["1", "3", "4", "5"]  # sin repetir "1" ni bajar el grande
    assert estado["grande.pdf"].startswith("no adjuntado: pesa 11.0 MB")
    assert estado["html.pdf"] == "no adjuntado: el sitio no devolvió un PDF"
    assert estado["red.pdf"] == "no adjuntado: falló la descarga"
    assert estado["nofound.pdf"] == "no se encontró en el expediente"


def test_preparar_adjuntos_limite_total():
    client = FakeClient({"1": PDF, "2": PDF})
    adj, estado = preparar_adjuntos(client, [_nov(("1", "a.pdf", 6 * MB), ("2", "b.pdf", 6 * MB))],
                                    max_archivo_mb=10, max_total_mb=10)
    assert [a.nombre for a in adj] == ["a.pdf"]
    assert estado["b.pdf"] == "no adjuntado: se superaría el tamaño máximo del correo"


def test_correo_con_adjuntos(tmp_path):
    s = Settings("u", "p", "smtp", 587, "", "", "de@x.co", ["para@x.co"], tmp_path)
    nov = _nov(("1", "auto.pdf", 10), ("2", "grande.pdf", 99))
    estado = {"auto.pdf": "adjunto", "grande.pdf": "no adjuntado: pesa 20.0 MB (máx. 10 MB)"}
    asunto, texto, cuerpo = render_novedades([nov], "hoy", estado)
    assert asunto.endswith("(1 PDF adjunto)")
    assert "PDF: auto.pdf (adjunto)" in texto and "grande.pdf (no adjuntado" in texto
    from app.adjuntos import Adjunto
    msg = build_message(s, asunto, texto, cuerpo, [Adjunto("auto.pdf", PDF)])
    partes = [p for p in msg.iter_attachments()]
    assert [(p.get_filename(), p.get_content_type(), p.get_content()) for p in partes] == [
        ("auto.pdf", "application/pdf", PDF)]
