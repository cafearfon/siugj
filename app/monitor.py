"""Consulta periódica: compara con la última consulta y avisa por correo si hay novedades.

Uso:
    python -m app.monitor            # programador (L-V, cada hora 8-18)
    python -m app.monitor --once     # una sola consulta y termina
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import asdict
from datetime import datetime
from zoneinfo import ZoneInfo

from filelock import FileLock, Timeout

from .adjuntos import preparar_adjuntos
from .config import Settings, load_settings
from .notify import send_alerta, send_novedades
from .siugj_client import AuthError, SiugjClient
from .store import Novedad, Store, now

log = logging.getLogger("siugj.monitor")

DIAS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _rango(expr: str, mapa: dict | None = None) -> set[int]:
    vals: set[int] = set()
    for parte in expr.split(","):
        a, _, b = parte.strip().partition("-")
        conv = (lambda x: mapa[x]) if mapa else int
        vals.update(range(conv(a), conv(b or a) + 1))
    return vals


def en_horario(s: Settings, momento: datetime | None = None) -> bool:
    m = momento or datetime.now(ZoneInfo(s.timezone))
    return m.weekday() in _rango(s.cron_days, DIAS) and m.hour in _rango(s.cron_hours)


def run_check(s: Settings, origen: str = "programado", notificar: bool = True) -> dict:
    """Ejecuta una consulta completa. Devuelve un resumen (también para el MCP)."""
    store = Store(s.db_path)

    bloqueo = store.get_meta("auth_bloqueado")
    if bloqueo:
        if bloqueo == s.credentials_fingerprint:
            msg = ("Consulta omitida: el inicio de sesión fue rechazado antes. Corrige SIUGJ_USER/"
                   "SIUGJ_PASSWORD en .env y reinicia, o usa la herramienta reanudar_monitor.")
            log.warning(msg)
            return {"ok": False, "omitida": True, "mensaje": msg}
        store.set_meta("auth_bloqueado", "")  # las credenciales cambiaron: se reintenta

    try:
        lock = FileLock(str(s.lock_path), timeout=1)
        lock.acquire()
    except Timeout:
        return {"ok": False, "omitida": True, "mensaje": "Ya hay otra consulta en curso."}

    run_id = store.iniciar_ejecucion(origen)
    try:
        adjuntos, estado_adj = [], {}
        with SiugjClient(s) as client:
            client.login()
            instancias = client.snapshot()
            resultado = store.aplicar_snapshot(instancias)
            novedades = resultado.novedades
            pendientes = [Novedad(**n) for n in json.loads(store.get_meta("pendientes", "[]"))]
            por_enviar = pendientes + novedades
            # Los PDF se descargan mientras la sesión sigue abierta.
            if por_enviar and notificar and s.attach_pdfs:
                adjuntos, estado_adj = preparar_adjuntos(client, por_enviar, s.attach_max_file_mb,
                                                         s.attach_max_total_mb)

        correo = False
        if por_enviar and notificar:
            try:
                try:
                    send_novedades(s, por_enviar, now(), adjuntos, estado_adj)
                except Exception as e:
                    if not adjuntos:
                        raise
                    # p. ej. el servidor rechaza el tamaño: el aviso es más importante que los PDF.
                    log.warning("Falló el envío con adjuntos (%s); se reintenta sin adjuntos", e)
                    sin_adj = {k: ("no adjuntado: el servidor de correo rechazó el mensaje con adjuntos"
                                   if v == "adjunto" else v) for k, v in estado_adj.items()}
                    send_novedades(s, por_enviar, now(), None, sin_adj)
                    adjuntos = []
                correo = True
                store.set_meta("pendientes", "[]")
            except Exception as e:  # no perder novedades si el correo falla
                log.error("No se pudo enviar el correo: %s", e)
                store.set_meta("pendientes", json.dumps([asdict(n) for n in por_enviar], ensure_ascii=False))
        elif por_enviar:
            store.set_meta("pendientes", json.dumps([asdict(n) for n in por_enviar], ensure_ascii=False))

        fallos_previos = int(store.get_meta("fallos_seguidos", "0"))
        store.set_meta("fallos_seguidos", "0")
        if fallos_previos >= s.failure_alert_threshold and notificar:
            _alerta_segura(s, "consultas restablecidas",
                           f"Las consultas volvieron a funcionar después de {fallos_previos} fallos seguidos.")

        store.terminar_ejecucion(run_id, True, len(novedades), correo)
        resumen = {
            "ok": True,
            "linea_base": resultado.linea_base,
            "instancias": len(instancias),
            "novedades": len(novedades),
            "pendientes_reenviadas": len(pendientes) if correo else 0,
            "correo_enviado": correo,
            "pdf_adjuntos": len(adjuntos) if correo else 0,
            "detalle": [asdict(n) for n in novedades],
        }
        log.info("Consulta terminada: %s", {k: v for k, v in resumen.items() if k != "detalle"})
        return resumen

    except AuthError as e:
        store.set_meta("auth_bloqueado", s.credentials_fingerprint)
        store.terminar_ejecucion(run_id, False, error=str(e))
        log.error("%s Monitor en pausa para no bloquear la cuenta.", e)
        _alerta_segura(s, "inicio de sesión rechazado",
                       f"{e}\n\nEl monitor queda en pausa para evitar que la cuenta se bloquee. "
                       "Corrige las credenciales en .env y reinicia el contenedor.")
        return {"ok": False, "error": str(e), "monitor_en_pausa": True}

    except Exception as e:
        fallos = int(store.get_meta("fallos_seguidos", "0")) + 1
        store.set_meta("fallos_seguidos", str(fallos))
        store.terminar_ejecucion(run_id, False, error=str(e)[:2000])
        log.exception("La consulta falló (%d seguidas)", fallos)
        if fallos == s.failure_alert_threshold:
            _alerta_segura(s, f"{fallos} consultas fallidas seguidas",
                           f"Último error:\n{e}\n\nEl monitor seguirá intentando en cada hora programada.")
        return {"ok": False, "error": str(e), "fallos_seguidos": fallos}
    finally:
        lock.release()


def _alerta_segura(s: Settings, titulo: str, mensaje: str) -> None:
    try:
        send_alerta(s, titulo, mensaje)
    except Exception as e:
        log.error("Tampoco se pudo enviar la alerta por correo: %s", e)


def _heartbeat(s: Settings) -> None:
    s.heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
    s.heartbeat_path.write_text(str(int(time.time())))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Monitor de procesos SIUGJ")
    parser.add_argument("--once", action="store_true", help="hacer una consulta y terminar")
    parser.add_argument("--no-email", action="store_true", help="no enviar correo (las novedades quedan pendientes)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = load_settings()

    if args.once:
        res = run_check(s, origen="manual", notificar=not args.no_email)
        print(json.dumps({k: v for k, v in res.items() if k != "detalle"}, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger

    sched = BlockingScheduler(timezone=s.timezone)
    sched.add_job(run_check, CronTrigger(day_of_week=s.cron_days, hour=s.cron_hours, minute=0,
                                         timezone=s.timezone),
                  args=[s], id="consulta", max_instances=1, coalesce=True, misfire_grace_time=900)
    sched.add_job(_heartbeat, "interval", minutes=5, args=[s], id="heartbeat")
    _heartbeat(s)
    if s.run_on_start and en_horario(s):
        sched.add_job(run_check, args=[s, "arranque"], id="arranque")
    log.info("Programador activo: días=%s horas=%s zona=%s", s.cron_days, s.cron_hours, s.timezone)
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
