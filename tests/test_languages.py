"""Languages: names and codes, steady detection, model guard, cleanup in many scripts. All text is invented."""
import gzip
import hashlib
import sys
import time
from datetime import datetime, timedelta

import pytest

from keepalong import engines, languages, macapps, notes, storage
from keepalong.config import Config, load
from keepalong.daemon import Daemon
from keepalong.recorder import MeetingRouter, Recording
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
    assert t.resolve({"tr": 0.13, "en": 0.11}, 5, 2) == ("tr", False) and t.current is None  # nothing better yet
    assert t.resolve({"en": 0.95}, 4, 6) == ("en", False) and t.current is None  # six seconds giving "then": noise
    assert t.resolve({"de": 0.94}, 30, 3) == ("de", True)
    assert t.resolve({"en": 0.80}, 20, 2) == ("de", False)
    assert t.resolve({"en": 0.99}, 30, 2) == ("en", True)
    assert t.resolve({"de": 0.50}, 30, 2) == ("en", False)


def test_unclear_utterances_that_agree_settle_the_language_sooner_if_usual():
    def needed(t):
        return next(n for n in range(1, 9) if t.resolve({"de": 0.45, "nl": 0.4}, 20, 2) and t.current == "de")
    assert needed(languages.Tracker(usual=["de"])) < needed(languages.Tracker())


def test_detection_can_be_limited_to_some_languages():
    t = languages.Tracker(among=["fr", "de"])
    assert t.resolve({"en": 0.6, "fr": 0.3, "de": 0.01}, 30, 2) == ("fr", True)
    assert t.resolve({"en": 0.99}, 30, 2) == ("fr", False)


def test_corrected_lines_stay_in_order():
    text = "[10:00:01] Mic: a\n[10:00:09] Mic: c\n"
    assert storage.corrected(text, "", "[10:00:05] Mic: b\n").split("\n")[1] == "[10:00:05] Mic: b"
    assert storage.corrected(text, "[10:00:01] Mic: a\n", "") == "[10:00:09] Mic: c\n"


def test_early_wrong_lines_are_rewritten_once_the_language_is_clear(tmp_path):
    class Fake:
        def identify(self, pcm, language, tracker):
            if pcm == b"noise":
                return "How are you", tracker.resolve({"en": 0.5}, 9, 2)[0], False
            use, clear = tracker.resolve({"de": 0.99}, 30, 3)
            return "Guten Morgen zusammen.", use, clear

        def transcribe(self, pcm, language):
            return f"redone in {language}"
    folder = storage.new_meeting(tmp_path, "T")
    r = Recording(Config(meetings_dir=str(tmp_path)), Fake(), MeetingRouter(folder), [])
    now = datetime.now()
    for i, pcm in enumerate((b"noise", b"clear")):
        r.jobs.put((now + timedelta(seconds=i * 3), "Mic", pcm))
    r.jobs.put(None)
    r._worker()
    assert [l.split(": ", 1)[1] for l in storage.lines(folder)] == ["redone in de", "Guten Morgen zusammen."]
    assert r.heard == {"de"}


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
    t.resolve({"fa": 0.95}, 30, 3)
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


def test_cleaner_drops_an_echo_and_a_loop_but_no_real_words():
    now = datetime.now()

    def at(seconds):
        return now + timedelta(seconds=seconds)
    c = Cleaner()
    assert c.sentences("We need two more weeks for this.", "Call", at(0))
    assert not c.sentences("We need two more weeks for this", "Mic", at(1))
    assert c.sentences("The forecasts improved in the autumn quarter.", "Call", at(4))
    assert not c.sentences("The forecasts improves in the autumn quarter.", "Mic", at(4))  # the microphone hears the speakers
    for i, s in enumerate(("We need three more weeks for this.", "I agree with the plan.", "Revenue was 15 million last year.",
                           "We can do it by Friday.")):
        assert c.sentences(s, "Call", at(10 + i))
    for i, s in enumerate(("We need four more weeks for this.", "I disagree with the plan.", "Revenue was 50 million last year.",
                           "We cannot do it by Friday.", "We can't do it by Friday.")):
        assert c.sentences(s, "Mic", at(15 + i)), s  # one word apart, and it matters
    assert not c.sentences("I disagree with the plan.", "Mic", at(22))  # Whisper in a loop
    assert c.sentences("Yes.", "Mic", at(30)) and c.sentences("Yes.", "Call", at(34)) and c.sentences("Yes.", "Mic", at(50))
    assert c.sentences("Fine.", "Call", at(60)) and not c.sentences("Fine.", "Mic", at(60.5))
    assert not c.heard_twice


