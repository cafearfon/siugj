"""Persistencia en SQLite y detección de novedades."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .siugj_client import Instancia, Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS instancias (
    cup TEXT PRIMARY KEY,
    id_expediente TEXT NOT NULL,
    despacho TEXT,
    especialidad TEXT,
    estado TEXT,
    datos TEXT,
    primera_vez TEXT NOT NULL,
    ultima_vez TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    kind TEXT NOT NULL,
    cup TEXT NOT NULL,
    item_id TEXT NOT NULL,
    fecha TEXT,
    titulo TEXT,
    detalle TEXT,
    detectado TEXT NOT NULL,
    PRIMARY KEY (kind, cup, item_id)
);
CREATE INDEX IF NOT EXISTS idx_items_detectado ON items(detectado);
CREATE TABLE IF NOT EXISTS ejecuciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inicio TEXT NOT NULL,
    fin TEXT,
    origen TEXT,
    ok INTEGER,
    novedades INTEGER DEFAULT 0,
    correo_enviado INTEGER DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    clave TEXT PRIMARY KEY,
    valor TEXT
);
"""


def now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class Novedad:
    tipo: str  # instancia_nueva | actuacion | documento | estado
    cup: str
    despacho: str
    fecha: str = ""
    titulo: str = ""
    detalle: str = ""
    # Documentos PDF relacionados: [{"id": idDocumento, "nombre": archivo, "tamano": bytes}]
    adjuntos: list[dict] = field(default_factory=list)


def es_pdf(nombre: str) -> bool:
    return nombre.lower().endswith(".pdf")


def _indice_documentos(instancias: list[Instancia]) -> dict[str, list[tuple[str, Item]]]:
    """nombre de archivo (minúsculas) → [(cup, documento)] de todas las instancias."""
    indice: dict[str, list[tuple[str, Item]]] = {}
    for inst in instancias:
        for it in inst.items:
            if it.kind == "documento":
                indice.setdefault(it.titulo.lower(), []).append((inst.cup, it))
    return indice


def _adjuntos_de(item: Item, cup: str, indice) -> list[dict]:
    """PDF asociados a una novedad: el propio documento o los citados por la actuación."""
    if item.kind == "documento":
        return [{"id": item.item_id, "nombre": item.titulo, "tamano": item.tamano}] if es_pdf(item.titulo) else []
    out = []
    for nombre in item.adjuntos:
        if not es_pdf(nombre):
            continue
        candidatos = indice.get(nombre.lower(), [])
        # Preferir el documento de la misma instancia; si no, el de otra instancia del proceso.
        elegido = next((d for c, d in candidatos if c == cup), candidatos[0][1] if candidatos else None)
        if elegido:
            out.append({"id": elegido.item_id, "nombre": elegido.titulo, "tamano": elegido.tamano})
        else:
            out.append({"id": "", "nombre": nombre, "tamano": 0})  # citado pero no encontrado
    return out


