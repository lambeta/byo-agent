# Research: Overview Demo GIF

**Feature**: `specs/011-overview-demo-gif/spec.md` | **Plan**: [plan.md](./plan.md) | **Date**: 2026-11-24

All unknowns are resolved below. No `NEEDS CLARIFICATION` remains.

## R1 — Where the demo harness lives and how it runs

**Decision**: a development-only runner at `evals/demo_dashboard.py`, exposed as `make demo` and
also runnable directly as `uv run python evals/demo_dashboard.py [--port N] [--home DIR]`. It
builds a `Settings` with a throwaway home, builds `Agent(settings, adapter=ScriptedAdapter(...))`
from a committed fixture, wraps it with `make_server(settings, agent=agent, port=port)`, prints the
URL and the temp home, and serves until `Ctrl-C`.

**Rationale**: the repository already keeps its offline test double and model fixtures under
`evals/` (`evals/scripted.py`, `evals/fixtures/models/`), and `evals/` is not part of the `byo`
wheel (`pyproject.toml` packages only `byo`). The runner therefore adds no production surface and
imports the same seams the tests already use (`Agent(adapter=...)`,
`make_server(settings, agent=...)`), which keeps the demo a real turn through the real loop and
dashboard.

**Alternatives considered**:
- A `byo demo` subcommand — rejected: it becomes a shipped CLI command and a permanent support
  surface for a documentation asset.
- A `byo dashboard --demo` flag — rejected: a production flag whose only purpose is recording, and
  one more branch in the dashboard entry point.
- A pytest fixture that starts the server — rejected: it is not discoverable or runnable by a
  maintainer for capture, and it entangles recording with the test suite.
- Recording from a mocked HTML page — rejected: the spec requires pixels from the real dashboard.

## R2 — What the demo turn does (tool choice and content)

**Decision**: one short, neutral turn in Chinese: prompt `成都今天适合穿什么衣服？`; the scripted
gate answers `{"needs_memory": false, "reason": "weather question; no long-term memory needed"}`;
the loop calls `query_weather` with `{"place": "成都"}`; the tool answers from the committed
Open-Meteo snapshot `evals/fixtures/models/overview-weather.json`; the model replies
`成都今天 9.9–13.8°C，阴有小雨，建议穿薄羽绒或风衣加毛衣，出门带伞。`

**Rationale**: the user asked for this exact question, and it exercises a real tool end to end.
The weather tool normally reaches Open-Meteo, so the harness injects a local client that serves a
committed snapshot (`geocode` + `forecast`) and pins the weather clock to `2026-11-24T07:15Z`;
the turn therefore makes no network call and its "today" never moves. The rendered result contains
no filesystem path (unlike `save_note`, `create_event`, `send_message` or a non-empty
`list_events`), so it is safe to publish, and the reply is grounded in the snapshot's values
(9.9–13.8 °C, light drizzle, 75 % rain chance).

**Alternatives considered**:
- Live `query_weather` — rejected: needs the network and changes with the real weather, breaking
  reproducibility and the offline rule.
- `list_events` (the original calendar demo) — rejected after the user changed the prompt: it no
  longer matches the requested question, and the demo must show the weather path.
- `save_note` / `create_event` / `send_message` — rejected: their rendered output embeds absolute
  database or outbox paths.
- A gate "retrieve" path with seeded facts — rejected: more fixture surface without serving the
  weather question.

## R3 — Determinism, pacing and the temp home

**Decision**: commit the whole turn as `evals/fixtures/models/overview-demo.json`, with one
response per step and small `delay_ms` values (gate 500 ms, tool-call decision 900 ms, final reply
700 ms) so each stage is on screen long enough to see. The runner calls
`load_settings(home=Path(tempfile.mkdtemp(prefix="byo-demo-")))`, so it reads no real `.env` and
writes nothing under `~/.byo`; it also pins `TZ=UTC` for a stable clock. No seeding: the temp home
starts empty, so nothing depends on the maintainer's data; the weather answer comes from the
committed snapshot, not the home.

