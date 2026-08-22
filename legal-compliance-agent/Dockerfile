# Imagen para desplegar en AWS (App Runner / ECS / EC2) o Azure (Container Apps).
#
# Hugging Face Spaces NO usa este archivo: el README.md declara `sdk: streamlit`
# y la plataforma construye el entorno desde requirements.txt.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    RUNTIME_DIR=/tmp/compliance_agent \
    PUBLIC_DEMO=1

WORKDIR /app

# Las dependencias primero, para aprovechar la caché de capas de Docker.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# La app no necesita privilegios: corre como usuario sin root.
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p "$RUNTIME_DIR" \
    && chown -R appuser:appuser /app "$RUNTIME_DIR"
USER appuser

EXPOSE 8000

# Streamlit expone /_stcore/health para health checks del balanceador.
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import os,sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/_stcore/health', timeout=4).status==200 else 1)"

# Forma shell (no JSON) para que ${PORT} se expanda: las plataformas de
# contenedores inyectan el puerto por variable de entorno.
CMD streamlit run app.py \
    --server.port=${PORT} \
    --server.address=0.0.0.0 \
    --server.headless=true \
    --server.enableCORS=false \
    --server.enableXsrfProtection=true \
    --browser.gatherUsageStats=false
