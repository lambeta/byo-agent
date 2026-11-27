# Recording the Overview demo

`README.md` shows a short GIF of the dashboard's **Overview** during one agent turn: the
memory gate decides, a `query_weather` tool call runs, the reply streams, and the timeline and
spend register the finished turn. The GIF is a recording of the real dashboard — never a
mockup, a re-enactment or stock footage — and this page is how to produce it again.

## Why it is recorded by hand

The repository's deterministic suite is offline and has no browser runner: earlier work
(specs 003, 004, 007, 009) rejected Playwright/Puppeteer and a Node toolchain, and headless
screenshots are blocked in the usual sandbox. Recording is therefore a short, documented
local step: start the demo server, capture the screen, encode, verify, commit. The demo
*content* is automated and deterministic; only the pixels are captured by a person. (The
current asset was captured with headless Chrome over the DevTools protocol for convenience;
that capture script is not committed. The procedure below is the portable, dependency-free
path and reproduces the same frames.)

## The demo turn

The committed script `evals/fixtures/models/overview-demo.json` is replayed by the existing
scripted adapter through the real `Agent`, tools and dashboard:

1. **Gate** — the small-model call answers `{"needs_memory": false, ...}` after 500 ms.
2. **Loop** — the model asks `query_weather` for `成都`; the tool runs after 900 ms against
   the committed Open-Meteo snapshot in `evals/fixtures/models/overview-weather.json`, not
   the network, and returns the current reading and four daily forecasts.
3. **Reply** — “成都今天 9.9–13.8°C，阴有小雨，建议穿薄羽绒或风衣加毛衣，出门带伞。” streams in
   after 700 ms.

There is exactly one tool call, no long-term memory is needed, and the demo makes no network
call: the weather client is replaced by a local reader of the committed snapshot, and the
weather clock is pinned to `2026-11-24T07:15Z` so “today” is stable in every recording.

## Prerequisites

- The project environment (`uv venv && uv pip install -e ".[dev]"`).
- A local browser at 100% zoom.
- macOS: QuickTime Player (“File → New Screen Recording”) or `screencapture -v`.
- `ffmpeg` (with `palettegen`/`paletteuse`) or `gifski` to encode the GIF.
- About 15 minutes, including verification.

## 1. Start the demo

```bash
make demo
# equivalent: uv run python evals/demo_dashboard.py --port 7788
```

The server prints its throwaway home directory and `http://127.0.0.1:7788`. It needs no API
key and makes no network call; it refuses a `--home` inside the real `BYO_HOME`. Open the URL
in the browser and keep the window at **1200×750** content pixels (100% zoom, the dashboard's
light theme, bookmarks bar hidden, no other tabs visible).

## 2. Capture the turn

1. Start recording the browser window/region.
2. Hold the idle Overview for about one second.
3. Type exactly `成都今天适合穿什么衣服？` into the chat and send it.
4. Let the gate light, the `query_weather` call run, and the reply stream in; the turn takes
   roughly four seconds.
5. Hold the finished state (timeline, spend, reply) for two seconds, then stop recording.

Keep the cursor out of the recorded region, and crop browser chrome rather than resizing it
into the frame. With `screencapture -v` on macOS:

```bash
screencapture -v -R 100,120,1200,750 ~/Desktop/overview-demo.mov
```

(`-R x,y,w,h` is the region; adjust the origin to the browser content area.)

## 3. Trim and encode

Trim to 8–15 seconds around the turn, then encode at 12–15 fps, 1200 px wide and at most
192 colors. With ffmpeg:

```bash
ffmpeg -ss 00:00:01.0 -t 10 -i ~/Desktop/overview-demo.mov \
  -vf "fps=15,scale=1200:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=192[p];[s1][p]paletteuse=dither=bayer:bayer_scale=5" \
  -loop 0 docs/media/overview.gif
```

Or with gifski:

```bash
gifski --fps 15 --width 1200 --quality 85 -o docs/media/overview.gif ~/Desktop/overview-demo.mov
```

Target 3 MB, hard limit 5 MB. If it is over budget, lower the fps to 12, then the palette,
then the width — never drop the tool call or the reply to save bytes.

## 4. Verify

```bash
make eval          # offline asset + demo checks
ls -lh docs/media/overview.gif
```

The checks require: `GIF87a`/`GIF89a` magic, 960–1280 px wide, ≤5 MB, 8–15 s total duration,
≥12 fps, a README reference with alt text, and the documented embed snippet. Watch the GIF
once more at 800 px wide: the gate, the tool call, the reply and the timeline must all be
recognizable within one loop.

## Regenerating it when the dashboard changes

The demo is part of the product's documentation, so it follows the same rule as the
screenshots in a manual:

- If a change visibly alters the Overview, **update the GIF in the same commit** (or state in
  the change why the demo is unaffected).
- The regeneration path is the one above: `make demo`, capture, trim, encode, `make eval`.
  From a fresh clone it should take 15 minutes or less, successfully, every time (3/3 in
  review).
- The scripted fixture and the harness are committed, so the *content* of the turn is
  reproducible even though the capture is manual.
- The automated checks catch a missing, malformed, oversized or leaky asset; they cannot
  judge whether the frames still match today's UI. That is the reviewer's job, with the
  checklist below.

## Embedding it on a page

The asset is a normal GIF with its own light background, so it works without the dashboard's
CSS. Copy this block into plain HTML (or Markdown):

```html
<img src="docs/media/overview.gif"
     alt="Dashboard Overview during one agent turn: the memory gate, a query_weather tool call for 成都, a streamed Chinese reply, and the turn's timeline"
     width="1200">
```

From the repository root the relative path is `docs/media/overview.gif`; on GitHub the same
path works in Markdown. For a page outside the repository, copy the GIF next to it and adjust
`src`. No JavaScript, player, audio or autoplay-video element is involved — the demo also
works with JavaScript disabled, and the alt text is the fallback when the image does not
load.

## Review checklist

- [X] Frames match the current Overview (same layout, labels and theme).
- [X] The gate decision, the `query_weather` tool call, the streamed reply and the timeline are
      all visible within one loop.
- [X] No API key, credential, email, real name, personal data or absolute path is visible in
      any frame; the clock is the fixed UTC demo clock.
- [X] The asset is 8–15 s, ≥12 fps, 960–1280 px wide and ≤5 MB.
- [X] `README.md` and the snippet above use the asset path with non-empty alt text, and the
      caption names the stages the frames actually show.
- [X] The GIF is committed directly (not through Git LFS) and loads on GitHub and in a local
      Markdown preview.