**Rationale**: the scripted adapter replays in order and the gate consumes the first response;
pinning all three responses makes the same stages appear in the same order every run. A temp home
makes the demo safe to publish and keeps the recording independent of the maintainer's data.

**Alternatives considered**:
- Reusing the real `~/.byo` — rejected: leaks personal data and makes the tool output depend on
  the maintainer's calendar.
- Seeding synthetic events — rejected: `list_events` with rows still appends the database path, and
  seeding adds state the demo does not need. The weather demo needs no seeded home at all.
- Live model — rejected: non-deterministic, needs a key, costs money, and can change copy over time.

## R4 — Capture and encode procedure

**Decision**: capture on the maintainer's machine with the OS screen recorder — QuickTime Player's
"New Screen Recording" on macOS (or `screencapture -v`) and an equivalent tool on Linux — showing
only the browser window at a fixed 1200×750 viewport, 100 % zoom, light theme, browser chrome
cropped out, cursor parked outside the frame. Encode with ffmpeg:
`ffmpeg -i capture.mov -ss <trim> -t 12 -vf "fps=15,scale=1200:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=192[p];[b][p]paletteuse=dither=bayer" -loop 0 docs/media/overview.gif`.
gifski is documented as the alternative. The procedure lives in `docs/overview-demo.md`; it is a
human step, not a CI or repository-automation step.

**Rationale**: the repository explicitly rejects Playwright/Puppeteer/Node tooling (specs 003, 004,
007, 009; the `test_chat_lifecycle` docstring), and spec 003 recorded that headless screenshots were
blocked by the sandbox. ffmpeg's palette pipeline is the standard way to keep a screen recording
small without visible banding; 15 fps and 192 colors fit a mostly static dashboard. Trimming by
hand keeps only the informative seconds, and `-loop 0` makes the README loop.

**Alternatives considered**:
- Playwright/Puppeteer capture — rejected by repository precedent and would add a second toolchain.
- CI recording — rejected: needs a browser, a display and a screen-recording permission; flaky and
  outside the offline suite.
- Video/MP4 — rejected: does not loop in a README and needs a player.
- gifski as the only encoder — rejected: less universally installed; kept as a documented option.
- `screencapture -V` scripting — possible but still a local human step; documented as an option, not
  required.

## R5 — How the asset is checked offline

**Decision**: one test module, `evals/deterministic/test_demo_asset.py`, with a ~40-line
standard-library GIF reader (header magic at bytes 0–5, logical-screen width/height at 6–9, walk
extension/image blocks for frame count and graphic-control delays) plus assertions:
`docs/media/overview.gif` exists, is `GIF87a`/`GIF89a`, width in 960–1280, byte size ≤ 5 MB, frame
count ≥ 12 fps over its duration, duration 8–15 s; `README.md` contains the image reference and a
non-empty alt text; `docs/overview-demo.md` contains the embed snippet. A second group drives the
demo turn twice and asserts the same ordered stages (gate, `query_weather`, fixed reply), a
`query_weather`-only tool call, and a temp-home path outside the real home.

**Rationale**: parsing GIF metadata with the standard library avoids adding Pillow and keeps the
default suite dependency-free and offline. Determinism is checked by replaying the committed
fixture through the real `Agent`, which is the same path the recording uses. README and docs checks
catch the two failure modes that matter: a broken embed and a missing procedure.

**Alternatives considered**:
- Pillow — rejected: a new dependency for 15 lines of metadata.
- `ffprobe` in tests — rejected: an external binary in the default test path.
- Visual diff of frames — rejected: fragile, needs image libraries, and the spec excludes
  pixel-level regression testing.
- Duration as a sidecar YAML — rejected: drifts from the actual file; parse the GIF.

## R6 — Asset location, README placement and embed surface

