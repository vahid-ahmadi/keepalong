"""Languages: names and codes, steady detection, model guard, cleanup in many scripts. All text is invented."""
import pytest

from keepalong import languages, macapps, notes
from keepalong.config import Config
from keepalong.daemon import Daemon
from keepalong.transcribe import Cleaner, Whisper


def test_all_whisper_languages_normalize():
    assert len(languages.LANGUAGES) == 100
    for code, name in languages.LANGUAGES.items():
        assert languages.normalize(code) == languages.normalize(name) == code
    assert [languages.normalize(v) for v in ("Farsi", "pt-BR", "zh_Hans", "AUTO")] == ["fa", "pt", "zh", "auto"]
    with pytest.raises(ValueError):
        languages.normalize("Klingon")


def test_english_only_model_refuses_other_languages():
    languages.check("/m/ggml-base.en.bin", "en")
    languages.check("/m/ggml-large-v3-turbo-q5_0.bin", "fa")
    for model, lang in (("/m/ggml-base.en.bin", "fa"), ("/m/ggml-small.en-q5_1.bin", "auto")):
        with pytest.raises(ValueError):
            languages.check(model, lang)


def test_tracker_ignores_unsure_fragments_but_follows_a_real_switch():
    t = languages.Tracker()
    assert t.resolve("tr", 0.13) == "tr" and t.current is None  # nothing better known yet
    assert t.resolve("fa", 0.94) == "fa"
    assert t.resolve("en", 0.80) == "fa"
    assert t.resolve("en", 0.99) == "en"
    assert t.resolve("fa", 0.50) == "en"


def test_unsure_utterance_is_redone_in_the_recordings_language(monkeypatch, tmp_path):
    w = Whisper("server", "model", tmp_path / "s")
    asked = []

    def infer(pcm, language):
        asked.append(language)
        if language == "auto":
            return {"text": "Nehle", "detected_language": "turkish", "detected_language_probability": 0.13}
        return {"text": "بله"}
    monkeypatch.setattr(w, "_infer", infer)
    t = languages.Tracker()
    t.resolve("fa", 0.95)
    assert w.transcribe(b"", "auto", t) == "بله"
    assert w.transcribe(b"", "fr") == "بله"
    assert asked == ["auto", "fa", "fr"]


@pytest.mark.parametrize("text, count", [
    ("بانک مرکزی نرخ بهره را بالا برد. خانوارها بیشتر پس‌انداز می‌کنند؟", 2),
    ("中央銀行は金利を引き上げました。家計は貯蓄しています。", 2),
    ("央行再次提高了利率。家庭储蓄比去年更多！", 2),
    ("केंद्रीय बैंक ने दरें बढ़ा दी हैं। परिवार बचत कर रहे हैं।", 2),
    ("Центральный банк повысил ставки. Семьи сберегают больше.", 2),
    ("ธนาคารกลางขึ้นดอกเบี้ยอีกครั้ง", 1),
    ("Growth was 0.8% this year. Rates rose.", 2),
])
def test_cleaner_splits_and_keeps_every_script(text, count):
    c = Cleaner()
    got = c.sentences(text)
    assert len(got) == count and "".join(got).replace(" ", "") == text.replace(" ", "")
    assert c.sentences(text) == []  # the mic re-hearing the call is still dropped


def test_cleaner_drops_invented_credits():
    for ghost in ("Thank you.", "Sous-titres réalisés par la communauté d'Amara.org",
                  "Untertitel der Amara.org-Community", "ご視聴ありがとうございました"):
        assert Cleaner().sentences(ghost) == []


def test_daemon_rejects_bad_language_before_making_a_folder(tmp_path):
    d = Daemon.__new__(Daemon)
    d.cfg = Config(meetings_dir=str(tmp_path / "M"), model="/m/ggml-base.en.bin", language="en")
    assert d.start("Call", language="Persian")["ok"] is False
    assert d.start("Call", language="Klingon")["ok"] is False
    assert not (tmp_path / "M").exists()


def test_notes_language_keeps_english_headings():
    assert "text in French" in notes._in_language(Config(notes_language="French"), "x")
    assert "main language" in notes._in_language(Config(notes_language="same"), "x")


def test_siri_script_quotes_the_path():
    assert '"/a \\"b\\"/keepalong"' in macapps.siri_script('/a "b"/keepalong', "start", "ok")


@pytest.mark.parametrize("args, sent", [(["stop"], None), (["stop", "--no-summary"], False)])
def test_stop_leaves_notes_to_the_auto_summarize_setting(monkeypatch, args, sent):
    from keepalong import cli
    bodies = []
    monkeypatch.setattr(cli, "daemon_call", lambda path, body=None: bodies.append(body) or {"ok": True})
    cli.main(args)
    assert bodies[0]["summarize"] is sent


def test_audio_is_off_by_default_and_can_be_turned_on(monkeypatch, tmp_path):
    from keepalong import config, daemon
    monkeypatch.setattr(config, "SUPPORT", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    d = Daemon.__new__(Daemon)
    d.cfg = daemon.load()
    assert d.cfg.keep_audio is False
    d.set_keep_audio(True)
    assert d.cfg.keep_audio and daemon.load().keep_audio
