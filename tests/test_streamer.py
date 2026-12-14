"""Browser regressions using the served script with a local DOM and no network."""

from pathlib import Path
import shutil
import subprocess


def test_streamer_controls():
    node = shutil.which("node") or shutil.which("nodejs")
    assert node, "Node.js is required for the UI tests"
    subprocess.run([node, str(Path(__file__).with_name("streamer.cjs"))], check=True, timeout=30)