@pytest.mark.parametrize("call, mic", [
    ("Let's meet on Monday morning.", "Let's meet on Sunday morning."),
    ("Revenue will increase next year.", "Revenue will decrease next year."),
    ("We can do that by Friday.", "We can hardly do that by Friday."),
    ("I think he should do it.", "I think she should do it."),
    ("Wir können das am Freitag machen.", "Wir können das am Freitag nicht machen."),
    ("On peut le faire vendredi.", "On ne peut pas le faire vendredi."),
    ("我同意这个新的计划安排。", "我不同意这个新的计划安排。"),
    ("That is possible for all of us.", "That is impossible for all of us."),
    ("It costs fifteen thousand a year.", "It costs fifty thousand a year.")])
def test_a_reply_in_almost_the_same_words_is_kept(call, mic):
    now = datetime.now()
    for first, second in (((call, "Call"), (mic, "Mic")), ((mic, "Mic"), (call, "Call"))):
        c = Cleaner()
        assert c.sentences(*first, now) and c.sentences(*second, now + timedelta(seconds=1)) and not c.heard_twice


def test_an_echo_written_first_makes_way_for_the_call(tmp_path):
    class Says:
        def identify(self, pcm, language, tracker=None):
            return pcm.decode(), "en", True
    folder = storage.new_meeting(tmp_path, "T")
    r = Recording(Config(meetings_dir=str(tmp_path), language="en"), Says(), MeetingRouter(folder), ["mic", "system"])
    now = datetime(2026, 1, 5, 10, 0, 0)
    for seconds, who, text in ((0, "Mic", "Hello there. The council gave us four thousand pounds."),
                               (1, "Call", "The council gave us four thousand pounds."), (5, "Mic", "Then we drop the greenhouse.")):
        r.jobs.put((now + timedelta(seconds=seconds), who, text.encode()))
    r.jobs.put(None)
    r._worker()
    assert [l.split("] ")[1] for l in storage.lines(folder)] == ["Mic: Hello there.", "Call: The council gave us four thousand pounds.",
                                                              "Mic: Then we drop the greenhouse."]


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


# ------------------------------------------------------------------ Apple's speech models

def apple(tmp_path, answers, **config):
    """Apple's engine with a helper that answers with `answers`, whatever it hears."""
    helper = tmp_path / "speech"
    helper.write_text(f"#!{sys.executable}\nimport json, sys\n"
                      "if sys.argv[1] == 'get':\n    sys.exit(sys.argv[2] == 'da' and 'no internet' or 0)\n"
                      "for line in sys.stdin.buffer:\n    ask = json.loads(line)\n    sys.stdin.buffer.read(ask['bytes'])\n"
                      f"    print(json.dumps({{'error': None, 'results': [r for r in {answers!r} if r['language'] in ask['languages']]}}), flush=True)\n")
    helper.chmod(0o755)
    return engines.Apple(Config(engine="apple", speech_bin=str(helper), **config))


SAID = [{"language": "en", "text": "Diet central bangtar zensen", "confidence": 0.3, "reads_as": 0.0},
        {"language": "es", "text": "Shall we begin", "confidence": 0.96, "reads_as": 0.0},
        {"language": "de", "text": "Die Zentralbank hat die Zinsen erneut erhöht.", "confidence": 0.99, "reads_as": 1.0}]


def test_apple_finds_the_language_from_sureness_and_words(tmp_path):
    a = apple(tmp_path, SAID, detect_among=["en", "es", "de"])
    try:
        t = languages.Tracker()
        assert a.identify(b"\0" * 96000, "auto", t) == ("Die Zentralbank hat die Zinsen erneut erhöht.", "de", True)
        assert t.sure and t.current == "de"
        assert a.transcribe(b"\0" * 320, "en").startswith("Diet")  # a chosen language is not second-guessed
        a.proc.kill()
        a.proc.wait()
        assert a.transcribe(b"\0" * 320, "de")  # a helper that died is started again
    finally:
        a.stop()


