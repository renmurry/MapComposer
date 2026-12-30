import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# keep test settings and uploads away from the real user folders
os.environ.setdefault("MAPCOMPOSER_HOME", tempfile.mkdtemp(prefix="mc_home_"))
os.environ.setdefault("MAPCOMPOSER_WORKDIR", tempfile.mkdtemp(prefix="mc_web_"))
SAMPLES = os.path.join(ROOT, "samples")
