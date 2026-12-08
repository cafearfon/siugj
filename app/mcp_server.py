"""Servidor MCP (HTTP) para consultar y controlar el monitor SIUGJ desde Claude.

Expone: listar_procesos, novedades_recientes, historial, consultar_ahora,
estado_monitor, enviar_correo_prueba, reanudar_monitor.
Protegido con un token Bearer (variable MCP_TOKEN).
"""
from __future__ import annotations

import hmac
import logging
import os
from datetime import datetime, timedelta

import anyio
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from .config import load_settings
from .monitor import en_horario, run_check
from .notify import send_alerta
from .store import Store

log = logging.getLogger("siugj.mcp")
settings = load_settings()
store = Store(settings.db_path)

mcp = MCPServer(
    "siugj",
    title="Monitor SIUGJ",
    instructions=(
        "Herramientas para consultar los procesos judiciales de la cuenta SIUGJ del usuario "
        "(Rama Judicial de Colombia). El monitor consulta solo de lunes a viernes cada hora "
        "de 8:00 a 18:00 y envía correo únicamente cuando hay novedades. "
        "Los datos guardados reflejan la última consulta; usa consultar_ahora para refrescarlos."
    ),
)


@mcp.tool()
def listar_procesos() -> list[dict]:
    """Lista las instancias de proceso (CUP) de la cuenta con su despacho, estado y conteos."""
    out = []
    for r in store.instancias():
        out.append({
            "cup": r["cup"],
            "despacho": r["despacho"],
            "especialidad": r["especialidad"],
            "estado": r["estado"],
            "tipo_proceso": r["datos"].get("Tipo de Proceso"),
            "demandante": r["datos"].get("Demandante"),
            "demandado": r["datos"].get("Demandado"),
            "actuaciones": r["actuaciones"],
            "documentos": r["documentos"],
            "ultima_actuacion": r["ultima_actuacion"],
            "ultima_consulta": r["ultima_vez"],
        })
    return out


@mcp.tool()
def novedades_recientes(dias: int = 7) -> list[dict]:
    """Actuaciones y documentos detectados como nuevos en los últimos `dias` días."""
    desde = (datetime.now() - timedelta(days=max(1, dias))).strftime("%Y-%m-%d %H:%M:%S")
    return store.detectados_desde(desde)


@mcp.tool()
def historial(cup: str = "", tipo: str = "actuacion", limite: int = 20) -> list[dict]:
    """Últimas actuaciones o documentos guardados.

    Args:
        cup: CUP completo o prefijo (vacío = todos los procesos).
        tipo: "actuacion", "documento" o "" para ambos.
        limite: máximo de registros (1-200).
    """
    return store.historial(cup or None, tipo or None, max(1, min(limite, 200)))


@mcp.tool()
async def consultar_ahora(enviar_correo: bool = True) -> dict:
    """Consulta SIUGJ en este momento (tarda ~30 s). Si hay novedades y enviar_correo es
    verdadero, envía el correo igual que la consulta programada."""
    return await anyio.to_thread.run_sync(lambda: run_check(settings, "mcp", enviar_correo))


@mcp.tool()
def estado_monitor() -> dict:
    """Estado del monitor: últimas ejecuciones, errores, pausas y horario."""
    ultimas = store.ultimas_ejecuciones(10)
    return {
        "horario": f"días {settings.cron_days}, horas {settings.cron_hours} ({settings.timezone})",
        "en_horario_ahora": en_horario(settings),
        "pausado_por_login_rechazado": bool(store.get_meta("auth_bloqueado")),
        "fallos_seguidos": int(store.get_meta("fallos_seguidos", "0")),
        "novedades_pendientes_de_correo": store.get_meta("pendientes", "[]") != "[]",
        "ultima_exitosa": next((e["fin"] for e in ultimas if e["ok"]), None),
        "ultimas_ejecuciones": ultimas,
    }


@mcp.tool()
async def enviar_correo_prueba() -> str:
    """Envía un correo de prueba a los destinatarios configurados."""
    await anyio.to_thread.run_sync(lambda: send_alerta(
        settings, "correo de prueba", "Si recibes este mensaje, la configuración SMTP funciona."))
    return f"Correo de prueba enviado a {', '.join(settings.mail_to)}"


@mcp.tool()
def reanudar_monitor() -> str:
    """Quita la pausa por inicio de sesión rechazado (úsalo después de corregir la contraseña)."""
    store.set_meta("auth_bloqueado", "")
    store.set_meta("fallos_seguidos", "0")
    return "Monitor reanudado. La próxima consulta volverá a iniciar sesión."


class BearerAuth:
    """Middleware ASGI: exige 'Authorization: Bearer <MCP_TOKEN>'."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            auth = headers.get(b"authorization", b"")
            if not (auth.startswith(b"Bearer ") and hmac.compare_digest(auth[7:].strip(), self.token)):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return
        await self.app(scope, receive, send)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if len(settings.mcp_token) < 24:
        raise SystemExit("Define MCP_TOKEN en .env (mínimo 24 caracteres).")
    # Hosts permitidos en la cabecera Host (protección DNS rebinding). En el NAS se agrega su IP;
    # "*" la desactiva (el token Bearer sigue siendo obligatorio).
    hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "localhost:*,127.0.0.1:*").split(",")
             if h.strip()]
    security = (TransportSecuritySettings(enable_dns_rebinding_protection=False) if "*" in hosts else
                TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                          allowed_origins=[f"http://{h}" for h in hosts]))
    app = mcp.streamable_http_app(host="0.0.0.0", transport_security=security)
    uvicorn.run(BearerAuth(app, settings.mcp_token), host="0.0.0.0", port=settings.mcp_port,
                log_level="info", proxy_headers=False)


if __name__ == "__main__":
    main()