def test_apple_is_not_sure_of_short_or_empty_sound(tmp_path):
    short = [{"language": "en", "text": "Yeah", "confidence": 0.6, "reads_as": 0.6}, {"language": "de", "text": "", "confidence": 0, "reads_as": 0}]
    a = apple(tmp_path, short, detect_among=["en", "de"])
    try:
        t = languages.Tracker()
        assert a.identify(b"\0" * 96000, "auto", t)[2] is False and not t.sure
    finally:
        a.stop()
    b = apple(tmp_path, [], detect_among=["en"])
    try:
        assert b.identify(b"\0" * 320, "auto", languages.Tracker()) == ("", None, False)
    finally:
        b.stop()


def test_apple_languages(tmp_path, monkeypatch):
    monkeypatch.setattr(languages, "of_this_mac", lambda: ["fa", "fr"])
    assert apple(tmp_path, [], usual_languages=["de"]).spoken() == ["de", "fr", "en"]  # Persian is not one of Apple's
    assert apple(tmp_path, [], detect_among=["fa"]).spoken() == []
    with pytest.raises(RuntimeError, match="Settings > Transcription > Language"):
        apple(tmp_path, [], detect_among=["fa"]).ensure()
    with pytest.raises(RuntimeError, match="internet"):
        apple(tmp_path, []).ensure("da")
    with pytest.raises(ValueError, match="Whisper"):
        engines.check(Config(engine="apple"), "fa")
    engines.check(Config(engine="apple"), "auto")


def test_a_model_download_is_whole_or_not_at_all(tmp_path, monkeypatch):
    good = tmp_path / "source"
    good.write_bytes(b"model")
    monkeypatch.setattr(engines, "SOURCE", tmp_path.as_uri() + "/")
    monkeypatch.setattr(engines, "FOLDER", tmp_path / "models")
    monkeypatch.setitem(engines.WHISPER, "small", ("source", 5, hashlib.sha256(b"model").hexdigest()))
    seen = []
    assert engines.fetch("small", seen.append).read_bytes() == b"model" and seen == [99]
    monkeypatch.setitem(engines.WHISPER, "small", ("source", 6, "0" * 64))
    with pytest.raises(OSError):
        engines.fetch("small")
    assert [p.name for p in (tmp_path / "models").iterdir()] == ["source"]  # no half file is left


# ------------------------------------------------------------------ tinyasr

def tiny(tmp_path, monkeypatch, heard, **config):
    """tinyasr's engine with a helper that hears `heard`, and writes "<language> of <asked>"."""
    monkeypatch.setattr(engines, "tiny_fetch", lambda codes, progress=None: None)
    helper = tmp_path / "tiny"
    helper.write_text(f"#!{sys.executable}\nimport json, sys\nfor line in sys.stdin.buffer:\n    ask = json.loads(line)\n"
                      f"    sys.stdin.buffer.read(ask['bytes'])\n    p = {heard!r} if len(ask['languages']) > 1 and 'use' not in ask else {{}}\n"
                      "    use = ask.get('use') or max(ask['languages'], key=lambda c: p.get(c, 0))\n"
                      "    text = ' '.join([use, 'of', *ask['languages'], ask['names'], 'and a few more words'])\n"
                      "    print(json.dumps({'language': use, 'text': text, 'probabilities': p}), flush=True)\n")
    helper.chmod(0o755)
    return engines.Tiny(Config(engine="tinyasr", tiny_bin=str(helper), **config))


def test_tinyasr_writes_the_language_it_hears(tmp_path, monkeypatch):
    a = tiny(tmp_path, monkeypatch, {"sr": 0.97, "en": 0.03}, detect_among=["en", "sr"])
    a.hint = "Ada"
    try:
        t = languages.Tracker()
        assert a.identify(b"\0" * 96000, "auto", t) == ("sr of en sr Ada and a few more words", "sr", True)
        assert t.current == "sr"
        assert a.transcribe(b"\0" * 320, "en").startswith("en of en")  # a chosen language is not second-guessed
        a.fetched = {"en"}  # the other language is still being downloaded
        assert a.identify(b"\0" * 320, "auto", t)[1:] == ("en", False)
    finally:
        a.stop()


def test_tinyasr_writes_an_unsure_sentence_in_the_language_of_the_recording(tmp_path, monkeypatch):
    a = tiny(tmp_path, monkeypatch, {"sr": 0.55, "en": 0.45}, detect_among=["en", "sr"])
    try:
        t = languages.Tracker()
        t.current, t.sure, t.evidence = "en", True, {"en": 1.0}
        assert a.identify(b"\0" * 32000, "auto", t)[:2] == ("en of en sr  and a few more words", "en")
    finally:
        a.stop()
    b = tiny(tmp_path, monkeypatch, {}, detect_among=["en", "sr"])
    try:
        assert b.identify(b"\0" * 32000, "auto", languages.Tracker()) == ("", None, False)  # nobody spoke
    finally:
        b.stop()


