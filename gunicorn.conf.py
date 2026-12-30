# Web server settings for the MapComposer test site (used by Render and the Dockerfile).
# One worker draws one map at a time, which keeps memory inside a small free server.
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
threads = 4
timeout = 180
