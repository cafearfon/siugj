# Despliegue con Portainer (Stack desde Git)

Portainer clona este repositorio, construye la imagen en el NAS y toma las credenciales de las variables del stack. El `.env` nunca se sube a GitHub.

## Requisitos

- Portainer CE/BE 2.19 o superior, conectado al Docker del NAS.
- NAS con procesador Intel/AMD (x86-64) o ARM64, unos 3 GB libres en disco y 1 GB de RAM.

## 1. Preparar las variables (en el PC)

```powershell
cd F:\claude\projects\siugj
.\scripts\empaquetar-nas.ps1
```

Genera `dist\siugj\.env` con tus credenciales y lo necesario para el NAS (`MCP_BIND=0.0.0.0`, `MCP_ALLOWED_HOSTS=*`). Lo cargarás en Portainer en el paso 2.

## 2. Crear el stack

1. **Stacks → + Add stack**.
2. **Name:** `siugj`.
3. **Build method:** **Repository**.
4. Repositorio:
   - **Repository URL:** `https://github.com/cafearfon/siugj`
   - **Repository reference:** `refs/heads/main`
   - **Compose path:** `docker-compose.yml`
   - **Authentication:** desactivado (el repositorio es público)
5. **GitOps updates:** déjalo desactivado de momento (ver "Actualizar" más abajo).
6. **Environment variables → Load variables from .env file**: selecciona `dist\siugj\.env`. Revisa que aparezcan estas variables:

   | Variable | Valor |
   |---|---|
   | `SIUGJ_USER`, `SIUGJ_PASSWORD` | tu cuenta SIUGJ |
   | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`, `MAIL_TO` | correo |
   | `MCP_TOKEN` | token del servidor MCP |
   | `MCP_BIND` | `0.0.0.0` (para usar el MCP desde la red local) |
   | `MCP_ALLOWED_HOSTS` | `*`, o `IP-DEL-NAS:*` |

   También puedes escribirlas a mano en *Advanced mode*, con una línea por variable en formato `NOMBRE=valor`.
7. **Deploy the stack**.

La primera vez el NAS descarga la imagen base de Playwright (~2 GB) y construye la imagen: tarda entre 5 y 15 minutos. Si la pantalla de Portainer agota el tiempo de espera, el despliegue sigue en segundo plano. Revisa **Containers** pasados unos minutos.

## 3. Verificar

- En **Containers** deben aparecer `siugj-monitor-1` y `siugj-mcp-1` con estado **healthy**.
- En **siugj-monitor-1 → Logs** debe aparecer `Programador activo`. Dentro del horario, también `Consulta terminada: {'ok': True, 'linea_base': True, ...}`.
- Si falta una variable, el despliegue falla con un mensaje como `required variable SIUGJ_USER is missing a value`.

## 4. Después del despliegue

1. **Firewall de DSM:** permite el puerto TCP **8765** desde tu red local. No lo abras hacia internet.
2. **Apaga la copia del PC** con `docker compose down`, o recibirás los correos dos veces.
3. **Conecta Claude Code al NAS:**
   ```
   claude mcp remove siugj
   claude mcp add --transport http siugj http://IP-DEL-NAS:8765/mcp --header "Authorization: Bearer <MCP_TOKEN>"
   ```

## Actualizar cuando haya cambios en GitHub

La imagen se construye localmente con el nombre `siugj-monitor:latest`. Para que Portainer reconstruya con el código nuevo:

1. **Stacks → siugj → Stop this stack**.
2. **Images**: borra `siugj-monitor:latest`.
3. **Stacks → siugj → Pull and redeploy** (o *Redeploy from git repository*). Al no encontrar la imagen, la vuelve a construir con el código nuevo.

Los datos (línea base e historial) están en el volumen `siugj_siugj-data` y se conservan.

## Cambiar una credencial

En **Stacks → siugj → Editor → Environment variables**, cambia el valor y pulsa **Update the stack**. Si el monitor estaba en pausa por una contraseña rechazada, se reanuda solo al detectar que la contraseña cambió.

## Problemas frecuentes

| Síntoma | Causa probable |
|---|---|
| `required variable ... is missing a value` | Falta esa variable en el stack |
| `no matching manifest for linux/arm` | NAS ARM de 32 bits: no es compatible |
| Claude no conecta: `401` | El token del `claude mcp add` no coincide con `MCP_TOKEN` |
| Claude no conecta: `421` / `Invalid Host` | La IP del NAS no está en `MCP_ALLOWED_HOSTS` |
| Claude no conecta: tiempo agotado | Falta `MCP_BIND=0.0.0.0` o el firewall de DSM bloquea el puerto 8765 |
| Tras un "Pull and redeploy" sigue el código viejo | No se borró la imagen `siugj-monitor:latest` antes de redesplegar |
