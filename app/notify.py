"""Envío de correos por SMTP."""
from __future__ import annotations

import html
import logging
import smtplib
import ssl
from collections import defaultdict
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .store import Novedad

log = logging.getLogger(__name__)

ETIQUETAS = {
    "instancia_nueva": "Instancia nueva",
    "estado": "Cambio de estado",
    "actuacion": "Actuación",
    "documento": "Documento",
}
ORDEN = ["instancia_nueva", "estado", "actuacion", "documento"]


def build_message(settings, subject: str, text: str, html_body: str | None = None,
                  adjuntos: list | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.mail_from
    msg["To"] = ", ".join(settings.mail_to)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="siugj-monitor.local")
    msg.set_content(text)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    for adj in adjuntos or []:
        msg.add_attachment(adj.datos, maintype="application", subtype="pdf", filename=adj.nombre)
    return msg


def send_mail(settings, subject: str, text: str, html_body: str | None = None,
              adjuntos: list | None = None) -> None:
    msg = build_message(settings, subject, text, html_body, adjuntos)
    ctx = ssl.create_default_context()
    timeout = 120 if adjuntos else 30
    if settings.smtp_port == 465:
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ctx, timeout=timeout)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
    with server:
        if settings.smtp_port != 465:
            server.starttls(context=ctx)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)
    log.info("Correo enviado a %s: %s (%d adjuntos)", msg["To"], subject, len(adjuntos or []))


def _agrupar(novedades: list[Novedad]) -> dict[tuple[str, str], list[Novedad]]:
    grupos: dict[tuple[str, str], list[Novedad]] = defaultdict(list)
    for n in novedades:
        grupos[(n.cup, n.despacho)].append(n)
    for lista in grupos.values():
        lista.sort(key=lambda n: (ORDEN.index(n.tipo), n.fecha), reverse=False)
    return dict(sorted(grupos.items()))


def _lineas_adjuntos(n: Novedad, estado: dict[str, str]) -> list[tuple[str, bool]]:
    """[(texto, adjuntado)] para los PDF relacionados con una novedad."""
    out = []
    for ref in n.adjuntos:
        nombre = ref.get("nombre", "")
        st = estado.get(nombre)
        if st is None:
            continue  # adjuntos desactivados o no procesados
        out.append((f"{nombre} (adjunto)" if st == "adjunto" else f"{nombre} ({st})", st == "adjunto"))
    return out


def render_novedades(novedades: list[Novedad], momento: str,
                     estado_adjuntos: dict[str, str] | None = None) -> tuple[str, str, str]:
    """Devuelve (asunto, texto plano, html)."""
    estado = estado_adjuntos or {}
    grupos = _agrupar(novedades)
    n_act = sum(1 for n in novedades if n.tipo == "actuacion")
    n_pdf = sum(1 for v in estado.values() if v == "adjunto")
    partes = [f"{len(novedades)} novedad{'es' if len(novedades) != 1 else ''}"]
    if n_act:
        partes.append(f"{n_act} {'actuaciones' if n_act != 1 else 'actuación'}")
    asunto = f"SIUGJ: {' · '.join(partes)} en {len(grupos)} proceso{'s' if len(grupos) != 1 else ''}"
    if n_pdf:
        asunto += f" ({n_pdf} PDF adjunto{'s' if n_pdf != 1 else ''})"

    txt = [f"Novedades detectadas en SIUGJ ({momento})", ""]
    for (cup, despacho), lista in grupos.items():
        txt += [f"Proceso {cup}", f"{despacho}", "-" * 60]
        for n in lista:
            cab = f"[{ETIQUETAS[n.tipo]}] " + (f"{n.fecha} · " if n.fecha else "") + n.titulo
            txt.append(cab)
            if n.detalle:
                txt += ["    " + line for line in n.detalle.splitlines()]
            for texto, _ in _lineas_adjuntos(n, estado):
                txt.append(f"    PDF: {texto}")
        txt.append("")
    txt.append("Consulta el detalle en https://siugj.ramajudicial.gov.co/")

    e = html.escape
    filas = []
    for (cup, despacho), lista in grupos.items():
        filas.append(
            f'<h3 style="margin:24px 0 4px;font-size:16px;color:#1b3a8c">Proceso {e(cup)}</h3>'
            f'<div style="color:#555;font-size:13px;margin-bottom:8px">{e(despacho)}</div>'
            '<table cellpadding="6" cellspacing="0" style="border-collapse:collapse;width:100%;font-size:13px">'
        )
        for n in lista:
            detalle = "<br>".join(e(line) for line in n.detalle.splitlines())
            pdfs = "".join(
                f'<div style="margin-top:4px;color:{"#1e7b34" if ok else "#a15c00"}">'
                f'&#128206; {e(texto)}</div>'
                for texto, ok in _lineas_adjuntos(n, estado)
            )
            filas.append(
                '<tr style="border-top:1px solid #ddd;vertical-align:top">'
                f'<td style="white-space:nowrap;color:#1b3a8c;font-weight:bold">{e(ETIQUETAS[n.tipo])}</td>'
                f'<td style="white-space:nowrap;color:#555">{e(n.fecha)}</td>'
                f'<td><b>{e(n.titulo)}</b>'
                + (f'<div style="color:#444;margin-top:4px">{detalle}</div>' if detalle else "")
                + pdfs
                + "</td></tr>"
            )
        filas.append("</table>")
    cuerpo = (
        '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:820px">'
        f'<h2 style="font-size:18px;margin:0 0 4px">Novedades en SIUGJ</h2>'
        f'<div style="color:#555;font-size:13px">Consulta del {e(momento)}</div>'
        + "".join(filas)
        + '<p style="font-size:12px;color:#777;margin-top:24px">Detalle completo en '
          '<a href="https://siugj.ramajudicial.gov.co/">siugj.ramajudicial.gov.co</a>. '
          "Mensaje automático del monitor SIUGJ.</p></div>"
    )
    return asunto, "\n".join(txt), cuerpo


def send_novedades(settings, novedades: list[Novedad], momento: str, adjuntos: list | None = None,
                   estado_adjuntos: dict[str, str] | None = None) -> None:
    asunto, texto, cuerpo = render_novedades(novedades, momento, estado_adjuntos)
    send_mail(settings, asunto, texto, cuerpo, adjuntos)


def send_alerta(settings, titulo: str, mensaje: str) -> None:
    send_mail(settings, f"SIUGJ monitor: {titulo}", mensaje + "\n\n— Monitor SIUGJ")
