# Tasks: Overview Demo GIF

**Input**: Design documents from `specs/011-overview-demo-gif/`

**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/demo-harness.md`, `contracts/embed.md`, `quickstart.md`

**Tests**: The automated checks under `evals/deterministic/` are a required deliverable of this
feature (FR-010, SC-005), not an optional TDD request. They stay offline and use the standard
library only.

**Organization**: Tasks are grouped by user story. US1 and US2 are both P1; the shared recording
machinery (fixture, harness, Makefile target, capture procedure) is placed in the Foundational
phase because both stories need it, and because the asset cannot be recorded without it.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependency on an incomplete task)
- **[Story]**: Which user story this task belongs to (US1–US4)
- Every task names an exact repository path

## Path Conventions

Single project at the repository root: `evals/`, `docs/`, `Makefile`, `README.md`.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Create the media location this feature introduces.

- [X] T001 Create the media directory at `docs/media/` (`mkdir -p docs/media`) and confirm
      `evals/fixtures/models/` and `evals/deterministic/` already exist. Path: `docs/media/`.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The deterministic demo turn, its runner and the capture procedure — shared by US1 and
US2. **No demo asset or check can be produced until this phase is complete.**

- [X] T002 [P] Write the scripted turn fixture `evals/fixtures/models/overview-demo.json`, mirroring
      the schema of `evals/fixtures/models/two-step.json`: exactly three assistant responses —
      (1) gate JSON `{"needs_memory": false, "reason": "weather question; no long-term memory
      needed"}` with `"delay_ms": 500`; (2) tool call `query_weather` with args `{"place": "成都"}`
      and `"delay_ms": 900`; (3) text reply
      `"成都今天 9.9–13.8°C，阴有小雨，建议穿薄羽绒或风衣加毛衣，出门带伞。"` with `"delay_ms": 700`. Path:
      `evals/fixtures/models/overview-demo.json`.
- [X] T003 Write the dev-only demo harness `evals/demo_dashboard.py` with: `prepare_home(base=None)`
      returning a `tempfile.mkdtemp(prefix="byo-demo-")` directory; `build_settings(home)` loading
      settings with that home, no API key, `web_search_enabled=False`, and `TZ=UTC` (set before any
      turn runs); `build_agent(settings)` wiring `ScriptedAdapter(load_script("overview-demo"))`
      into `Agent(settings, adapter=...)`; and `main(argv)` with argparse `--port` (default 7788)
      and `--home`, refusing a `--home` that resolves inside the real `~/.byo` (exit 2), starting
      `make_server(settings, agent, port=port).serve_forever()`, printing the home directory,
      `http://127.0.0.1:<port>` and a Ctrl-C hint, and exiting 3 when the port is busy. Path:
      `evals/demo_dashboard.py`.
- [X] T004 Add a `demo` target to `Makefile` (`demo: uv run python evals/demo_dashboard.py
      $(ARGS)`) and add `demo` to the `.PHONY` list, keeping the existing targets
      (`run/dashboard/trajectory/eval/gate/lint`) unchanged. Path: `Makefile`.
- [X] T005 [P] Write the capture procedure `docs/overview-demo.md`: prerequisites (a local browser,
      macOS QuickTime or `screencapture -v`, and `ffmpeg` with `gifski` as the alternative), the
      `make demo` command, the 1200×750 / 100% / light-theme viewport with browser chrome cropped
      and the cursor off-screen, trimming to 8–15 s, the ffmpeg palettegen/paletteuse command at
      `fps=15`, `scale=1200` and 192 colors, the alternative gifski command, and the verification
      checklist (≤5 MB, 960–1280 px wide, ≥12 fps, gate/query_weather/reply/timeline all visible).
      Path: `docs/overview-demo.md`.

**Checkpoint**: `make demo` serves a deterministic turn, and the procedure needed to record it is
written.

---

## Phase 3: User Story 1 - See the Overview run without installing (Priority: P1) 🎯 MVP

**Goal**: A README visitor sees a compliant GIF of one real demo turn without installing anything.

**Independent Test**: Open `README.md` on GitHub and in a local Markdown preview; the image loads
from `docs/media/overview.gif`, loops, and shows the gate, the `query_weather` tool call, the
streamed reply and the timeline within the size/length/legibility budget.

- [X] T006 [US1] Record the demo turn into `docs/media/overview.gif` following T005 (**manual step:
      requires a person at the machine; do not fabricate or substitute the asset**): run
      `make demo`, capture one complete turn, encode at `fps=15` / `scale=1200` / 192 colors, trim
      to 8–15 s, and verify width 960–1280 px, duration 8–15 s, ≥12 fps and ≤5 MB. Path:
      `docs/media/overview.gif`.
- [X] T007 [US1] Add a `See a turn` subsection to `README.md` after the Overview prose, embedding
      the asset with an explicit width and descriptive alt text: `<img
      src="docs/media/overview.gif" alt="Dashboard Overview during one agent turn: the gate
      decision, a query_weather tool call, a streamed reply, and the timeline" width="1200">`, plus
      one sentence naming those stages. Do not otherwise restructure the README. Path: `README.md`.

**Checkpoint**: The demo renders from the README; this is the shippable MVP.

---

## Phase 4: User Story 2 - Regenerate the demo when the dashboard changes (Priority: P1)

**Goal**: The demo turn and the recording procedure are reproducible offline, and the offline
checks prove it.

**Independent Test**: From a fresh clone, `make demo` runs with no API key and no network, and the
recorded turn's stages are identical across runs; following the documented procedure produces a
compliant GIF in 15 minutes or less, 3 out of 3 attempts.

- [X] T008 [P] [US2] Write `evals/deterministic/test_demo_asset.py` with: (a) a standard-library GIF
      parser asserting the `GIF87a`/`GIF89a` magic, width 960–1280 px, file size ≤5 MB, summed
      frame delays giving 8–15 s, and at least 12 fps; (b) a README assertion that
      `docs/media/overview.gif` is referenced with non-empty alt text; (c) demo determinism tests
      using `demo_dashboard.prepare_home`/`build_agent` — run the turn twice, assert the ordered
      stages (gate, `query_weather`, reply) and transcripts match, assert the home is a temporary
      directory and the real `~/.byo` is untouched, and fail if any socket is created. Depends on
      T002, T003 and T006. Path: `evals/deterministic/test_demo_asset.py`.
- [X] T009 [US2] Extend `docs/overview-demo.md` with the regeneration section: the exact command
      sequence, the 3/3 ≤15-minute acceptance criterion, the `make eval` checks, and the
      same-change rule (a change that visibly alters the Overview updates the GIF in the same
      commit, or states why the demo is unaffected). Path: `docs/overview-demo.md`.

**Checkpoint**: The demo can be re-recorded from the documented steps, and `make eval` proves the
turn is deterministic and offline.

---

## Phase 5: User Story 3 - Put the demo on the project's page (Priority: P2)

**Goal**: The same asset is embeddable in a plain web page with a copyable snippet.

**Independent Test**: Put the documented snippet in a minimal static HTML page, serve it locally
with JavaScript disabled, and confirm the image renders with alt text and no player, script, audio
or autoplay video.

- [X] T010 [US3] Add an `Embed it on a page` section to `docs/overview-demo.md` with the copyable
      snippet `<img src="docs/media/overview.gif" alt="Dashboard Overview during one agent turn:
      the gate decision, a query_weather tool call, a streamed reply, and the timeline"
      width="1200">`, a one-sentence caption, and notes that the asset is self-contained (its own
      light frame with its own background), needs no JavaScript/player/audio, works with JavaScript off, and
      that the same relative path works in GitHub Markdown. Path: `docs/overview-demo.md`.

**Checkpoint**: A maintainer can embed the demo on another page by copying one block.

---

## Phase 6: User Story 4 - The demo stays clean, small and honest (Priority: P2)

**Goal**: Automated checks and a written review checklist catch a missing, malformed, oversized or
leaky asset before it ships.

**Independent Test**: Corrupt, truncate and oversize copies of the asset each make `make eval`
fail with a message naming the path; the scan finds no secret/path patterns; the review checklist
is filled in and the frames match the current Overview.

- [X] T011 [US4] Extend `evals/deterministic/test_demo_asset.py` with negative and hygiene cases:
      a missing, truncated or non-GIF asset fails; a copy larger than 5 MB fails; the fixture,
      `docs/overview-demo.md` and `README.md` contain no API-key patterns (`sk-`, `AIza`, `tvly-`),
      email addresses or absolute paths (`/Users/`, `/home/`, `C:\`); and the asset is a regular
      file, not a Git LFS pointer. Depends on T008. Path: `evals/deterministic/test_demo_asset.py`.
- [X] T012 [US4] Add a `Review checklist` section to `docs/overview-demo.md` covering: frames match
      the current Overview; gate, `query_weather`, reply and timeline are visible; no secrets,
      personal data or absolute paths in any frame; alt text and caption name the stages actually
      shown; asset ≤5 MB. Depends on T010 (same file). Path: `docs/overview-demo.md`.
- [X] T013 [US4] Manually review the recorded `docs/media/overview.gif` at full size against the
      T012 checklist (**manual step**), tick the checklist boxes in `docs/overview-demo.md`, and
      re-record if any frame leaks data or a stage is missing. Depends on T006 and T012. Path:
      `docs/media/overview.gif`, `docs/overview-demo.md`.

**Checkpoint**: Missing, corrupt, oversized or leaky assets are caught before the README ships.

---

## Phase 7: Polish & Cross-Cutting Concerns

**Purpose**: Verify the whole feature end to end without touching production behavior.

- [X] T014 Run `make lint` and `make eval` offline and fix any failures in
      `evals/demo_dashboard.py`, `evals/deterministic/test_demo_asset.py` or `Makefile`.
- [ ] T015 Run the six scenarios in `specs/011-overview-demo-gif/quickstart.md` and fix any
      failure; record the outcome in the pull request description.
- [X] T016 Confirm the scope held: `git diff --stat` shows no changes under `byo/` and no
      dependency changes in `pyproject.toml`, and `make demo` still starts without an API key or
      network access.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: no dependencies
- **Foundational (Phase 2)**: depends on Setup; blocks every story
- **US1 (Phase 3)**: depends on T002–T005
- **US2 (Phase 4)**: depends on T002, T003, T006, T005 (T008 after the asset exists; the
  determinism cases may be written before it)
- **US3 (Phase 5)**: depends on T009 (same documentation file)
- **US4 (Phase 6)**: T011 after T008; T012 after T010; T013 after T006 and T012
- **Polish (Phase 7)**: depends on all desired stories

### User Story Dependencies

- **US1** is the MVP and needs only the Foundational phase.
- **US2** shares the Foundational harness; it adds the checks and the update rule and never blocks
  US1's recording.
- **US3** is documentation-only and builds on US2's document.
- **US4** extends US2's test module and document, then adds the manual review.

### Within Each Story

- Fixture before harness; harness before recording; recording before asset checks.
- Tests are extended after the asset exists (T008/T011), then run in Polish.
- `docs/overview-demo.md` is a single shared file: T005 → T009 → T010 → T012 run sequentially.

### Parallel Opportunities

- T002 (fixture) and T005 (capture doc) touch different files and can run together after T001.
- T003 (harness) and T005 (doc) are independent.
- US2's T008 can be drafted alongside US1's manual T006; only its asset assertions need the GIF.
- T011 and T012 touch different files and can run together after their dependencies.

---

## Parallel Example: Foundational Phase

```bash
# Fixture and capture procedure can be written at the same time
Task: "Write evals/fixtures/models/overview-demo.json"
Task: "Write docs/overview-demo.md capture procedure"
```

## Parallel Example: US1 Recording + US2 Tests

```bash
# After the harness exists, the human recording and the test draft do not share files
Task: "Record docs/media/overview.gif"
Task: "Write evals/deterministic/test_demo_asset.py determinism and parser checks"
```

---

## Implementation Strategy

### MVP First (US1)

1. Complete T001–T005 (setup, fixture, harness, Makefile target, capture procedure).
2. Record the asset (T006, manual) and embed it in the README (T007).
3. **STOP and validate**: the README shows a compliant demo on GitHub and in Markdown preview.

### Incremental Delivery

1. MVP: US1 — the demo is visible to every README visitor.
2. US2 — the demo can be regenerated offline, with determinism checks.
3. US3 — the snippet lets other pages embed it.
4. US4 — negative checks and the review checklist keep it clean and current.
5. Polish — lint, eval, quickstart and scope verification.

### Manual Steps

- **T006** (recording) and **T013** (frame review) need a person with screen-recording tools; the
  implementation agent must not fabricate the GIF. Everything else is executable in the repository.

---

## Notes

- [P] means different files and no unfinished dependency; the shared `docs/overview-demo.md` is
  always sequential.
- `docs/media/overview.gif` is a binary asset committed directly, not through Git LFS.
- No task changes `byo/`, `pyproject.toml` dependencies, or the CLI/dashboard behavior.
- Commit after each task or logical group, and keep the GIF and its fixture in the same commit as
  any Overview change they reflect.
