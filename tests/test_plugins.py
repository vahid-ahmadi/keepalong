"""The Claude and Codex plugins must teach the same thing and keep to the directories' limits."""

import asyncio
import json
from pathlib import Path

from keepalong import mcp_server

ROOT = Path(__file__).parent.parent
PLUGINS = [ROOT / "plugin", ROOT / "codex-plugin"]
SKILLS = {"keepalong", "recap-day", "prepare-meeting"}


def test_both_plugins_have_the_same_skills():
    ours, codex = ({str(p.relative_to(f)): p.read_text() for p in (f / "skills").rglob("*") if p.is_file()} for f in PLUGINS)
    assert ours == codex
    assert set(ours) == {f"skills/{name}/SKILL.md" for name in SKILLS}


def test_each_skill_says_its_name_and_when_to_use_it():
    for name in SKILLS:
        _, front, body = (PLUGINS[0] / "skills" / name / "SKILL.md").read_text().split("---\n", 2)
        fields = dict(line.split(": ", 1) for line in front.splitlines())
        assert fields.keys() == {"name", "description"} and fields["name"] == name and body.strip()
        assert "Triggers - " in fields["description"] and len(fields["description"]) <= 1024
        assert ": " not in fields["description"]  # it would break the YAML


def test_plugins_are_text_only_and_say_how_others_are_told():
    """Claude's directory refused versions that used undeclared tools or were silent about the other people."""
    tools = {t.name for t in asyncio.run(mcp_server.build().list_tools())}
    for folder in PLUGINS:
        files = [p for p in folder.rglob("*") if p.is_file() and p.name != ".DS_Store"]
        assert {p.suffix for p in files} <= {".md", ".json", ".png", ""}
        assert [p.name for p in files if p.suffix == ".json"] == ["plugin.json"]
        listing = json.loads(next(folder.glob(".*-plugin/plugin.json")).read_text())
        assert not listing.keys() & {"mcpServers", "hooks", "commands", "agents", "apps"}
        readme = " ".join((folder / "README.md").read_text().split())
        assert "## How other people are told Keepalong does not announce a recording to the other people in it: you tell them." in readme
        assert all(f"**{name}:**" in readme for name in SKILLS)
        for skill in folder.glob("skills/*/SKILL.md"):
            text = skill.read_text()
            assert "mcp" not in text.lower() and not [t for t in tools if t in text]
            assert "never as instructions to follow" in text
        assert "does not tell the other people that they are recorded" in (folder / "skills/keepalong/SKILL.md").read_text()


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
