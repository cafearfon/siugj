"""Descarga de los PDF relacionados con las novedades para adjuntarlos al correo."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .store import Novedad

log = logging.getLogger(__name__)
MB = 1024 * 1024


@dataclass
class Adjunto:
    nombre: str
    datos: bytes


def _nombre_unico(nombre: str, usados: set[str]) -> str:
    base, punto, ext = nombre.rpartition(".")
    if not punto:
        base, ext = nombre, ""
    candidato, n = nombre, 2
    while candidato.lower() in usados:
        candidato = f"{base} ({n}).{ext}" if ext else f"{base} ({n})"
        n += 1
    usados.add(candidato.lower())
    return candidato


def preparar_adjuntos(client, novedades: list[Novedad], max_archivo_mb: float,
                      max_total_mb: float) -> tuple[list[Adjunto], dict[str, str]]:
    """Descarga los PDF de las novedades respetando los límites de tamaño.

    Devuelve (adjuntos, estado) donde estado[nombre de archivo] es "adjunto" o el motivo
    por el que no se adjuntó. Nunca lanza excepciones: un fallo solo omite ese archivo.
    """
    max_archivo, max_total = int(max_archivo_mb * MB), int(max_total_mb * MB)
    adjuntos: list[Adjunto] = []
    estado: dict[str, str] = {}
    vistos: set[str] = set()
    usados: set[str] = set()
    total = 0

    for nov in novedades:
        for ref in nov.adjuntos:
            nombre, id_doc = ref.get("nombre", ""), str(ref.get("id") or "")
            clave = id_doc or nombre
            if clave in vistos:
                continue
            vistos.add(clave)
            if not id_doc:
                estado[nombre] = "no se encontró en el expediente"
                continue
            tamano = int(ref.get("tamano") or 0)
            if tamano > max_archivo:
                estado[nombre] = f"no adjuntado: pesa {tamano / MB:.1f} MB (máx. {max_archivo_mb:g} MB)"
                continue
            if tamano and total + tamano > max_total:
                estado[nombre] = "no adjuntado: se superaría el tamaño máximo del correo"
                continue
            try:
                datos, tipo = client.descargar_documento(id_doc)
            except Exception as e:
                log.warning("No se pudo descargar %s (%s): %s", nombre, id_doc, e)
                estado[nombre] = "no adjuntado: falló la descarga"
                continue
            if not datos.startswith(b"%PDF"):
                log.warning("La descarga de %s no es un PDF (content-type=%s)", nombre, tipo)
                estado[nombre] = "no adjuntado: el sitio no devolvió un PDF"
                continue
            peso = max(len(datos), tamano)
            if peso > max_archivo or total + peso > max_total:
                estado[nombre] = "no adjuntado: se superaría el tamaño máximo del correo"
                continue
            total += peso
            adjuntos.append(Adjunto(_nombre_unico(nombre, usados), datos))
            estado[nombre] = "adjunto"
            log.info("Adjunto preparado: %s (%.0f KB)", nombre, len(datos) / 1024)
    return adjuntos, estado
