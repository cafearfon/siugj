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


def send_mail(settings, subject: str, text: str, html_body: str | None = None) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.mail_from
    msg["To"] = ", ".join(settings.mail_to)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="siugj-monitor.local")
    msg.set_content(text)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    ctx = ssl.create_default_context()
    if settings.smtp_port == 465:
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ctx, timeout=30)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
    with server:
        if settings.smtp_port != 465:
            server.starttls(context=ctx)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)
    log.info("Correo enviado a %s: %s", msg["To"], subject)


def _agrupar(novedades: list[Novedad]) -> dict[tuple[str, str], list[Novedad]]:
    grupos: dict[tuple[str, str], list[Novedad]] = defaultdict(list)
    for n in novedades:
        grupos[(n.cup, n.despacho)].append(n)
    for lista in grupos.values():
        lista.sort(key=lambda n: (ORDEN.index(n.tipo), n.fecha), reverse=False)
    return dict(sorted(grupos.items()))


def render_novedades(novedades: list[Novedad], momento: str) -> tuple[str, str, str]:
    """Devuelve (asunto, texto plano, html)."""
    grupos = _agrupar(novedades)
    n_act = sum(1 for n in novedades if n.tipo == "actuacion")
    partes = [f"{len(novedades)} novedad{'es' if len(novedades) != 1 else ''}"]
    if n_act:
        partes.append(f"{n_act} {'actuaciones' if n_act != 1 else 'actuación'}")
    asunto = f"SIUGJ: {' · '.join(partes)} en {len(grupos)} proceso{'s' if len(grupos) != 1 else ''}"

    txt = [f"Novedades detectadas en SIUGJ ({momento})", ""]
    for (cup, despacho), lista in grupos.items():
        txt += [f"Proceso {cup}", f"{despacho}", "-" * 60]
        for n in lista:
            cab = f"[{ETIQUETAS[n.tipo]}] " + (f"{n.fecha} · " if n.fecha else "") + n.titulo
            txt.append(cab)
            if n.detalle:
                txt += ["    " + line for line in n.detalle.splitlines()]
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
            filas.append(
                '<tr style="border-top:1px solid #ddd;vertical-align:top">'
                f'<td style="white-space:nowrap;color:#1b3a8c;font-weight:bold">{e(ETIQUETAS[n.tipo])}</td>'
                f'<td style="white-space:nowrap;color:#555">{e(n.fecha)}</td>'
                f'<td><b>{e(n.titulo)}</b>'
                + (f'<div style="color:#444;margin-top:4px">{detalle}</div>' if detalle else "")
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


def send_novedades(settings, novedades: list[Novedad], momento: str) -> None:
    asunto, texto, cuerpo = render_novedades(novedades, momento)
    send_mail(settings, asunto, texto, cuerpo)


def send_alerta(settings, titulo: str, mensaje: str) -> None:
    send_mail(settings, f"SIUGJ monitor: {titulo}", mensaje + "\n\n— Monitor SIUGJ")
