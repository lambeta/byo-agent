"""The parity seams, checked mechanically (SC-006)."""

from __future__ import annotations

from pathlib import Path

from scripted import script, text, tool_call

from byo import __version__
from byo.app import Agent
from byo.config import load_settings
from byo.ops import observability

ROOT = Path(__file__).resolve().parents[2]


def test_commands_keep_the_reference_shape(capsys):
    from byo.__main__ import USAGE

    for verb in ("dashboard", "trajectory"):
        assert verb in USAGE
    from byo.__main__ import main

    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


def test_default_address_matches(settings):
    assert settings.port == 7777
    assert load_settings(env={"BYO_MCP_SERVERS": "[]"}).home.name == ".byo"


def test_home_layout_matches(settings):
    from byo.db import connect

    settings.ensure_home()
    connect(settings.home).close()
    assert settings.trajectories_dir.is_dir()
    assert settings.outbox_dir.is_dir()
    assert settings.memory_dir.is_dir()
    assert settings.db_path.exists()


def test_trajectory_vocabulary(settings):
    agent = Agent(
        settings,
        adapter=script(tool_call("list_events", {"start": "2026-11-20"}), text("none")),
        memory=None,
    )
    agent.respond("what is on friday")
    kinds = [event["type"] for event in agent.trajectory.events]
    assert kinds[0] == "turn_start" and kinds[-1] == "turn_end"
    # 002 FR-025 is amended by 004: start markers are additive observations written
    # through the same sink. The eight original types remain the completion vocabulary.
    assert set(kinds) <= {
        "turn_start",
        "gate",
        "llm",
        "tool",
        "consolidation",
        "receipt",
        "error",
        "turn_end",
        "gate_start",
        "llm_start",
        "tool_start",
        "consolidation_start",
        "context",
        "retry",
    }
    assert {"llm_start", "tool_start"} <= set(kinds)
    agent.close()


def test_stream_whitelist_matches_the_observer_vocabulary():
    """Every whitelisted SSE kind must be one the observer can actually emit.

    The 'context' event is recorded to the trajectory (the map reads it from the
    file) but is never forwarded to the live observer, so it must not sit in the
    stream whitelist as a dead entry.
    """
    import re

    def emitted(source: str, method: str) -> set[str]:
        return set(re.findall(method + r'\("([a-z_]+)"', source))

    producers = emitted((ROOT / "byo" / "app.py").read_text(), "observer") | emitted(
        (ROOT / "byo" / "loop" / "agent.py").read_text(), "notify"
    )
    dashboard = (ROOT / "byo" / "ops" / "dashboard.py").read_text()
    block = dashboard.split('elif kind in (', 1)[1].split("):", 1)[0]
    whitelist = set(re.findall(r'"([a-z_]+)"', block))
    assert whitelist <= producers, f"dead stream whitelist entries: {whitelist - producers}"
    assert producers - {"text"} <= whitelist, (
        f"live events the stream would drop: {producers - {'text'} - whitelist}"
    )


def test_card_payload_keys(settings):
    agent = Agent(settings, adapter=script(text("hello")), memory=None)
    agent.respond("hi")
    events, _ = observability.read_events(settings.home)
    turn = observability.build_turn(observability.group_turns(events)[0])
    assert set(turn) >= {
        "turn_id",
        "source",
        "session_id",
        "user_message",
        "started_at",
        "state",
        "iterations",
        "reply",
        "gate",
        "steps",
        "receipt",
    }
    agent.close()


def test_fixtures_render_in_this_timeline():
    import io

    from rich.console import Console

    from byo.ops.show_trajectory import render

    fixtures = ROOT / "evals" / "fixtures" / "trajectories"
    assert (fixtures / "golden-cli.jsonl").is_file()
    buffer = io.StringIO()
    count = render(fixtures / "golden-cli.jsonl", Console(file=buffer, width=200))
    assert count == 7
    assert "turn start · book a catch-up" in buffer.getvalue()
