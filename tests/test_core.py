"""Pruebas sin red: parser, detección de cambios, horario y correo."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.config import Settings
from app.monitor import en_horario
from app.notify import render_novedades
from app.siugj_client import (Instancia, Item, clean_text, decode_body, loose_json, parse_actuaciones,
                              parse_tree)
from app.store import Store

# Fragmentos sintéticos con la misma forma que las respuestas de SIUGJ.
TREE = ('[{"id":"e_616739","text":"11001000000020240000100","expediente":"11001000000020240000100",'
        '"idExpediente":"100","tipo":"3","leaf":false,expanded:true,"tipoCarpeta":"1",cls:"x",'
        '"children":[{"id":"e_100","text":"Cuadernos","expediente":"11001000000020240000100",'
        '"idExpediente":"100","tipo":"3","children":[]},'
        '{"id":"d2","tipo":"2","juzgado":"TRIBUNAL X","text":"TRIBUNAL X","children":['
        '{"id":"e_200","text":"11001000000020240000101","expediente":"11001000000020240000101",'
        '"idExpediente":"200","tipo":"3","children":[]}],expanded:true}]}]')

ACTS = ('{"numReg":"2","registros":[{"idRegistro":"1","fechaActuacion":"2026-03-01 10:00:00",'
        '"actuacion":"[810] NOTIFICACI&Oacute;N ENVIADA","anotacion":"Folio: 1, Asunto: X<br>Dest: <br><br>A"},'
        '{"idRegistro":"2","fechaActuacion":"2026-03-02 10:00:00","actuacion":"AUTO","anotacion":""}]}')


def settings(tmp_path: Path) -> Settings:
    return Settings("u", "p", "smtp", 587, "", "", "a@b.c", ["a@b.c"], tmp_path)


def test_loose_json_no_toca_texto_dentro_de_cadenas():
    data = loose_json('{a:1,"b":"x, Asunto: y",c:{d:true}}')
    assert data == {"a": 1, "b": "x, Asunto: y", "c": {"d": True}}


def test_decode_body_latin1():
    assert decode_body("ACCIÓN".encode("latin-1")) == "ACCIÓN"
    assert decode_body("ACCIÓN".encode("utf-8")) == "ACCIÓN"


def test_clean_text():
    assert clean_text("Folio: 1<br>Dest: <br><br>A &amp; B") == "Folio: 1\nDest:\nA & B"


def test_parse_tree_deduplica_y_toma_instancias_superiores():
    insts = parse_tree(loose_json(TREE), "LABORAL", "JUZGADO 1")
    assert [(i.cup, i.despacho) for i in insts] == [
        ("11001000000020240000100", "JUZGADO 1"),
        ("11001000000020240000101", "TRIBUNAL X"),
    ]


def test_parse_actuaciones():
    items = parse_actuaciones(loose_json(ACTS))
    assert items[0].titulo == "[810] NOTIFICACIÓN ENVIADA"
    assert items[0].detalle == "Folio: 1, Asunto: X\nDest:\nA"


def _inst(estado="Activo", items=()):
    return Instancia("C1", "1", "JUZGADO 1", "LABORAL", estado=estado, items=list(items))


def test_store_linea_base_y_novedades(tmp_path):
    st = Store(tmp_path / "db.sqlite")
    a1 = Item("actuacion", "1", "2026-01-01", "A1")
    r = st.aplicar_snapshot([_inst(items=[a1])])
    assert r.linea_base and r.novedades == []

    r = st.aplicar_snapshot([_inst(items=[a1])])
    assert not r.linea_base and r.novedades == []

    a2 = Item("actuacion", "2", "2026-01-02", "A2")
    d1 = Item("documento", "9", "2026-01-02", "auto.pdf")
    r = st.aplicar_snapshot([_inst("Cerrado", [a1, a2, d1]),
                             Instancia("C2", "2", "TRIBUNAL", "LABORAL", estado="Activo")])
    tipos = sorted(n.tipo for n in r.novedades)
    assert tipos == ["actuacion", "documento", "estado", "instancia_nueva"]


def test_store_respuesta_vacia_es_error(tmp_path):
    st = Store(tmp_path / "db.sqlite")
    st.aplicar_snapshot([_inst()])
    with pytest.raises(ValueError):
        st.aplicar_snapshot([])


@pytest.mark.parametrize("fecha,esperado", [
    ("2026-12-07 08:00", True),   # lunes
    ("2026-12-11 18:30", True),   # viernes, hora 18
    ("2026-12-11 19:00", False),
    ("2026-12-07 07:59", False),
    ("2026-12-12 10:00", False),  # sábado
])
def test_en_horario(tmp_path, fecha, esperado):
    m = datetime.strptime(fecha, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("America/Bogota"))
    assert en_horario(settings(tmp_path), m) is esperado


def test_render_correo_escapa_html():
    from app.store import Novedad
    asunto, texto, cuerpo = render_novedades(
        [Novedad("actuacion", "C1", "J1", "2026-01-01", "<b>AUTO</b>", "línea 1\nlínea 2")], "hoy")
    assert asunto == "SIUGJ: 1 novedad · 1 actuación en 1 proceso"
    assert "&lt;b&gt;AUTO&lt;/b&gt;" in cuerpo and "línea 1<br>línea 2" in cuerpo
    assert "<b>AUTO</b>" in texto
