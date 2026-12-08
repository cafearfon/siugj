# Imagen oficial de Playwright: trae Chromium y sus dependencias del sistema.
# La versión debe coincidir con la de playwright en requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=America/Bogota \
    DATA_DIR=/data

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app

# Usuario sin privilegios (incluido en la imagen de Playwright) y volumen de datos.
RUN mkdir -p /data && chown pwuser:pwuser /data
USER pwuser
VOLUME ["/data"]

# Sano si el programador escribió su latido en los últimos 15 minutos.
HEALTHCHECK --interval=5m --timeout=10s --start-period=1m \
  CMD python -c "import os,time,sys; p='/data/heartbeat'; sys.exit(0 if os.path.exists(p) and time.time()-os.path.getmtime(p)<900 else 1)"

CMD ["python", "-m", "app.monitor"]
