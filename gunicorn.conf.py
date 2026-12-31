# Web server settings for the MapComposer website (used by Render and the Dockerfile).
# One server process holds the queue; maps are drawn in a separate worker process, so the threads here only
# take uploads and answer "is my map ready?". They stay free while a map is being drawn.
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1                   # must stay 1: the queue lives in this process
threads = 16
timeout = 120
graceful_timeout = 25
keepalive = 75                # longer than the host's own connections stay idle, so none is cut mid-request
limit_request_line = 4094
worker_tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else None


def post_worker_init(worker):
    """Load the map engine before the first visitor needs it."""
    from webapp.server import start_background
    start_background()
