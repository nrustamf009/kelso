"""Stage 12: the one-file preview has no placeholder wording, records with live words, and shows the hub's steps."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_preview_builds_without_placeholder_wording(tmp_path):
    out = tmp_path / "preview.html"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "static_preview.py"), str(out)], check=True,
                   cwd=ROOT / "hub", capture_output=True)
    page = out.read_text()
    visible = re.sub(r"<script>.*?</script>|<style>.*?</style>|data:[^\"')]+", "", page, flags=re.S)
    for word in ("DEMO", "Fall Summit", "Chapter Fall", "pretends", "not AI)", "(fictional)"):
        assert word not in visible, word
    assert "Sample event: the talks and people are fictional." in page
    # Try a recording: the viewer's voice through the page's dictation, else the sample talk with its timed words
    assert 'id="v-recorder"' in page and "Try a recording" in page and 'claude.use("dictation")' in page
    assert "const WORDS = [[" in page and "const TURNS = [[" in page and '"pim bok": "PMBOK"' in page
    # Home lists what waits for a person, not counters
    home = re.search(r'<template id="v-home".*?</template>', page, re.S).group(0)
    assert "Waiting for you" in home and "Try again" in home and "Assign a talk" in home
    assert "stats-row" not in home
