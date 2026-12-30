# MapComposer website in a box. Works on any host that runs Docker images.
# The defaults below fit a small free server (512 MB memory); raise them on a bigger one.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/app/.mplconfig \
    MAPCOMPOSER_MAX_UPLOAD_MB=50 \
    MAPCOMPOSER_PAPERS=A4,A3 \
    MAPCOMPOSER_MAX_DPI=200 \
    MAPCOMPOSER_PDF_DPI=200 \
    MAPCOMPOSER_KEEP_HOURS=2 \
    MAPCOMPOSER_JOB_MB=300 \
    MAPCOMPOSER_MAX_MPX=200 \
    MAPCOMPOSER_MAX_FEATURES=100000 \
    MAPCOMPOSER_DISK_MB=1500 \
    PORT=8000

WORKDIR /app
# the only system library the GIS packages expect from the outside
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*
COPY requirements-core.txt requirements-web.txt gunicorn.conf.py ./
RUN pip install --no-cache-dir -r requirements-web.txt

COPY mapcomposer ./mapcomposer
COPY webapp ./webapp
COPY samples ./samples
RUN useradd --create-home mapper \
    && python -c "import matplotlib.font_manager" && python -m compileall -q mapcomposer webapp \
    && chown -R mapper /app/.mplconfig
USER mapper
EXPOSE 8000
# gunicorn.conf.py: one server process with the queue; maps are drawn in a worker process of their own
CMD ["gunicorn", "webapp.server:app"]
