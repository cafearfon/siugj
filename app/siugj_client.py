"""Cliente de SIUGJ: inicia sesión con Playwright y consulta los endpoints internos.

El inicio de sesión necesita un navegador porque la página cifra usuario y contraseña
con JavaScript antes de enviarlos. Después, los datos se piden directamente a los
endpoints que usa la propia interfaz, con la cookie de la sesión.
"""
from __future__ import annotations

import base64
import html
import json
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import quote

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)

SGJ = "/modulosEspeciales_SGJ/paginasFunciones/funcionesModulosEspeciales_SGJ.php"
TIMELINE = "/modulosEspeciales_SIUGJ/paginasFunciones/funcionesTimeLine.php"
DESCARGA = "/paginasFunciones/obtenerDocumentoEditorArchivos.php"


class SiugjError(Exception):
    """Error al consultar SIUGJ (red, respuesta inesperada...)."""


class AuthError(SiugjError):
    """Las credenciales fueron rechazadas. No se debe reintentar."""


# --------------------------------------------------------------------- modelos
@dataclass
class Item:
    """Una actuación o un documento de una instancia."""

    kind: str  # "actuacion" | "documento"
    item_id: str
    fecha: str
    titulo: str
    detalle: str = ""
    tamano: int = 0  # bytes (solo documentos)
    adjuntos: list[str] = field(default_factory=list)  # nombres de archivo citados (actuaciones)


@dataclass
class Instancia:
    """Un expediente (CUP) en un despacho: primera instancia, segunda, casación..."""

    cup: str
    id_expediente: str
    despacho: str
    especialidad: str
    tipo_carpeta: str = "1"
    estado: str = ""
    datos: dict = field(default_factory=dict)
    items: list[Item] = field(default_factory=list)


