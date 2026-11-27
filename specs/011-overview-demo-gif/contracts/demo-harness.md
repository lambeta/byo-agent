# Contract: Demo Harness and Fixture

**Feature**: `specs/011-overview-demo-gif` | **Date**: 2026-11-24

This is a development-only contract. It adds no production CLI command, no HTTP endpoint and no
configuration knob.

## Command

```bash
make demo                                  # same as the uv form below, default port 7788
uv run python evals/demo_dashboard.py [--port 7788] [--home /tmp/byo-demo]
```

- Default port: **7788** (deliberately not 7777, so the demo cannot be confused with, or collide
  with, a real `byo dashboard`).
- Default home: a fresh `tempfile.mkdtemp(prefix="byo-demo-")` directory under the OS temp area.
  `--home DIR` uses a caller-chosen directory instead (created if absent), and is refused if it
  resolves inside the real `~/.byo`.
- The runner prints exactly two lines before serving:

  ```text
  byo demo → http://127.0.0.1:7788   (home: /tmp/byo-demo-xxxx)
  demo turn: "成都今天适合穿什么衣服？"
  ```

  then serves until `Ctrl-C` (exit 0). A port already in use prints one line naming the port and
  returns 3 (mirrors the real dashboard's behavior).

## Behavior guarantees

1. **No credential**: never reads `BYO_API_KEY`, `BYO_*_KEY`, `.env` from the real home, or any
   environment secret. The adapter is injected, so the dashboard's key check is not on this path.
2. **No network**: the only tool call is `query_weather`, and it is served by a local client over
   the committed Open-Meteo snapshot (`evals/fixtures/models/overview-weather.json`), with the
   weather clock pinned to `2026-11-24T07:15Z`. The live weather and web-search integrations are
   never constructed for the demo agent.
3. **Temp home only**: settings are loaded with `load_settings(home=<demo home>)`, so
   `~/.byo` is neither read nor written. `TZ=UTC` is set for the process (and restored on exit)
   before the server starts, so clocks in frames are stable.
4. **Real loop, real dashboard**: the agent is `Agent(settings, adapter=ScriptedAdapter(script))`;
   the server is `make_server(settings, agent=agent, port=port)`. No UI mock-up, no alternate
   renderer, no turn replay.
5. **Loopback only**: the server binds `127.0.0.1`; no external access, no LAN.

## Module interface (used by the determinism test)

`evals/demo_dashboard.py` exposes:

```python
DEMO_PROMPT = "成都今天适合穿什么衣服？"

def prepare_home(base: pathlib.Path | None = None) -> pathlib.Path
    # creates (or reuses) a demo home, ensures the layout, returns the resolved path

def build_settings(home: pathlib.Path) -> byo.config.Settings
    # load_settings(home=home) with weather_enabled = True, web_search_enabled = False; no key

def build_agent(settings: byo.config.Settings) -> byo.app.Agent
    # Agent(settings, adapter=ScriptedAdapter(load_script("overview-demo")),
    #       weather_client=DemoWeatherClient(), weather_clock=_demo_weather_clock)

def main(argv: list[str] | None = None) -> int
    # arg parsing + serve; the CLI entry point
```

The test imports this module (the repository already puts `evals/` on `sys.path`) and uses
`prepare_home`, `build_settings`, `build_agent` directly.

## Fixture

`evals/fixtures/models/overview-demo.json` is a normal `ScriptedAdapter` script:

- exactly **three** responses, in order:
  1. gate JSON text: `{"needs_memory": false, "reason": "weather question; no long-term memory needed"}`,
     usage `in: 12, out: 8`, `delay_ms: 500`;
  2. one tool call: `query_weather`, args `{"place": "成都"}`, id `call_demo_1`,
     `stop_reason: "tool_use"`, `usage {in: 20, out: 8}`, `delay_ms: 900`;
  3. final text: `成都今天 9.9–13.8°C，阴有小雨，建议穿薄羽绒或风衣加毛衣，出门带伞。`,
     `stop_reason: "end_turn"`, `usage {in: 30, out: 12}`, `delay_ms: 700`.
- no `error` entries, no weather/web-search tool names, no "today" dates.
- `delay_ms` is pacing only: it may be tuned while recording, but the response order, tool name,
  args and reply are frozen. Changing them is a deliberate fixture change, not a capture tweak.

## Failure modes the harness must report, not absorb

| Condition | Expected behavior |
|-----------|-------------------|
| Port busy | one-line message with the port; exit 3 |
| Fixture missing/invalid JSON | traceback naming the fixture path and exit 1 |
| Script exhausted mid-turn (extra model call) | the adapter's `BadResponse` surfaces in the dashboard error lane; not silently swallowed |
| `--home` points inside the real `~/.byo` | refuse with a message; the demo must not write to the user's real home |