def test_tinyasr_languages(tmp_path, monkeypatch):
    assert set(engines.TINY_LANGUAGES) <= set(languages.LANGUAGES)
    assert len(engines.TINY_LANGUAGES) == sum(len(codes.split()) for codes, *_ in engines.TINY_MODELS.values())  # none twice
    monkeypatch.setattr(languages, "of_this_mac", lambda: ["cy", "sr"])
    assert tiny(tmp_path, monkeypatch, {}).spoken() == ["sr", "en"]  # Welsh is not one of them
    with pytest.raises(ValueError, match="Whisper"):
        engines.check(Config(engine="tinyasr"), "cy")
    engines.check(Config(engine="tinyasr"), "auto")


def test_tinyasr_downloads_only_what_a_language_needs(tmp_path, monkeypatch):
    def made(path, data):
        (tmp_path / "web" / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "web" / path).write_bytes(data)
        return path, len(data), hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    monkeypatch.setattr(engines, "TINY_SOURCE", (tmp_path / "web").as_uri() + "/")
    monkeypatch.setattr(engines, "TINY_FOLDER", tmp_path / "models")
    monkeypatch.setattr(engines, "TINY_PARTS", {"tinyasr.wasm": made("tinyasr.wasm", b"program")})
    _, size, digest = made("models/hu-fi-et.tzf.gz", gzip.compress(b"model"))
    monkeypatch.setitem(engines.TINY_MODELS, "hu-fi-et", ("hu fi et", size, digest))
    seen = []
    engines.tiny_fetch(["fi", "hu"], seen.append)  # one file for both
    assert {p.name: p.read_bytes() for p in (tmp_path / "models").iterdir()} == {"tinyasr.wasm": b"program", "hu-fi-et.tzf": b"model"}
    assert seen == sorted(seen) and seen[-1] == 99 and not engines.tiny_missing(["fi"])
    (tmp_path / "models/hu-fi-et.tzf").unlink()
    made("models/hu-fi-et.tzf.gz", gzip.compress(b"other"))  # changed at the source
    with pytest.raises(OSError):
        engines.tiny_fetch(["fi"])
    assert [p.name for p in (tmp_path / "models").iterdir()] == ["tinyasr.wasm"]


def test_choosing_tinyasr_downloads_first_and_keeps_only_languages_it_knows(tmp_path, monkeypatch):
    monkeypatch.setattr(Daemon, "_prepare", lambda self: None)
    helper = tmp_path / "tiny"
    d = Daemon(Config(engine="apple", meetings_dir=str(tmp_path / "m"), tiny_bin=str(helper), detect_among=["cy", "sr"], summary={"provider": "none"}))
    assert "newest version" in d.set_model("tinyasr")["error"]
    helper.write_text("")
    asked = []
    monkeypatch.setattr(engines, "tiny_missing", lambda codes: {"sr": 1})
    monkeypatch.setattr(engines, "tiny_fetch", lambda codes, progress: asked.append(codes))
    assert d.set_model("tinyasr")["downloading"]
    for _ in range(100):
        if d.cfg.engine == "tinyasr" and "Speech model" not in d.jobs:
            break
        time.sleep(0.02)
    assert asked == [["sr"]] and d.cfg.detect_among == ["sr"] and isinstance(d.whisper, engines.Tiny)
    assert engines.name(d.cfg) == "tinyasr"


@pytest.fixture
def apple_mac(tmp_path, monkeypatch):
    """A recorder on Apple's model, on a Mac set to English and Serbian. Downloads end at once."""
    helper = tmp_path / "tiny"
    helper.write_text("")
    monkeypatch.setattr(Daemon, "_prepare", lambda self: None)
    monkeypatch.setattr("keepalong.daemon.MAC_LANGUAGES", ["en", "sr"])
    monkeypatch.setattr(languages, "of_this_mac", lambda: ["en", "sr"])
    monkeypatch.setattr(engines, "TINY_FOLDER", tmp_path / "models")
    cfg = Config(engine="apple", meetings_dir=str(tmp_path / "m"), tiny_bin=str(helper), summary={"provider": "none"})
    cfg.save()
    return Daemon(cfg)


