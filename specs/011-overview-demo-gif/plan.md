# Implementation Plan: Overview Demo GIF

**Branch**: `011-overview-demo-gif` (spec directory; no git branch was created) | **Date**: 2026-11-24 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/011-overview-demo-gif/spec.md`

## Summary

Deliver a committed GIF of the dashboard's **Overview** during one real turn, embedded in the
README and available to any static page as a plain `<img>`, plus the repeatable, offline procedure
that regenerates it. The demo turn is produced by a small development-only harness
(`make demo` → `evals/demo_dashboard.py`) that wires the existing `Agent`/`make_server` seams to
the existing scripted model adapter and a committed fixture — no model key, no network, no
production behavior change. One turn is scripted: the memory gate decides, the loop calls
`query_weather` for 成都 against a committed Open-Meteo snapshot, and a fixed Chinese reply
streams back; the Overview lights
gate → loop → tool → reply → timeline as it actually runs. Capture and encoding stay a documented
local step (OS screen recording + ffmpeg/gifski); the current asset was captured with headless
Chrome over CDP for convenience, but that script is not committed and the procedure stays free
of browser-automation dependencies. Offline checks keep the asset honest:
GIF format/dimensions/size/duration/fps parsed with the standard library, the README/embed
references resolved, and the demo turn's ordered stages pinned.

## Technical Context

**Language/Version**: Python 3.11+ (the repository's existing `requires-python`); no new language

**Primary Dependencies**: none added. The harness reuses the standard library, the existing
`ScriptedAdapter` (`evals/scripted.py`), `Agent` (`byo/app.py`) and `make_server`
(`byo/ops/dashboard.py`); the recording tools (ffmpeg or gifski, an OS screen recorder) are
documented prerequisites, not package dependencies. `pytest` and `ruff` remain the only dev
dependencies. Dependency budget: zero additions, so nothing to justify beyond that.

**Storage**: a throwaway SQLite home created under the system temp directory for the demo run
(`load_settings(home=tmp_path)`), never `~/.byo`; the delivered asset is one committed file at
`docs/media/overview.gif`. No new database tables or migrations.

**Testing**: `pytest` under `evals/deterministic` only, fully offline. New checks: GIF header,
dimensions, frame count/duration/fps and byte size via a small standard-library GIF parser; README
and docs embed references; demo-turn determinism and stage order. No browser, Node or network.

**Target Platform**: the maintainer's local machine (macOS or Linux) to run `make demo` and record;
GitHub's README renderer and any plain static HTML page to display the committed GIF.

**Project Type**: single Python project — a CLI with a stdlib local web dashboard; this feature
adds development tooling, documentation and one binary asset, not a new service.

**Performance Goals**: GIF 8–15 s, at least 12 fps, at most 5 MB, 960–1280 px wide; regeneration
from a fresh clone in 15 minutes or less; the embed adds no script, player or network fetch beyond
the image itself.

**Constraints**: no new runtime dependency, no production CLI flag or dashboard behavior change,
no browser automation or CI recording, deterministic and offline demo turn, synthetic data only,
temporary home and fixed timezone/locale, no absolute paths or personal data in frames, a regular
committed file (no Git LFS), light theme matches the dashboard.

**Scale/Scope**: one fixed demo, one GIF, one README embed and one copyable snippet; no
localization, no dark-theme variant, no other dashboard views.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. Build From Primitives** — PASS. No agent framework or orchestration library is added. The
  demo reuses the in-repo control loop, tool registry and memory gate; the scripted adapter is the
  project's own test double, and the turn remains traceable in source end to end.
- **II. Provider-Agnostic Model Boundary** — PASS. The demo goes through the same adapter interface
  with a fake implementation; no provider SDK is touched, no credential is read, and the core keeps
  running offline.
- **III. Small Modules With Narrow Contracts** — PASS. The new surface is one dev-only runner, one
  committed fixture, one test module, one documentation page and one asset. It imports existing
  seams (`Agent(adapter=...)`, `make_server(settings, agent=...)`) without changing them; no
  production module gains a responsibility.
- **IV. Observable by Default** — PASS. The demo produces the same structured trajectory a normal
  turn does, and the GIF is a recording of that observability surface. The harness does not bypass
  the trace sink; recording the demo is itself an observability check.
- **V. Eval-Driven Behavior Change (NON-NEGOTIABLE)** — PASS. This feature changes no prompt, tool
  description, loop logic, context strategy or memory policy, so no behavior eval delta applies.
  The new automated checks are additive evaluations of the demo (determinism, stage order, asset
  metadata), the golden set is untouched, and the default suite stays offline.

**Additional constraints**

- **Dependency budget** — PASS: zero new runtime dependencies; external recording tools are not
  imported by the project.
- **Offline-first testing** — PASS: all new checks and the demo run work with no network and no
  credentials.
- **Configuration over hardcoding** — PASS: port, temp home and capture viewport are command
  arguments/environment for the dev harness, not production literals; the pinned demo dates and
  prompt are deliberately fixed fixture data (they must be stable to be reproducible), documented
  as such.
- **Secrets** — PASS: the demo reads no `.env` from the real home, requires no key, and uses
  synthetic content; the asset review checks for credentials.
- **Documentation duty** — PASS: `docs/overview-demo.md` records the mechanism, the seam contract,
  the rejected alternative (Playwright/CI recording) and the update rule, keeping the "why" next
  to the "how".

No violations, so the Complexity Tracking table stays empty.

**Post-Phase 1 re-check**: PASS. The design adds one dev-only runner, one fixture, one test module,
one docs page and one binary asset; it still touches no production module, adds no dependency and
keeps every check offline, so the pre-research verdict stands unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/011-overview-demo-gif/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/           # Phase 1 output
│   ├── demo-harness.md  # dev command + fixture contract
│   └── embed.md         # asset path, README/HTML embed contract
└── tasks.md             # Phase 2 output (/speckit-tasks — not created here)
```

### Source Code (repository root)

```text
evals/
├── demo_dashboard.py            # NEW dev-only runner: temp home + scripted agent + server
├── fixtures/models/
│   └── overview-demo.json       # NEW committed scripted turn (gate, tool call, reply)
├── deterministic/
│   └── test_demo_asset.py       # NEW offline checks: asset metadata, embed links, determinism
└── scripted.py                  # reused, unchanged

docs/
├── media/overview.gif           # NEW recorded asset (committed binary, manual capture)
└── overview-demo.md             # NEW procedure, embed snippet, update policy, rejected alternative

README.md                        # EDIT: demo near the Overview section (image + caption)
Makefile                         # EDIT: `demo` target invoking the harness
```

No changes under `byo/`: the CLI, dashboard server and static UI are recorded, not modified.

**Structure Decision**: single project. The demo harness lives beside the existing offline test
double under `evals/` because that is where scripted turns and fixtures already live, and it is
development-only (not part of the `byo` wheel). The recorded asset and its procedure go in a new
`docs/` directory, the only new top-level surface; the README gets a short embed. `make demo` is
the discoverable entry point.

## Complexity Tracking

No constitutional violations; no entries.
