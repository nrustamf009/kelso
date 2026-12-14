import importlib.util
import sys
from pathlib import Path

from pmi_hub.settings import PROJECT_ROOT


def _bench():
    path = PROJECT_ROOT / "scripts" / "bench_asr.py"
    spec = importlib.util.spec_from_file_location("bench_asr", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_asr"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_wer_and_term_accuracy():
    b = _bench()
    assert b.wer("the PMBOK guide is here", "the PMBOK guide is here") == 0.0
    assert abs(b.wer("a b c d", "a x c") - 0.5) < 1e-9
    assert b.term_accuracy("PMP and PMBOK and PMP", "pmp and pm bok", ["PMP", "PMBOK"]) == (1, 3)


def test_bench_script_has_usage():
    assert "RTF" in Path(PROJECT_ROOT / "scripts" / "bench_asr.py").read_text()
