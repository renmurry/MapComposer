import os
import sys
import tempfile
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# keep test settings and uploads away from the real user folders
os.environ.setdefault("MAPCOMPOSER_HOME", tempfile.mkdtemp(prefix="mc_home_"))
os.environ.setdefault("MAPCOMPOSER_WORKDIR", tempfile.mkdtemp(prefix="mc_web_"))
os.environ.setdefault("MAPCOMPOSER_UPLOADS_PER_10_MIN", "1000")
os.environ.setdefault("MAPCOMPOSER_MAX_UPLOAD_MB", "20")
SAMPLES = os.path.join(ROOT, "samples")


class Site:
    """The website through Flask's test client, waiting for jobs the way the page does."""

    def __init__(self):
        from webapp import server
        self.server, self.c = server, server.app.test_client()

    def wait(self, r, seconds=100):
        """Response of a POST -> (state, result or error text)."""
        j = r.get_json()
        assert r.status_code == 202, (r.status_code, j)
        end = time.time() + seconds
        while time.time() < end:
            s = self.c.get(f"/api/jobs/{j['job']}").get_json()
            if s["state"] == "done":
                return "done", s["result"]
            if s["state"] in ("failed", "replaced"):
                return s["state"], s.get("error")
            time.sleep(0.05)
        raise AssertionError("the job did not finish")

    def ok(self, r):
        state, value = self.wait(r)
        assert state == "done", value
        return value

    def upload(self, *files):
        """files: (name, bytes) pairs. Returns the raw response."""
        import io
        return self.c.post("/api/sessions", data={"files": [(io.BytesIO(b), n) for n, b in files]}, content_type="multipart/form-data")

    def sample(self, name="northeast_states"):
        return self.ok(self.c.post(f"/api/sessions/sample/{name}"))["session"]

    def draw(self, sid, kind="preview", layers=None, **m):
        return self.c.post(f"/api/sessions/{sid}/{kind}", json={"map": m, "layers": layers or []})


@pytest.fixture(scope="session")
def site():
    s = Site()
    yield s
    s.server.engine.close()
