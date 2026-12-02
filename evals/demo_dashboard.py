"""Run the real dashboard against one scripted, offline demo turn.

Mechanism: the existing ScriptedAdapter replays a fixed three-response script (gate,
query_weather, reply) through the real Agent, tools and dashboard server, against a
throwaway BYO_HOME. The weather tool reads a committed Open-Meteo snapshot through a
local client, so no model key and no network are involved: the UI shows the same turn
every time and the recording can be reproduced.

Rejected alternatives: a production `byo demo` subcommand or a `--demo` flag (the demo
is a documentation tool, not a product surface), and a mocked page (the demo must show
the real Overview with real step timing).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from scripted import ScriptedAdapter, load_script

from byo.app import Agent
from byo.config import Settings, load_settings
from byo.ops.dashboard import make_server

DEMO_PROMPT = "成都今天适合穿什么衣服？"
DEFAULT_PORT = 7788
DEMO_TZ = "UTC"
DEMO_WEATHER_AT = datetime(2026, 11, 24, 7, 15, tzinfo=UTC)
WEATHER_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "models" / "overview-weather.json"


def _pin_timezone() -> None:
    """A fixed clock keeps the recorded frames stable and machine-neutral."""
    os.environ["TZ"] = DEMO_TZ
    if hasattr(time, "tzset"):
        time.tzset()


def _real_home() -> Path:
    return (Path.home() / ".byo").resolve()


def _inside_real_home(path: Path) -> bool:
    real = _real_home()
    resolved = path.resolve()
    return resolved == real or real in resolved.parents


def prepare_home(base: Path | str | None = None) -> Path:
    """A fresh throwaway BYO_HOME; never the real one."""
    parent = Path(base) if base is not None else None
    if parent is not None:
        parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="byo-demo-", dir=parent))


class DemoWeatherClient:
    """The weather client the tool sees: a committed snapshot, never a socket."""

    def __init__(self) -> None:
        self._payloads = json.loads(WEATHER_FIXTURE.read_text(encoding="utf-8"))

    def get_json(self, url: str) -> dict:
        if "geocoding-api" in url:
            return self._payloads["geocode"]
        return self._payloads["forecast"]


def _demo_weather_clock() -> datetime:
    return DEMO_WEATHER_AT


def build_settings(home: Path | str) -> Settings:
    """Settings for the demo: isolated home, no key, no network."""
    _pin_timezone()
    settings = load_settings(env={"BYO_MCP_SERVERS": "[]"}, home=Path(home))
    settings.api_key = ""
    settings.weather_enabled = True
    settings.web_search_enabled = False
    settings.ensure_home()
    return settings


def build_agent(settings: Settings) -> Agent:
    """The real Agent with the committed scripted turn, so the turn is deterministic."""
    adapter = ScriptedAdapter(load_script("overview-demo"))
    return Agent(
        settings,
        adapter=adapter,
        weather_client=DemoWeatherClient(),
        weather_clock=_demo_weather_clock,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Serve the dashboard with one scripted, offline demo turn."
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="port to serve on")
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="reuse this directory instead of a temp home",
    )
    args = parser.parse_args(argv)

    if args.home is not None:
        home = Path(args.home).expanduser()
        if _inside_real_home(home):
            print(
                "Refusing --home inside the real BYO_HOME; pick another directory.",
                file=sys.stderr,
            )
            return 2
        home.mkdir(parents=True, exist_ok=True)
    else:
        home = prepare_home()

    settings = build_settings(home)
    settings.port = args.port
    agent = build_agent(settings)
    try:
        server = make_server(settings, agent, port=args.port)
    except OSError as exc:
        print(f"Cannot listen on 127.0.0.1:{args.port} ({exc}).", file=sys.stderr)
        return 3

    host, port = server.server_address
    print(f"byo demo -> http://{host}:{port}   (home: {settings.home})")
    print(f'Scripted turn: type "{DEMO_PROMPT}". No API key, no network. Ctrl-C to stop.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
