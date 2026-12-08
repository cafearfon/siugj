# Despliegue en Synology (Container Manager)

## Requisitos

- DSM 7.2 o superior con el paquete **Container Manager** instalado (Centro de paquetes).
- NAS con procesador **Intel/AMD (x86-64)** o **ARM64**. Los modelos ARM de 32 bits no sirven, porque Chromium no corre ahí.
- Unos **3 GB libres** en disco, para la imagen base con Chromium, y **1 GB de RAM** disponible.
- Acceso del NAS a internet (Docker Hub / mcr.microsoft.com y siugj.ramajudicial.gov.co).

## 1. Preparar el paquete (en el PC)

```powershell
cd F:\claude\projects\siugj
.\scripts\empaquetar-nas.ps1 -NasHost 192.168.1.50   # usa la IP de tu NAS
```

Se crea `dist\siugj\`, una carpeta con el código, el `docker-compose.yml` y un `.env` ya adaptado al NAS (`MCP_BIND=0.0.0.0`). El `.env` contiene tus credenciales: cópialo solo al NAS.

## 2. Copiar al NAS

1. Abre **File Station**. Si no existe la carpeta compartida `docker`, créala en *Panel de control → Carpeta compartida*.
2. Sube la carpeta `dist\siugj` completa a `docker`, de modo que quede `/docker/siugj/docker-compose.yml`.
3. Comprueba que `.env` se copió. File Station oculta los archivos que empiezan por punto; puedes subirlo arrastrándolo junto con el resto.

## 3. Crear el proyecto

1. **Container Manager → Proyecto → Crear**.
2. Nombre del proyecto: `siugj`.
3. Ruta: `/docker/siugj`.
4. Origen: **"Usar el docker-compose.yml existente"**.
5. Siguiente → en "Configuración del portal web" no actives nada → **Listo**.

El NAS descarga la imagen base de Playwright (~2 GB) y construye la imagen. Esto tarda entre 5 y 15 minutos la primera vez.

## 4. Verificar

En **Container Manager → Proyecto → siugj**:

- Deben aparecer `siugj-monitor-1` y `siugj-mcp-1` en verde, con estado **"En buen estado" (healthy)** a los pocos minutos.
- **Registro de `siugj-monitor-1`**: debe aparecer `Programador activo`. Si estás dentro del horario, también `Consulta terminada: {'ok': True, 'linea_base': True, ...}`.
- Fuera del horario no se hace consulta al arrancar. La primera llegará en la siguiente hora programada.

## 5. Firewall

Si el firewall de DSM está activo (*Panel de control → Seguridad → Cortafuegos*), agrega una regla que permita el **puerto TCP 8765** desde tu red local (p. ej. `192.168.1.0/24`). **No abras** este puerto en el router hacia internet.

## 6. Apagar la copia del PC (importante)

Si el monitor sigue corriendo en el PC y también en el NAS, **recibirás cada correo dos veces**. En el PC:

```powershell
cd F:\claude\projects\siugj
docker compose down
```

## 7. Conectar Claude Code al NAS

En el PC, reemplaza el registro local por el del NAS (`<TOKEN>` es el `MCP_TOKEN` de tu `.env`):

```
claude mcp remove siugj
claude mcp add --transport http siugj http://192.168.1.50:8765/mcp --header "Authorization: Bearer <TOKEN>"
claude mcp list
```

## Actualizar a una versión nueva

1. En el PC, vuelve a ejecutar `.\scripts\empaquetar-nas.ps1 -NasHost <IP>`.
2. Copia `dist\siugj` sobre `/docker/siugj`, reemplazando los archivos.
3. **Container Manager → Proyecto → siugj → Acción → Detener**, luego **Compilar** (Build) y **Iniciar**.

Los datos (línea base e historial) están en el volumen `siugj_siugj-data` y no se pierden al actualizar.

## Alternativa por SSH

Si tienes SSH habilitado (*Panel de control → Terminal y SNMP*):

```bash
cd /volume1/docker/siugj
sudo docker compose up -d --build
sudo docker compose ps
sudo docker compose logs -f monitor
```

## Problemas frecuentes

| Síntoma | Causa probable |
|---|---|
| El proyecto no compila: `no matching manifest` | El NAS es ARM de 32 bits: no es compatible |
| Contenedor `monitor` se reinicia: `Falta la variable de entorno` | Falta el `.env` en `/docker/siugj` |
| Claude no conecta: `401` | El token del `claude mcp add` no coincide con `MCP_TOKEN` |
| Claude no conecta: `421` / `Invalid Host` | La IP usada no está en `MCP_ALLOWED_HOSTS` del `.env` |
| Claude no conecta: tiempo agotado | Firewall de DSM: abre el puerto 8765 a la red local |
| `Target page, context or browser has been closed` en el registro | Poca memoria: cierra otros paquetes o sube `mem_limit` |
