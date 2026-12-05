FROM python:3.11-slim

# Establecer variables de entorno
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONWARNINGS="ignore::UserWarning"
ENV POETRY_NO_INTERACTION=1
ENV POETRY_VENV_IN_PROJECT=1
ENV POETRY_CACHE_DIR=/tmp/poetry_cache

# Sin dependencias de compilación: psycopg2-binary, cryptography, lxml,
# pillow y grpcio se instalan desde wheels manylinux precompilados.
# No reintroducir build-essential/libpq-dev salvo que aparezca una
# dependencia sin wheel; verificarlo con un `docker build` antes.

# Crear directorio de trabajo
WORKDIR /app

# Copiar archivos de dependencias
COPY requirements.txt .

# Instalar dependencias de Python
RUN pip install --no-cache-dir -r requirements.txt

# Copiar el código de la aplicación
COPY . .

# Crear directorio para uploads
RUN mkdir -p uploads/documents uploads/temp

# Exponer el puerto
EXPOSE 8000

# Default command (production): no --reload, port via $PORT (Render
# injects it, default 10000) and proxy headers trusting only
# $FORWARDED_ALLOW_IPS (on Render: "*" or the internal CIDR seen in logs).
CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}"