@dataclass
class Resultado:
    linea_base: bool = False
    novedades: list[Novedad] = field(default_factory=list)


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # ---------------------------------------------------------------- meta
    def get_meta(self, clave: str, default: str = "") -> str:
        with self.conn() as c:
            row = c.execute("SELECT valor FROM meta WHERE clave=?", (clave,)).fetchone()
        return row["valor"] if row else default

    def set_meta(self, clave: str, valor: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO meta(clave, valor) VALUES(?, ?) "
                      "ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (clave, valor))

    # ---------------------------------------------------------- ejecuciones
    def iniciar_ejecucion(self, origen: str) -> int:
        with self.conn() as c:
            return c.execute("INSERT INTO ejecuciones(inicio, origen) VALUES(?, ?)", (now(), origen)).lastrowid

    def terminar_ejecucion(self, run_id: int, ok: bool, novedades: int = 0, correo: bool = False,
                           error: str | None = None) -> None:
        with self.conn() as c:
            c.execute("UPDATE ejecuciones SET fin=?, ok=?, novedades=?, correo_enviado=?, error=? WHERE id=?",
                      (now(), int(ok), novedades, int(correo), error, run_id))

    def ultimas_ejecuciones(self, limite: int = 10) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM ejecuciones ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ consultas
    def instancias(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""
                SELECT i.*,
                  (SELECT COUNT(*) FROM items t WHERE t.cup=i.cup AND t.kind='actuacion') AS actuaciones,
                  (SELECT COUNT(*) FROM items t WHERE t.cup=i.cup AND t.kind='documento') AS documentos,
                  (SELECT MAX(fecha) FROM items t WHERE t.cup=i.cup AND t.kind='actuacion') AS ultima_actuacion
                FROM instancias i ORDER BY i.cup""").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["datos"] = json.loads(d["datos"] or "{}")
            out.append(d)
        return out

    def historial(self, cup: str | None = None, kind: str | None = None, limite: int = 20) -> list[dict]:
        sql, params = "SELECT * FROM items WHERE 1=1", []
        if cup:
            sql += " AND cup LIKE ?"
            params.append(f"{cup}%")
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        sql += " ORDER BY fecha DESC LIMIT ?"
        params.append(limite)
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, params).fetchall()]

    def detectados_desde(self, desde: str) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM items WHERE detectado >= ? ORDER BY detectado DESC, fecha DESC",
                             (desde,)).fetchall()
        return [dict(r) for r in rows]

    # ----------------------------------------------------- comparar y guardar
    def aplicar_snapshot(self, instancias: list[Instancia]) -> Resultado:
        """Compara con lo guardado, guarda lo nuevo y devuelve las novedades.

        La primera vez (base vacía) solo guarda la línea base y no reporta novedades.
        """
        ts = now()
        res = Resultado()
        with self.conn() as c:
            conocidas = {r["cup"]: dict(r) for r in c.execute("SELECT * FROM instancias")}
            res.linea_base = not conocidas
            if not instancias and conocidas:
                raise ValueError("SIUGJ no devolvió procesos, pero había procesos guardados: "
                                 "se trata como un error, no como un cambio.")
            items_conocidos = {(r["kind"], r["cup"], r["item_id"])
                               for r in c.execute("SELECT kind, cup, item_id FROM items")}
            indice = _indice_documentos(instancias)

            for inst in instancias:
                previa = conocidas.get(inst.cup)
                if previa is None:
                    if not res.linea_base:
                        res.novedades.append(Novedad("instancia_nueva", inst.cup, inst.despacho,
                                                     titulo=f"Nueva instancia: {inst.despacho}",
                                                     detalle=f"Estado: {inst.estado or 'sin dato'}"))
                    c.execute("INSERT INTO instancias VALUES(?,?,?,?,?,?,?,?)",
                              (inst.cup, inst.id_expediente, inst.despacho, inst.especialidad, inst.estado,
                               json.dumps(inst.datos, ensure_ascii=False), ts, ts))
                else:
                    if inst.estado and previa["estado"] and inst.estado != previa["estado"]:
                        res.novedades.append(Novedad("estado", inst.cup, inst.despacho,
                                                     titulo=f"Cambio de estado: {previa['estado']} → {inst.estado}"))
                    c.execute("UPDATE instancias SET id_expediente=?, despacho=?, especialidad=?, estado=?, "
                              "datos=?, ultima_vez=? WHERE cup=?",
                              (inst.id_expediente, inst.despacho, inst.especialidad,
                               inst.estado or previa["estado"], json.dumps(inst.datos, ensure_ascii=False),
                               ts, inst.cup))

                for item in inst.items:
                    if (item.kind, inst.cup, item.item_id) in items_conocidos:
                        continue
                    c.execute("INSERT INTO items VALUES(?,?,?,?,?,?,?)",
                              (item.kind, inst.cup, item.item_id, item.fecha, item.titulo, item.detalle, ts))
                    if not res.linea_base:
                        res.novedades.append(Novedad(item.kind, inst.cup, inst.despacho,
                                                     item.fecha, item.titulo, item.detalle,
                                                     adjuntos=_adjuntos_de(item, inst.cup, indice)))
        return res
