# Quickstart: Overview Demo GIF

**Feature**: `specs/011-overview-demo-gif` | **Plan**: [plan.md](./plan.md) | **Date**: 2026-11-24

Runnable validation scenarios. Each one proves a user story from
[spec.md](./spec.md) without a model key and without network access (except where a scenario says
otherwise). Implementation details are deliberately left to `tasks.md`.

## Prerequisites

```bash
uv venv && uv pip install -e ".[dev]"
# optional, for recording:
ffmpeg -version        # or: brew install ffmpeg
# gifski is an alternative encoder: brew install gifski
```

No `BYO_API_KEY` is needed for any scenario below.

## Scenario 1 — Watch the demo turn (US1, US2)

1. Run:

   ```bash
   make demo
   # byo demo → http://127.0.0.1:7788   (home: /tmp/byo-demo-xxxx)
   # demo turn: "成都今天适合穿什么衣服？"
   ```

2. Open `http://127.0.0.1:7788` in a browser.
3. Paste the printed demo turn into the chat dock and send it.
4. Observe, in order: the gate lane decides (skip), the loop lights, a `query_weather` tool card
   appears with the fixed 成都 snapshot, the reply streams
   `成都今天 9.9–13.8°C，阴有小雨，建议穿薄羽绒或风衣加毛衣，出门带伞。`, and the
   timeline/receipt fills in.
5. Press `Ctrl-C`.

**Expected**: the page is the normal Overview, the turn runs entirely offline, the home printed is
under the system temp directory, and no credential was requested.

**Negative checks**:

- With networking disabled (Wi-Fi off), repeat steps 1–4: identical result.
- Before/after the run, `ls -la ~/.byo` shows no new or changed files; every demo file lives under
  the printed temp home.
- Point `--home` at `~/.byo` explicitly: the harness refuses and explains why.

## Scenario 2 — Determinism and offline checks (US2, US4)

```bash
make eval
# or narrowly:
uv run pytest -q evals/deterministic/test_demo_asset.py
```

**Expected**: the new checks pass and assert:

- the committed fixture replays to the same stages twice: gate → `query_weather` → fixed reply,
  exactly one tool call, 2 iterations;
- the demo settings point at a temp home, never `~/.byo`;
- `docs/media/overview.gif` exists, is a GIF, is 960–1280 px wide, ≤ 5 MB, 8–15 s, ≥ 12 fps;
- `README.md` and `docs/overview-demo.md` reference the asset with non-empty alt text.

Run the demo twice and compare the visible stages by eye; the ordered stages and copy must match.

## Scenario 3 — Re-record the asset (US2)

1. Follow `docs/overview-demo.md`: start `make demo`, size the browser window to the fixed viewport
   (1200×750 at 100 % zoom, light theme), copy the demo turn, record the screen with the OS
   recorder.
2. Trim and encode with the documented ffmpeg command (or gifski) so the loop is 8–15 s, 15 fps,
   ≤ 5 MB, 1200 px wide.
3. Replace `docs/media/overview.gif` and re-run scenario 2.
4. Open the GIF in a browser and play it once: the four stages are legible at 800 px width, the
   loop seam is clean, no cursor/browser chrome/notification is visible, and no path or personal
   data appears.

**Expected**: `make eval` passes and the new file satisfies every budget; the README renders the
new loop without a broken image.

## Scenario 4 — Embed on a plain page (US3)

1. Create a scratch page:

   ```bash
   mkdir -p /tmp/demo-embed && cd /tmp/demo-embed
   cp <repo>/docs/media/overview.gif .
   ```
2. Paste the snippet from `docs/overview-demo.md` into `index.html` (adjust `src="overview.gif"`),
   with the documented alt text and `width="1200"`.
3. Serve and open:

   ```bash
   python3 -m http.server 8090
   # open http://127.0.0.1:8090
   ```

4. Disable JavaScript in the browser and reload; then break the image path and reload.

**Expected**: the GIF renders and loops with no player, audio, script or autoplay; with JavaScript
off it still renders; with the path broken, the alt text still states the stages. The same snippet
pasted into GitHub Markdown renders from the repository-relative path.

## Scenario 5 — Fresh-clone regeneration budget (SC-003)

From a fresh clone, follow only `docs/overview-demo.md` to produce a compliant GIF, timing the
whole procedure. Repeat three times.

**Expected**: 3/3 attempts finish in 15 minutes or less with no model key and no network, and each
result passes scenario 2's checks.

## Scenario 6 — Review checklist (US4, SC-010)

Run the manual review from `docs/overview-demo.md` against the committed asset:

- frames contain no key, credential, email, real name, hostname or absolute path;
- the caption/alt text names exactly the stages visible (gate, tool call, reply, timeline);
- the dashboard version in the frames matches the current Overview;
- no `<video>`, `<audio>`, `<script>` or autoplay in the README or snippet.

**Expected**: every item passes; a visibly changed Overview with an unchanged GIF fails the review
and must be re-recorded or waived in the same change.

## Artifacts produced by this feature

```text
evals/demo_dashboard.py                 # dev-only runner
evals/fixtures/models/overview-demo.json # committed scripted turn
evals/deterministic/test_demo_asset.py  # offline checks
docs/media/overview.gif                 # recorded asset
docs/overview-demo.md                   # procedure + snippet + update rule
README.md                               # "See a turn" embed
Makefile                                # `demo` target
```