# --------------------------------------------------------------- utilidades
def b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def decode_body(raw: bytes) -> str:
    """El servidor responde en UTF-8 o en Latin-1 según el endpoint."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def loose_json(text: str):
    """Interpreta el JSON 'laxo' de SIUGJ (claves sin comillas, p. ej. {expanded:true}).

    Recorre el texto respetando las cadenas y solo pone comillas a identificadores
    que aparecen como clave (tras '{' o ',' y seguidos de ':').
    """
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    last_sig = ""  # último carácter significativo fuera de cadenas
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
                last_sig = '"'
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if (c.isalpha() or c == "_") and last_sig in ("{", ","):
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            k = j
            while k < n and text[k] in " \t\r\n":
                k += 1
            if k < n and text[k] == ":":
                out.append(f'"{text[i:j]}"')
                last_sig = '"'
                i = j
                continue
        out.append(c)
        if not c.isspace():
            last_sig = c
        i += 1
    return json.loads("".join(out), strict=False)


_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<br\s*/?>", re.I)


def clean_text(value: str | None) -> str:
    """Quita etiquetas HTML y entidades, y normaliza espacios."""
    if not value:
        return ""
    text = _BR.sub("\n", value)
    text = html.unescape(_TAG.sub("", text))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


# ------------------------------------------------------------------ parsers
def parse_tree(nodes: list, especialidad: str = "", despacho: str = "") -> list[Instancia]:
    """Recorre el árbol especialidad → despacho → expediente → (instancias superiores)."""
    found: dict[str, Instancia] = {}

    def walk(items, esp, desp):
        for node in items or []:
            tipo = str(node.get("tipo"))
            text = clean_text(node.get("text", ""))
            if tipo == "1":
                walk(node.get("children"), text.replace("ESPECIALIDAD:", "").strip(), desp)
            elif tipo == "2":
                walk(node.get("children"), esp, clean_text(node.get("juzgado") or text))
            elif tipo == "3":
                cup = node.get("expediente") or text
                id_exp = str(node.get("idExpediente", ""))
                if cup and id_exp and cup not in found:
                    found[cup] = Instancia(
                        cup=cup,
                        id_expediente=id_exp,
                        despacho=desp,
                        especialidad=esp,
                        tipo_carpeta=str(node.get("tipoCarpeta", "1")),
                    )
                walk(node.get("children"), esp, desp)

    walk(nodes, especialidad, despacho)
    return list(found.values())


_ARCHIVO = re.compile(r"^\S.*\.[A-Za-z0-9]{2,5}$")


def parse_adjuntos(detalle: str) -> list[str]:
    """Nombres de archivo listados tras 'Documentos Adjuntos:' en la anotación de una actuación."""
    lineas = detalle.splitlines()
    for i, linea in enumerate(lineas):
        if linea.strip().lower().startswith("documentos adjuntos"):
            nombres = []
            for sig in lineas[i + 1:]:
                sig = sig.strip()
                if not _ARCHIVO.match(sig) or sig.endswith(":"):
                    break
                nombres.append(sig)
            return nombres
    return []


def parse_actuaciones(data: dict) -> list[Item]:
    items = []
    for r in data.get("registros", []):
        titulo = clean_text(r.get("actuacion"))
        detalle = clean_text(r.get("anotacion"))
        items.append(Item("actuacion", str(r["idRegistro"]), r.get("fechaActuacion", ""), titulo, detalle,
                          adjuntos=parse_adjuntos(detalle)))
    return items


def parse_documentos(data: dict) -> list[Item]:
    items = []
    for r in data.get("registros", []):
        detalle = clean_text(r.get("descripcion"))
        try:
            tamano = int(r.get("tamano") or 0)
        except ValueError:
            tamano = 0
        items.append(
            Item("documento", str(r["idDocumento"]), r.get("fechaCreacion") or r.get("fechaRegistro", ""),
                 clean_text(r.get("nomArchivoOriginal")), detalle, tamano=tamano)
        )
    return items


def parse_datos(data: dict) -> dict[str, str]:
    datos = {}
    for r in data.get("registros", []):
        valor = clean_text(r.get("valor"))
        if valor and valor not in ("Ver...", "----"):
            datos[clean_text(r.get("metaData"))] = valor
    return datos


def _check_records(data, what: str) -> dict:
    if not isinstance(data, dict) or "registros" not in data:
        raise SiugjError(f"Respuesta inesperada al consultar {what}")
    return data


# ------------------------------------------------------------------ cliente
class SiugjClient:
    """Uso: `with SiugjClient(settings) as c: c.login(); c.snapshot()`."""

    def __init__(self, settings):
        self.s = settings
        self._pw = self._browser = self._ctx = None

    def __enter__(self):
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        self._ctx = self._browser.new_context(locale="es-CO")
        self._ctx.set_default_timeout(self.s.request_timeout_ms)
        return self

    def __exit__(self, *exc):
        for closer in (self._ctx, self._browser):
            try:
                closer and closer.close()
            except Exception:  # pragma: no cover
                pass
        if self._pw:
            self._pw.stop()

    # -- sesión
    def login(self) -> None:
        page = self._ctx.new_page()
        page.on("dialog", lambda d: d.dismiss())
        try:
            page.goto(self.s.base_url + "/principalPortal/", wait_until="networkidle")
            page.click("#txtUsuario")
            page.fill("#txtUsuario", self.s.siugj_user)
            page.click("#txtPasswd")
            page.fill("#txtPasswd", self.s.siugj_password)
            page.click("button.button-primary[type=submit]")
            try:
                page.wait_for_url("**/inicio.php", timeout=45_000)
            except PlaywrightError:
                if "inicio.php" not in page.url and page.locator("#txtUsuario").count():
                    raise AuthError("SIUGJ rechazó el inicio de sesión (usuario o contraseña).")
                raise SiugjError(f"El inicio de sesión no terminó (URL: {page.url}).")
            log.info("Sesión iniciada en SIUGJ")
        except PlaywrightError as e:
            raise SiugjError(f"Error de navegador al iniciar sesión: {e}") from e
        finally:
            page.close()

    def _post(self, path: str, form: dict):
        try:
            resp = self._ctx.request.post(self.s.base_url + path, form=form)
        except PlaywrightError as e:
            raise SiugjError(f"Error de red en {path}: {e}") from e
        if resp.status != 200:
            raise SiugjError(f"{path} respondió HTTP {resp.status}")
        text = decode_body(resp.body()).strip()
        if text.startswith("<"):
            # Una página HTML en lugar de datos suele indicar que la sesión caducó.
            raise SiugjError(f"{path} devolvió HTML en lugar de datos (¿sesión caducada?)")
        try:
            return loose_json(text)
        except ValueError as e:
            raise SiugjError(f"No se pudo interpretar la respuesta de {path}: {e}") from e

    # -- consultas
    def _tree(self, codigo_unidad="-1", id_usuario="-1", especialidad="-1", node="-1"):
        return self._post(SGJ, {"funcion": "52", "anio": "0", "noExpediente": "",
                                "codigoUnidad": codigo_unidad, "idUsuario": id_usuario,
                                "especialidad": especialidad, "node": node})

    def listar_instancias(self) -> list[Instancia]:
        root = self._tree()
        if not isinstance(root, list):
            raise SiugjError("El árbol de procesos no tiene el formato esperado")
        instancias: dict[str, Instancia] = {}
        for esp in root:
            esp_name = clean_text(esp.get("text", "")).replace("ESPECIALIDAD:", "").strip()
            for desp in esp.get("children") or []:
                if str(desp.get("tipo")) != "2":
                    continue
                children = self._tree(str(desp["id"]), str(desp.get("idUsuario", "-1")),
                                      str(esp.get("materia", "-1")), str(desp["id"]))
                desp_name = clean_text(desp.get("juzgado") or desp.get("text", ""))
                for inst in parse_tree(children, esp_name, desp_name):
                    instancias.setdefault(inst.cup, inst)
        return list(instancias.values())

    def actuaciones(self, inst: Instancia) -> list[Item]:
        data = self._post(TIMELINE, {"sort": "fechaActuacion", "dir": "ASC", "funcion": "1",
                                     "cA": b64(inst.cup), "iC": b64("-1")})
        return parse_actuaciones(_check_records(data, f"actuaciones de {inst.cup}"))

    def documentos(self, inst: Instancia) -> list[Item]:
        data = self._post(SGJ, {"idCarpetaAdministrativa": b64(inst.id_expediente), "sort": "fechaRegistro",
                                "dir": "ASC", "groupBy": "etapaNombre", "groupDir": "ASC", "funcion": "42"})
        return parse_documentos(_check_records(data, f"documentos de {inst.cup}"))

    def datos(self, inst: Instancia) -> dict[str, str]:
        data = self._post(SGJ, {"sort": "metaData", "dir": "ASC", "funcion": "30", "cA": b64(inst.cup),
                                "tipoCarpeta": inst.tipo_carpeta, "idCarpetaAdministrativa": inst.id_expediente})
        return parse_datos(_check_records(data, f"datos de {inst.cup}"))

    def descargar_documento(self, id_documento: str) -> tuple[bytes, str]:
        """Descarga un documento del expediente. Devuelve (contenido, content-type)."""
        url = (f"{self.s.base_url}{DESCARGA}?id={quote(b64('documento_' + str(id_documento)))}")
        try:
            resp = self._ctx.request.get(url, timeout=120_000)
        except PlaywrightError as e:
            raise SiugjError(f"Error de red al descargar el documento {id_documento}: {e}") from e
        if resp.status != 200:
            raise SiugjError(f"La descarga del documento {id_documento} respondió HTTP {resp.status}")
        return resp.body(), resp.headers.get("content-type", "")

    def snapshot(self) -> list[Instancia]:
        """Estado completo de todas las instancias de la cuenta."""
        instancias = self.listar_instancias()
        for inst in instancias:
            inst.datos = self.datos(inst)
            inst.estado = inst.datos.get("Estado Actual", "")
            inst.items = self.actuaciones(inst) + self.documentos(inst)
            log.info("%s: %d actuaciones/documentos, estado=%s", inst.cup, len(inst.items), inst.estado)
        return instancias
