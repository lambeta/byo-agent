# Contract: Demo Asset and Embeds

**Feature**: `specs/011-overview-demo-gif` | **Date**: 2026-11-24

## Asset

| Item | Value |
|------|-------|
| Path | `docs/media/overview.gif` |
| Form | one regular committed GIF file (no Git LFS, no submodule, no generated-at-view-time animation) |
| Budget | 8–15 s, ≥ 12 fps, ≤ 5 MB, 960–1280 px wide, loops infinitely, light dashboard theme |
| Truth | a recording of the real dashboard Overview during the demo turn (contract: [demo-harness.md](./demo-harness.md)); never a mock-up or stock animation |
| Content | gate decision, working memory/loop, one `query_weather` tool call for 成都, streamed Chinese reply, timeline/receipt; no key, credential, email, real name, host name, or absolute filesystem path |
| First frame | the idle/starting Overview, meaningful as a still |
| Flash | no rapid flashing or strobing; the 15 fps dashboard animation is a normal pace |

## README embed (Markdown)

Placed in a new **"See a turn"** subsection directly after the existing Overview prose in
`README.md` (before the Weather paragraph):

```md
### See a turn

![The Overview map during one demo turn: the memory gate decides, the loop calls a tool, the
reply streams, and the timeline records the turn.](docs/media/overview.gif)

*One turn on the Overview: gate → tool call → streamed reply → timeline, recorded from the real
dashboard. [How this was recorded](docs/overview-demo.md)*
```

Rules: the `src` is repository-relative and resolves on GitHub and from a clone; alt text is
non-empty and names the visible stages; the caption does not claim a stage the frames do not show.

## Plain-page embed (HTML)

`docs/overview-demo.md` contains this copyable snippet:

```html
<img
  src="docs/media/overview.gif"
  alt="The Overview map during one demo turn: the memory gate decides, the loop calls a tool, the reply streams, and the timeline records the turn."
  width="1200"
>
```

Rules:

- Use a plain `<img>`; no `<script>`, `<video>`, `<audio>`, player, iframe or autoplay.
- Keep the alt text identical or equivalent to the README's.
- Keep an explicit `width` so the host page's CSS cannot shrink labels below legibility; the asset
  stays readable down to 800 px displayed width.
- For a page outside the repository, copy `overview.gif` next to the page (or use its own URL) and
  adjust `src`; the repository path is the default.
- The image carries its own light background; a light page needs no extra wrapper styling.

## Update rule (documented in `docs/overview-demo.md`)

> If the change is visible in the Overview, re-record the GIF in the same change, or state in the
> pull request why the demo is unaffected. Automated checks cannot see visual staleness; the
> reviewer compares the frames with the running dashboard.

## Validation (implemented in `evals/deterministic/test_demo_asset.py`)

1. `docs/media/overview.gif` exists, starts with `GIF87a`/`GIF89a`, width 960–1280, height > 0,
   byte size ≤ 5 MB, duration 8–15 s, fps ≥ 12.
2. `README.md` contains `docs/media/overview.gif` and a non-empty image alt text.
3. `docs/overview-demo.md` contains an `<img` snippet with the asset path and the alt text.
4. Neither embed uses `<video`, `<script`, `<audio` or `autoplay`.
5. The recorded fixture still replays to the same stages (see the harness contract).
