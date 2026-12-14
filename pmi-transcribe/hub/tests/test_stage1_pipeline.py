import json

import numpy as np

from pmi_hub.cli import main
from pmi_hub.config import Glossary
from pmi_hub.pipeline import audio
from pmi_hub.pipeline.asr.base import AsrEngine, RawWord, build_initial_prompt, drop_repetition_loops
from pmi_hub.pipeline.diarize import Turn
from pmi_hub.pipeline.export import to_srt, to_vtt
from pmi_hub.pipeline.glossary import apply_glossary
from pmi_hub.pipeline.merge import AUDIENCE, MODERATOR, default_speaker_map, merge
from pmi_hub.pipeline.transcript import Transcript, Word
from pmi_hub.pipeline.vad import keep_speech, speech_timestamps

from .conftest import TALK, make_long_fixture


def words(text: str, t0: float = 0.0, step: float = 0.4, speaker: str = "") -> list[Word]:
    return [Word(w, round(t0 + i * step, 2), round(t0 + i * step + 0.3, 2), speaker=speaker)
            for i, w in enumerate(text.split())]


def test_glossary_fixes_multiword_terms_and_logs():
    tr = Transcript(words=words("read the PM Bok guide, get a P M P and log your PDU's today"))
    g = Glossary(terms=["PMBOK", "PMP", "Agile"], replacements={"pm bok": "PMBOK", "p m p": "PMP", "pdu's": "PDUs"})
    apply_glossary(tr, g)
    assert tr.text == "read the PMBOK guide, get a PMP and log your PDUs today"
    assert [r.replacement for r in tr.replacements] == ["PMBOK", "PMP", "PDUs"]
    assert tr.words[2].start == 0.8 and tr.words[2].end == 1.5  # merged words keep the span


def test_glossary_leaves_ordinary_words():
    tr = Transcript(words=words("we use agile methods"))
    apply_glossary(tr, Glossary(terms=["Agile"]))
    assert tr.text == "we use agile methods" and not tr.replacements


def test_merge_and_speaker_map():
    tr = Transcript(words=words("Welcome our speaker.", 0, speaker="") + words(
        "Thanks. Long talk about plans and value and teams and more.", 2) + words("Question here?", 8))
    turns = [Turn(0, 1.5, "S1"), Turn(1.9, 7.0, "S0"), Turn(7.9, 9.5, "S2")]
    merge(tr, turns)
    assert [s.speaker for s in tr.segments] == ["S1", "S0", "S2"]
    m = default_speaker_map(tr, ["Avery Lindqvist"])
    assert m == {"S0": "Avery Lindqvist", "S1": MODERATOR, "S2": AUDIENCE}


def test_repetition_loop_removed():
    ws = words("thank you " * 10 + "and goodbye")
    out = drop_repetition_loops(ws)
    assert " ".join(w.text for w in out) == "thank you and goodbye"


def test_initial_prompt_is_bounded():
    p = build_initial_prompt(["PMBOK"] * 400, ["Avery Lindqvist"])
    assert p.startswith("Speakers: Avery Lindqvist.") and len(p) <= 601


def test_vad_finds_speech_and_maps_time(tmp_path):
    wav = audio.normalize(TALK, tmp_path / "a.wav")
    pcm = audio.load_wav_16k(wav)
    chunks = speech_timestamps(pcm)
    assert len(chunks) >= 3  # gaps between utterances are detected
    speech, smap = keep_speech(pcm, chunks)
    assert len(speech) < len(pcm)
    # a point inside the 2nd speech region maps back into that region of the original
    s0, s1, o0 = smap.regions[1]
    mid = (s0 + s1) / 2
    assert abs(smap.to_original(mid) - (o0 + (mid - s0))) < 1e-6


class ShiftEngine(AsrEngine):
    """Engine that reports one word per VAD region at time 0 of that region (checks remapping)."""

    name = "shift"

    def transcribe_array(self, audio_arr: np.ndarray, *, language: str, initial_prompt: str):
        return [RawWord("x", 0.0, 0.5), RawWord("y", len(audio_arr) / 16000 - 0.5, len(audio_arr) / 16000)]


def test_engine_timestamps_are_in_original_time(tmp_path):
    wav = audio.normalize(TALK, tmp_path / "a.wav")
    tr = ShiftEngine().transcribe_file(wav)
    speech, _ = keep_speech(audio.load_wav_16k(wav))
    # the last word sits at the end of the speech-only audio; remapped, the removed silences are added back
    assert tr.words[-1].end > len(speech) / 16000 + 1.0
    assert tr.words[-1].end <= tr.duration + 0.01
    assert tr.asr["engine"] == "shift" and tr.asr["rtf"] is not None


def test_subtitles():
    tr = Transcript(words=words("one two three four five six seven eight nine ten eleven twelve", 0, 0.7, "S0"))
    merge(tr, [Turn(0, 100, "S0")])
    srt = to_srt(tr, {"S0": "Avery"})
    assert srt.startswith("1\n00:00:00,000 --> ") and "[Avery] one" in srt
    assert to_vtt(tr, {}).startswith("WEBVTT")


def test_cli_run_end_to_end_on_fixture(ctx, talk, tmp_path, capsys):
    out = tmp_path / "out"
    rc = main(["run", str(talk), "--room", "A", "--out", str(out)])
    assert rc == 0, capsys.readouterr()
    files = sorted(p.name for p in out.iterdir())
    assert files == ["session-1.json", "session-1.md", "session-1.srt", "session-1.vtt"]
    md_all = (out / "session-1.md").read_text()
    md, journal = md_all.split("## Glossary corrections")
    assert "PM Bok → PMBOK" in journal  # every replacement is logged
    # glossary fixed the ASR mistakes; scheduled speaker and moderator recognized
    for fixed in ("PMBOK", "WBS", "critical path", "Earned value", "PMP", "PDUs", "RACI"):
        assert fixed in md, fixed
    assert "PM Bok" not in md and "racy" not in md
    assert "**Avery Lindqvist**" in md and "**Moderator**" in md and "**Audience**" in md
    data = json.loads((out / "session-1.json").read_text())
    assert data["replacements"] and all("start" in w for w in data["words"])


def test_ten_minute_fixture_processed(ctx, tmp_path, capsys):
    long = make_long_fixture(tmp_path / "2027-03-12_0905_long.m4a", minutes=10)
    rc = main(["run", str(long), "--room", "A", "--until", "merge", "--out", str(tmp_path / "o")])
    assert rc == 0, capsys.readouterr()
    tr = json.loads((tmp_path / "o" / "session-1.json").read_text())
    assert tr["duration"] >= 600
    assert sum(1 for r in tr["replacements"] if r["replacement"].startswith("PMBOK")) >= 12