**Decision**: commit the GIF at `docs/media/overview.gif`; add a short **"See a turn"** subsection
in `README.md` immediately after the existing Overview paragraphs, with the image, alt text stating
the stages, and one caption line; put the copyable snippet and full procedure in
`docs/overview-demo.md`. The snippet is `<img src="docs/media/overview.gif" alt="..." width="1200">`.

**Rationale**: a `docs/media/` directory keeps binary assets out of the package tree while staying
inside the repository, so a clone, GitHub's renderer and a plain static page all resolve the same
relative path. Placing the demo after the Overview prose lets the text explain first and the loop
illustrate second, without displacing the wordmark or install instructions. `docs/` is new but is
the conventional home for a procedure page and the asset it produces.

**Alternatives considered**:
- `byo/ops/static/` — rejected: it would ship the demo GIF in the wheel and mix documentation media
  with runtime assets.
- A top-level `assets/` or `media/` — rejected: `docs/media/` groups the asset with its procedure.
- An external host — rejected: the spec requires the repository to serve the bytes.
- Git LFS — rejected: one ≤5 MB file does not justify the setup and breaks plain-clone viewing.

## R7 — Accessibility and honesty of the copy

**Decision**: alt text names the four visible stages ("The Overview map during one turn: the
memory gate decides, the loop calls a tool, and the reply streams back"); the caption repeats the
same stages in one sentence. The recorded first frame is the idle Overview with the map lit at the
start, which is meaningful as a still. No flashing: 15 fps with no rapid color changes. The docs
state that the GIF is a recording of the real dashboard, not a mock-up.

**Rationale**: a GID in a README is decorative to some readers and the whole point to others; alt
text and a caption carry the meaning when animation is off. Matching the text to the frames avoids
the "caption promises a stage that never appears" failure.

**Alternatives considered**:
- Empty or generic alt text — rejected: fails the accessibility scenario and the review checklist.
- A separate static screenshot — rejected: two assets to keep in sync for no additional meaning.

## R8 — Keeping the demo from going stale

**Decision**: `docs/overview-demo.md` states the rule — any change that is visible in the Overview
must re-record the GIF in the same change (or record why the demo is unaffected) — and
`specs/011-overview-demo-gif/spec.md`'s review checklist item is the process gate. Automated checks
cannot judge visual staleness; they only catch missing/malformed/oversized files and broken links.

**Rationale**: the repository's constitution asks each subsystem's documentation to carry the
"why" next to the "how"; a stale-recorded README is a correctness problem for a project whose
premise is showing real behavior. A same-change rule is cheaper than a visual-diff system.

**Alternatives considered**:
- CI regeneration — rejected: needs a browser and a display.
- Automatic visual diff — rejected: brittle and out of scope.
- "Refresh when convenient" — rejected: that is how demos go stale.

## R9 — Embed contract for a plain page

**Decision**: the documented snippet is a single `<img>` with the repo-relative path, explicit
`width="1200"`, and the alt text; the docs note that an external page copies the GIF next to its
HTML (or uses its own URL) and adjusts `src`. No `<video>`, no player, no script, no autoplay.

**Rationale**: a GIF is an image; treating it as one keeps the README, GitHub Markdown and static
HTML on the same mechanism and satisfies the "embeddable in a web page" request with zero runtime.
Explicit width prevents a page's CSS from shrinking labels below legibility.

**Alternatives considered**:
- An `<iframe>` embed — rejected: needs a hosted page and JavaScript-free iframes are awkward.
- A `<video autoplay loop muted>` — rejected: heavier, codec-dependent, and GitHub sanitizes it.
- A JS lightbox — rejected: out of scope and breaks the no-script requirement.

## R10 — Why no `.specify` extension hooks were run

**Decision**: none. `.specify/extensions.yml` does not exist in this repository, so there are no
`before_plan` or `after_plan` hooks to dispatch.

**Rationale**: the speckit command's pre/post checks are conditional on that file; recording the
absence keeps the plan honest about what ran.
