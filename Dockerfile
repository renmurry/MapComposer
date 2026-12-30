# MapComposer test site in a box. Works on any host that runs Docker images.
# The defaults below fit a small free server (512 MB memory); raise them on a bigger one.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MAPCOMPOSER_MAX_UPLOAD_MB=50 \
    MAPCOMPOSER_PAPERS=A4,A3 \
    MAPCOMPOSER_MAX_DPI=200 \
    MAPCOMPOSER_PDF_DPI=200 \
    MAPCOMPOSER_KEEP_HOURS=2 \
    PORT=8000

WORKDIR /app
COPY requirements-core.txt requirements-web.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt

COPY mapcomposer ./mapcomposer
COPY webapp ./webapp
COPY samples ./samples

RUN useradd --create-home mapper
USER mapper
EXPOSE 8000
# one worker process (one map drawn at a time keeps memory low), a few threads for uploads
CMD gunicorn --workers 1 --threads 4 --timeout 180 --bind 0.0.0.0:${PORT} webapp.server:app
