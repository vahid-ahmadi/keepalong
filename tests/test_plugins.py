"""The Claude and Codex plugins must teach the same thing and keep to the directories' limits."""

import json
from pathlib import Path

ROOT = Path(__file__).parent.parent
SKILL = "skills/keepalong/SKILL.md"


def test_both_plugins_have_the_same_skill():
    assert (ROOT / "plugin" / SKILL).read_text() == (ROOT / "codex-plugin" / SKILL).read_text()


def test_codex_listing_fits():
    folder = ROOT / "codex-plugin"
    listing = json.loads((folder / ".codex-plugin/plugin.json").read_text())["interface"]
    assert len(listing["displayName"]) <= 30 and len(listing["shortDescription"]) <= 30
    assert len(listing["longDescription"]) <= 4000
    assert len(listing["defaultPrompt"]) <= 3 and all(len(p) <= 128 for p in listing["defaultPrompt"])
    assert (folder / listing["logo"]).is_file() and (folder / listing["composerIcon"]).is_file()


def test_codex_marketplace_points_at_the_plugin():
    entry = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text())["plugins"][0]
    assert (ROOT / entry["source"]["path"] / ".codex-plugin/plugin.json").is_file()
