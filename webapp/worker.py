"""First code a worker process runs. Imports nothing heavy at the top: with "spawn" (Windows) the safety switches in
the environment must be in place before jobs.py loads GDAL, and they are, because the server set them before."""


def run(conn, limits):
    from .jobs import serve
    serve(conn, limits)