def downloaded(d, monkeypatch, fail=False):
    def fetch(codes, progress):
        d.asked = codes
        if fail:
            raise OSError("no network")
    monkeypatch.setattr(engines, "tiny_fetch", fetch)

    def wait():
        for _ in range(100):
            if not d.jobs.get("Speech model", "").startswith("downloading"):
                return
            time.sleep(0.02)
    return wait


def test_tinyasr_is_offered_for_a_language_of_this_mac(apple_mac, monkeypatch):
    d = apple_mac
    offer = d.status()["offer"]
    assert (offer["language"], offer["name"]) == ("sr", "Serbian") and 70 < offer["megabytes"] < 85  # with English
    wait = downloaded(d, monkeypatch)
    assert d.add_language("sr")["ok"]
    wait()
    assert set(d.asked) == {"sr", "en"} and load().engine == d.cfg.engine == "tinyasr" and load().usual_languages == ["sr"]
    assert d.status()["offer"] is None


def test_the_offer_says_which_whisper_models_are_here(apple_mac, monkeypatch, tmp_path):
    d = apple_mac
    monkeypatch.setattr(engines, "FOLDER", tmp_path)
    assert d.status()["offer"]["here"] == []
    (tmp_path / engines.WHISPER["large"][0]).write_text("")
    assert d.status()["offer"]["here"] == ["large"]
    monkeypatch.setattr("keepalong.daemon.MAC_LANGUAGES", ["en"])
    d.puzzled = True
    assert d.status()["offer"]["here"] == ["large"]


def test_a_refused_offer_does_not_come_back_and_a_failed_one_does(apple_mac, monkeypatch):
    d = apple_mac
    wait = downloaded(d, monkeypatch, fail=True)
    d.add_language("sr")
    wait()
    assert d.cfg.engine == "apple" and "failed" in d.jobs["Speech model"] and d.status()["offer"]["language"] == "sr"
    assert d.add_language(None)["ok"] and d.status()["offer"] is None and load().declined_languages == ["sr"]
    d.puzzled = True  # another matter
    assert d.status()["offer"]["language"] is None
    d.add_language(None)
    assert d.status()["offer"] is None and load().declined_languages == ["sr", "?"]


def test_whoever_chose_the_languages_is_not_asked(apple_mac):
    d = apple_mac
    d.cfg.language = "en"
    assert d.status()["offer"] is None
    d.cfg.language, d.cfg.detect_among = "auto", ["en", "fr"]
    assert d.status()["offer"] is None
    d.cfg.detect_among, d.cfg.engine = [], "whisper"
    assert d.status()["offer"] is None


def test_the_language_that_was_not_understood(apple_mac, monkeypatch):
    d = apple_mac
    d.cfg.language, d.puzzled = "en", True
    choices = d.status()["offer"]["choices"]
    assert {"fr", "is", "en"} <= set(choices) and "cy" not in choices  # Welsh needs Whisper
    assert "Whisper" in d.add_language("cy")["error"] and d.puzzled
    assert d.add_language("fr") == {"ok": True, "speech_model": "apple", "language": "fr"}  # Apple's model knows it
    assert (load().language, load().usual_languages) == ("auto", ["fr", "en"]) and d.status()["offer"]["language"] == "sr"
    d.jobs["Call"] = "transcribing"
    assert not d.add_language("is")["ok"] and d.cfg.usual_languages == ["fr", "en"]  # nothing half done
    d.jobs.clear()
    wait = downloaded(d, monkeypatch)
    d.add_language("is")
    wait()
    assert d.cfg.engine == "tinyasr" and "is" in d.asked


@pytest.mark.parametrize("sure, seconds, n, puzzled", [
    (0.15, 5, 4, True), (0.15, 5, 3, False), (0.15, 2, 6, False), (0.37, 5, 9, False), (0.9, 5, 9, False), (None, 5, 9, False)])
def test_speech_that_was_not_understood(tmp_path, sure, seconds, n, puzzled):
    class Model:
        certainty = sure

        def identify(self, pcm, language, tracker):
            return "a sentence of words that say nothing " * 2, "en", False
    folder = tmp_path / "Call"
    folder.mkdir()
    rec = Recording(Config(), Model(), MeetingRouter(folder), ["mic"], log=lambda m: None)
    for i in range(n):
        rec._write_down(datetime(2026, 1, 5, 10, 0, i), "Call", bytes(32000 * seconds))
    assert rec.puzzled is puzzled
