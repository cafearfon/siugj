<#
.SYNOPSIS
  Arma la carpeta dist\siugj (y dist\siugj-nas.zip) lista para copiar al NAS Synology.

.PARAMETER NasHost
  IP o nombre del NAS en la red local (p. ej. 192.168.1.50). Se agrega a MCP_ALLOWED_HOSTS.
  Si se omite, la verificación de Host del MCP queda desactivada ("*"); el token sigue siendo obligatorio.

.PARAMETER SinEnv
  No copiar el .env (lo crearás a mano en el NAS a partir de .env.example).

.EXAMPLE
  .\scripts\empaquetar-nas.ps1 -NasHost 192.168.1.50
#>
param(
    [string]$NasHost = "",
    [switch]$SinEnv
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $root "dist"
$out  = Join-Path $dist "siugj"

if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force (Join-Path $out "app") | Out-Null

Copy-Item (Join-Path $root "app\*.py") (Join-Path $out "app")
foreach ($f in "Dockerfile", "docker-compose.yml", "requirements.txt", ".env.example", ".dockerignore",
               "README.md", "SYNOLOGY.md", "PORTAINER.md") {
    Copy-Item (Join-Path $root $f) $out
}

if (-not $SinEnv) {
    $envFile = Join-Path $root ".env"
    if (-not (Test-Path $envFile)) { throw "No existe .env en $root" }
    $allowed = if ($NasHost) { "$($NasHost):*,localhost:*,127.0.0.1:*" } else { "*" }
    $lines = Get-Content $envFile | Where-Object { $_ -notmatch '^(MCP_BIND|MCP_ALLOWED_HOSTS|DATA_DIR)=' }
    $lines += ""
    $lines += "# --- Despliegue en NAS (agregado por empaquetar-nas.ps1) ---"
    $lines += "MCP_BIND=0.0.0.0"
    $lines += "MCP_ALLOWED_HOSTS=$allowed"
    # Synology lee el .env como UTF-8 sin BOM y con saltos de línea LF.
    [IO.File]::WriteAllText((Join-Path $out ".env"), (($lines -join "`n") + "`n"), (New-Object Text.UTF8Encoding $false))
}

# Saltos de línea LF en todos los archivos de texto (el NAS es Linux).
Get-ChildItem $out -Recurse -File | ForEach-Object {
    $t = [IO.File]::ReadAllText($_.FullName)
    [IO.File]::WriteAllText($_.FullName, ($t -replace "`r`n", "`n"), (New-Object Text.UTF8Encoding $false))
}

$zip = Join-Path $dist "siugj-nas.zip"
if (Test-Path $zip) { Remove-Item -Force $zip }
Compress-Archive -Path $out -DestinationPath $zip

Write-Host "Paquete listo:"
Write-Host "  Carpeta: $out"
Write-Host "  ZIP:     $zip"
if (-not $SinEnv) { Write-Host "  ATENCION: incluye .env con tus credenciales. No lo compartas." }
