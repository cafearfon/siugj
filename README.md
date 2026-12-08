# Monitor SIUGJ

Consulta los procesos judiciales de una cuenta en [SIUGJ](https://siugj.ramajudicial.gov.co/) (Rama Judicial de Colombia) **de lunes a viernes, cada hora de 8:00 a 18:00 (hora de Bogotá)**, y envía un correo **solo cuando hay novedades** desde la consulta anterior. Incluye un servidor MCP para consultarlo desde Claude.

## Qué se detecta

| Novedad | Fuente en SIUGJ |
|---|---|
| Actuación nueva | Pestaña "Actuaciones del proceso" de cada instancia |
| Documento nuevo | "Documentos del Proceso" |
| Cambio de estado (p. ej. Activo → Cerrado) | "Datos del Proceso Judicial" |
| Instancia nueva (p. ej. el proceso sube al Tribunal o a la Corte) | Árbol de procesos de la cuenta |

La primera consulta solo guarda la **línea base**: no envía correo.

### PDF adjuntos

El correo adjunta los PDF relacionados con cada novedad:

- **Documento nuevo** en PDF: se adjunta el propio documento.
- **Actuación** que cita archivos en "Documentos Adjuntos:" (p. ej. notificaciones): se buscan por nombre entre los documentos del proceso y se adjuntan los PDF.

Límites: `ATTACH_MAX_FILE_MB` (10 MB por archivo) y `ATTACH_MAX_TOTAL_MB` (15 MB por correo). Lo que no se adjunta (por tamaño, porque falló la descarga o porque no se encontró) se indica en el correo, junto a la novedad. Si el servidor de correo rechaza el mensaje con adjuntos, se reenvía sin ellos. Se desactiva con `ATTACH_PDFS=false`.

## Arquitectura

```
docker compose
├─ monitor  → APScheduler (L-V, 8-18 h) → login (Playwright) → API interna de SIUGJ
│                                         → compara con SQLite → correo SMTP si hay novedades
└─ mcp      → servidor MCP HTTP en 127.0.0.1:8765/mcp (token Bearer)
   volumen siugj-data:/data  (siugj.db, heartbeat, lock)
```

- El inicio de sesión usa un navegador (Chromium sin ventana) porque la página cifra las credenciales con JavaScript. Después, los datos se piden directamente a los endpoints internos con la cookie de la sesión.
- `app/siugj_client.py`: login y consultas · `app/store.py`: SQLite y detección de cambios · `app/notify.py`: correo · `app/monitor.py`: programador · `app/mcp_server.py`: servidor MCP.

## Instalación

1. Copia `.env.example` a `.env` y completa los valores (cuenta SIUGJ, SMTP, `MCP_TOKEN`).
2. Construye e inicia:
   ```
   docker compose up -d --build
   ```
3. Revisa:
   ```
   docker compose ps
   docker compose logs -f monitor
   ```

## Despliegue en NAS Synology

- **Con Portainer** (stack desde este repositorio): ver **[PORTAINER.md](PORTAINER.md)**.
- **Con Container Manager**: ver **[SYNOLOGY.md](SYNOLOGY.md)**.

Para Container Manager: Resumen: `.\scripts\empaquetar-nas.ps1`, copiar `dist\siugj` a `/docker/siugj` y crear el proyecto en Container Manager. En el NAS el MCP escucha en la red local (`MCP_BIND=0.0.0.0`).

## Servidor MCP

Registro en Claude Code (reemplaza `<TOKEN>` por el valor de `MCP_TOKEN`):

```
claude mcp add --transport http siugj http://localhost:8765/mcp --header "Authorization: Bearer <TOKEN>"
```

| Herramienta | Uso |
|---|---|
| `listar_procesos` | Instancias de la cuenta: despacho, estado, conteos, última actuación |
| `novedades_recientes(dias)` | Lo detectado como nuevo en los últimos días |
| `historial(cup, tipo, limite)` | Últimas actuaciones o documentos guardados |
| `consultar_ahora(enviar_correo)` | Consulta inmediata (~30 s) |
| `estado_monitor` | Últimas ejecuciones, errores, pausas |
| `enviar_correo_prueba` | Verifica la configuración SMTP |
| `reanudar_monitor` | Quita la pausa por login rechazado |

## Comportamiento ante fallos

- **Login rechazado:** el monitor **se pausa** y envía una alerta, para no bloquear la cuenta con intentos repetidos. Se reanuda al cambiar las credenciales en `.env` y reiniciar (`docker compose up -d`), o con `reanudar_monitor`.
- **Errores de red o del sitio:** se reintenta en la siguiente hora. Tras 3 fallos seguidos (`FAILURE_ALERT_THRESHOLD`) se envía una alerta, y otra cuando se recupera.
- **Correo que no sale:** las novedades quedan pendientes y se reenvían en la siguiente consulta.
- **Respuesta vacía de SIUGJ:** se trata como error, nunca como "cambio".

## Operación

```
docker compose run --rm monitor python -m app.monitor --once   # consulta manual
docker compose restart                                          # tras editar .env
docker compose down                                             # detener (los datos quedan en el volumen)
```

Pruebas (sin red): `python -m pytest -q tests`

## Variables opcionales

`CRON_DAYS` (mon-fri), `CRON_HOURS` (8-18), `RUN_ON_START` (true), `FAILURE_ALERT_THRESHOLD` (3), `MCP_ALLOWED_HOSTS` (localhost:\*,127.0.0.1:\*).

## Notas

- El sitio no publica una API: si SIUGJ cambia sus endpoints internos, las consultas fallarán y llegará la alerta de fallos seguidos.
- Los festivos no se excluyen. Para excluirlos habría que agregar un calendario de festivos de Colombia en `app/monitor.py`.
