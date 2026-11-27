# Feature Specification: Overview Demo GIF

**Feature Branch**: `011-overview-demo-gif (spec directory; no branch was created)`

**Created**: 2026-11-24

**Status**: Draft

**Input**: User description: "清除上述这些specs，改成了录制一小段动图包含overview的执行过程，并且可以嵌入网页"

**Scope reference**: The deliverable is a short, committed animated image (GIF) of the dashboard's
**Overview** while one agent turn executes, plus the repeatable procedure that produces it and the
embed that shows it on the project's README and any web page. The recording is made from the real
dashboard rendering a deterministic, offline turn. This feature replaces the earlier hosted-
deployment and multi-platform release-package directions for this slot; neither is part of the
deliverable. Product behavior, the CLI and the dashboard's visual design are unchanged — the GIF
is a recording of them, not a redesign of them.

**Current state (verified in this workspace, 2026-11-24)**:

- The dashboard's Overview is a live runtime map: the memory gate, working memory, the loop, tool
  calls, the reply, the memory stores, the trajectory and spend. Its README description promises
  that a part lights when its step actually starts and stays lit while the step runs, and that the
  map is a projection of the recorded turn rather than a re-enactment.
- The dashboard is plain HTML, CSS and JavaScript served by `byo dashboard` on
  `127.0.0.1:7777` (state in `~/.byo` / `BYO_HOME`); there is no front-end build step. The turn
  runs over `/api/chat/stream` (SSE) and the map follows `/api/live` polling.
- The repository already has an offline scripted model adapter (`evals/scripted.py`) that replays
  JSON scripts — text, tool calls, usage, delays — with no network and no credential, through the
  same protocol the real adapters implement. `Agent(settings, adapter=...)` accepts it, and
  `make_server(settings, agent=...)` accepts the resulting agent, so a deterministic dashboard turn
  can be produced without a model key.
- The default test path is offline and uses no browser runner. Repository precedents (specs 003,
  004, 007, 009) explicitly reject Playwright/Puppeteer or a Node toolchain, and spec 003 notes
  that headless screenshots were blocked by the session sandbox. Recording therefore cannot be an
  automated CI step; it is a local, documented capture.
- `README.md` currently embeds only the brand wordmark (`byo/ops/static/brand/wordmark.svg`); there
  is no `docs/` directory, no `scripts/` directory and no image asset beyond the brand and
  dashboard static files. There is no GitHub Actions workflow in the repository.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - See the Overview run without installing anything (Priority: P1)

A person lands on the project's README (or any page that embeds the demo) and sees, without
clicking or installing, a short loop of the dashboard's Overview during one turn: the memory gate
resolves, working memory assembles, the loop lights a step, a tool call appears, the reply streams,
and the timeline and spend register the finished turn. The image is small enough to load quickly,
loops cleanly, and is accompanied by alt text and one sentence that says what it shows. They come
away understanding that this dashboard is a live projection of a real turn, not a mockup.

**Why this priority**: The recorded demo *is* the deliverable; a README visitor is the audience it
exists for. Without this story there is no feature.

**Independent Test**: Open the README on GitHub and on a locally cloned checkout, and open a
minimal HTML page that embeds the same asset with the documented snippet. Confirm the image loads
from the repository path, loops, stays within the size and length budget, shows the four stages
(gate, loop step, tool call, reply/timeline) legibly at 800 px wide, and contains no personal data.

**Acceptance Scenarios**:

1. **Given** the repository's README, **When** a visitor opens it, **Then** the demo GIF renders
   from its committed relative path with alt text and no broken-image indicator.
2. **Given** one loop of the GIF, **When** the visitor watches it, **Then** the Overview visibly
   shows the gate decision, working memory or loop, at least one tool call, the streamed reply, and
   the turn's timeline/spend — each stage visible long enough to be recognized, not a blur.
3. **Given** the GIF file, **Then** it is 8–15 seconds long, loops, is at least 12 frames per
   second, is at most 5 MB, is 960–1280 px wide, and its step labels remain readable when displayed
   at 800 px wide.
4. **Given** the recorded frames, **Then** they contain no model key, credential, `.env` value,
   personal data, email address, real name or absolute filesystem path; the demo prompt, tool data
   and visible clock/locale are synthetic and fixed.
5. **Given** a visitor who prefers reduced motion, **When** they encounter the embed, **Then** the
   still first frame, the alt text and the one-sentence description still convey what happens, and
   nothing flashes faster than a comfortable rate.

---

### User Story 2 - Regenerate the demo when the dashboard changes (Priority: P1)

A maintainer changes something visible in the Overview. They do not want the README to keep
showing an outdated dashboard, and they do not want to hand-edit an animation. Following the
feature's documentation, they start the demo turn against a temporary home directory with no model
key and no network, record a fixed viewport, trim and encode it, verify size and length, and commit
the new asset in the same change as the UI update. The procedure is short enough to repeat whenever
needed, and the resulting frames are reproducible: the same scripted turn in the same order every
time.

**Why this priority**: A demo that cannot be regenerated becomes a lie. The procedure and the
deterministic demo turn are what keep the asset honest, so this ranks with the asset itself.

**Independent Test**: From a fresh clone, follow only the documented procedure: start the demo
mode, confirm the scripted turn runs with no key and no network, record and encode, then run the
documented verification. Repeat three times and confirm the ordered turn stages and the asset
constraints are identical.

**Acceptance Scenarios**:

1. **Given** a fresh checkout, **When** the maintainer runs the documented demo command, **Then**
   the dashboard starts against a temporary home directory with a fixed locale/timezone and a
   scripted turn, and requires no model key and no network.
2. **Given** the demo run, **When** it executes, **Then** it deterministically produces the same
   ordered stages (gate, loop step, one tool call, streamed reply, timeline/spend) on repeated
   runs, and it never reads or writes the maintainer's real home directory or `.env`.
3. **Given** the documented capture-and-encode procedure, **When** it is followed with the named
   local tools, **Then** it produces a GIF that passes the same size, length, dimension and
   legibility checks as the committed one, in 15 minutes or less.
4. **Given** a new Overview change, **When** the change is reviewed, **Then** the same change
   updates the demo asset (or explicitly states why the demo is unaffected), and the review
   checklist confirms the frames match the current dashboard.
5. **Given** the repository's offline checks, **When** `make eval` / `make gate` runs, **Then** the
   demo's determinism and the asset's presence/format/size are checked offline, with no browser
   automation and no new runtime dependency.

---

### User Story 3 - Put the demo on the project's page (Priority: P2)

A maintainer wants the same demo on a simple project page (or in a README elsewhere). They copy
the documented embed snippet — an `<img>` with the asset path, width, and alt text — paste it into
plain HTML or Markdown, and it works: no player, no script, no autoplay video, no audio. The image
pulls its own background and looks intentional on a light page, and its size does not
dominate the page.

**Why this priority**: "Can be embedded in a web page" is part of the request, but the README
embed already exercises the same image; the generic snippet is a small, valuable addition.

**Independent Test**: Create a minimal static HTML page containing only the documented snippet,
serve it over a local HTTP server, and open it; verify the image renders, the alt text is present,
no JavaScript or media controls appear, and the page works with JavaScript disabled.

**Acceptance Scenarios**:

1. **Given** the documented snippet, **When** it is pasted into a plain HTML page, **Then** the GIF
   renders as a normal image with the specified width and alt text, and no script, player, audio or
   autoplay-video element is needed.
2. **Given** the snippet, **When** it is pasted into GitHub-flavored Markdown, **Then** it renders
   using the repository-relative path, and the image is not replaced by a link or a broken icon.
3. **Given** the demo on a light page, **When** it loads, **Then** the frame is self-contained (its
   own background and border treatment) and does not depend on the page's CSS or theme.
4. **Given** the documented alt text and caption, **When** the image fails to load, **Then** the
   alt text still states what the demo shows and why it matters.

---

### User Story 4 - The demo stays clean, small and honest (Priority: P2)

A maintainer or reviewer checks the demo before it ships: no secrets or personal data in any
frame, no absolute path or real name, no third-party footage, a file small enough for a README on a
slow connection, and a short description that matches what the loop actually shows. The
verification is a documented checklist rather than a matter of memory, and the automated checks
catch a missing, malformed or oversized asset before it reaches the README.

**Why this priority**: A published recording of a real machine can leak more than a screenshot, and
a bloated GIF defeats its own purpose. It ranks just below producing and updating the asset.

**Independent Test**: Run the asset/content scan and the documented review checklist against a
candidate GIF and its fixture; corrupt or truncate a copy and confirm the automated asset check
fails; replace the asset with an oversized file and confirm the size check fails; confirm the
README and snippet still point at the real file.

**Acceptance Scenarios**:

1. **Given** a candidate GIF, **When** it is reviewed with the checklist, **Then** every frame and
   the committed fixture are free of API keys, credentials, personal data, real identities and
   absolute developer paths.
2. **Given** a missing, truncated or non-GIF file at the documented path, **When** `make eval`
   runs, **Then** the asset check fails with a message naming the path and the problem.
3. **Given** an asset larger than the size budget, **When** the checks run, **Then** they fail and
   name the budget and the actual size; the documentation says how to reduce it without dropping a
   stage.
4. **Given** the README embed, **When** the link is checked, **Then** it resolves to the committed
   file and the alt text is non-empty.
5. **Given** the demo's description, **When** it is compared with the loop, **Then** the caption
   names the same stages the frames show (gate, tool call, reply, timeline), with no stage claimed
   that is not visible.

## Edge Cases

- **The GIF exceeds the size budget**: reduce frame rate, palette and dimensions in that order, and
  shorten the loop only if every required stage stays visible; never drop the tool call or the
  reply to hit the number.
- **Retina/HiDPI capture doubles the pixels**: record at 1× logical size or downscale to the
  target width; text must still be readable at 800 px display width.
- **macOS screen-recording permission is denied, or a sandbox blocks browser automation**: the
  capture step is documented as a local, human-run step with the permission prompt explained;
  nothing in the automated checks depends on a browser.
- **The demo accidentally uses the real home directory**: the documented command and its test pin
  a temporary `BYO_HOME`, a fixed timezone/locale and synthetic data; the real home is asserted
  untouched.
- **A tool needs the network**: the demo turn uses only an offline path: `query_weather` is served
  by a committed Open-Meteo snapshot through an injected client, so it makes no network call; the
  live weather and web-search integrations are never invoked, and the demo run is exercised with
  networking disabled.
- **The demo prompt is too long or personal**: the committed prompt is fixed, neutral and short;
  the recording never includes someone's real question or data.
- **The dashboard shows the machine's clock, timezone or hostname**: the demo pins a fixed
  timezone/locale and avoids identifying strings, so the frames are stable and safe to publish.
- **Browser chrome, cursor, scrollbars, notifications or a blinking caret appear**: capture a fixed
  viewport with browser chrome cropped, the cursor moved out of frame, and no overlay visible.
- **The loop seam jumps or restarts abruptly**: trim so the first and last frames are close (or hold
  the final state briefly) and the loop reads as intentional.
- **A stage is too fast to see**: add scripted delays in the demo fixture so each stage has a
  visible floor; a real model's timing is intentionally not used.
- **A stage is too slow or the capture runs long**: trim with the timeline, keep the four required
  stages, and target 8–15 seconds rather than 20.
- **GitHub or a local markdown renderer handles the path differently**: use a repository-relative
  path that works when rendered on GitHub and from a clone, and test both.
- **An external page's CSS resizes the image**: the snippet sets an explicit width and the asset
  remains legible down to 800 px; the GIF is not expected to scale below that.
- **The Overview UI changes again after the recording**: the review checklist flags the demo as
  stale; the same change must regenerate it (or state why it is unaffected).
- **Someone embeds the GIF in a context that forbids animation**: the first frame is a valid,
  understandable still, and the alt text and caption carry the meaning.
- **A contributor replaces the asset with a stock animation**: the demo fixture and the documented
  stages give the review a concrete reference; the recording must be produced from this dashboard,
  not substituted with unrelated footage.
- **The file is committed through Git LFS or a submodule by mistake**: the asset check expects a
  regular file at the path; the documentation says it is committed directly.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The repository MUST contain one committed animated GIF, recorded from the running
  dashboard's Overview during one complete demo turn; the frames MUST come from the real dashboard
  UI, not from a mockup, a re-creation or unrelated footage.
- **FR-002**: The demo turn MUST be deterministic and offline: it MUST use the repository's
  scripted model adapter, require no model key and no network, write only to a temporary home
  directory, and produce the same ordered stages on repeated runs — gate decision, working
  memory/loop step, one tool call, streamed reply, and the turn's timeline/spend.
- **FR-003**: The repository MUST document a repeatable regeneration procedure that starts from a
  fresh checkout and requires only the named local tools: start the demo, record a fixed viewport,
  trim, encode to GIF, and verify the result. The scripted turn and its fixture MUST be committed so
  the recording is reproducible from the repository alone.
- **FR-004**: The GIF MUST be 8–15 seconds long, loop, be at least 12 frames per second, be at most
  5 MB, be 960–1280 px wide, use the dashboard's light theme (its default), and keep its step labels readable when
  displayed at 800 px wide.
- **FR-005**: The GIF MUST live at a stable, documented path in the repository and MUST be embedded
  in `README.md` with a repository-relative path, non-empty alt text and an explicit display width;
  the embed MUST render on GitHub and from a local clone.
- **FR-006**: The repository MUST provide a copyable embed snippet for a plain web page (an `<img>`
  with the same path, width and alt text) plus a one-sentence caption; the demo MUST be embeddable
  without JavaScript, a video player, audio or an autoplay video element.
- **FR-007**: The alt text and the caption MUST describe the same stages the loop shows (gate, tool
  call, reply, timeline), and the embed MUST provide a meaningful still first frame for people or
  contexts where the animation does not play; nothing MUST flash at a distressing rate.
- **FR-008**: No frame, fixture, file name or caption of the demo MAY contain an API key, credential,
  `.env` value, personal data, email address, real name, absolute developer path, hostname or other
  identifying machine detail; the demo MUST use synthetic data and a fixed timezone/locale.
- **FR-009**: The demo harness MUST be development-only: it MUST NOT add a runtime dependency,
  change the CLI or dashboard behavior, or require a new production flag; it MUST use the existing
  adapter and server seams, and the local test/lint path (`make eval`, `make lint`, `make gate`)
  MUST keep working offline and unchanged.
- **FR-010**: Automated offline checks MUST fail when the asset is missing, is not a GIF, exceeds
  the size budget, or the README link does not resolve, and MUST verify that the demo turn produces
  the expected ordered stages without network and without touching the real home directory.
- **FR-011**: The documentation MUST state how to record and encode the demo (including the
  required local screen-recording and GIF-encoding tools), the fixed viewport and theme, the
  verification checks, the update rule when the Overview UI changes, and why recording is a
  human-run local step rather than an automated browser step.
- **FR-012**: The demo prompt and tool data MUST be fixed, short and neutral; the scripted delays
  MUST give every required stage a visible floor; the demo MUST NOT use a tool that calls the
  network.
- **FR-013**: The recorded viewport MUST exclude browser chrome, notifications, the mouse cursor,
  scrollbars that move, and any overlay; the frames MUST be stable and legible, with no blur from
  scaling.
- **FR-014**: The demo asset MUST be a regular committed file (not Git LFS, not a submodule, not a
  generated-at-view-time animation), so GitHub, a clone and a plain page all serve the same bytes.
- **FR-015**: A change that visibly alters the Overview MUST update the demo asset in the same
  change, or explicitly record why the demo is unaffected; the review checklist MUST include the
  visual match between the frames and the current dashboard.
- **FR-016**: The demo MUST be project-owned content: no third-party footage, stock animation,
  external font or licensed clip may be embedded beyond what the dashboard itself renders.
- **FR-017**: The README MUST include the demo near the current Overview description, without
  displacing the wordmark, install instructions or the existing textual description, and without
  requiring a network fetch beyond the image itself.

### Key Entities *(include if feature involves data)*

- **Demo turn**: the fixed, scripted agent turn used for recording; carries the prompt, the
  scripted gate decision, the tool call and data, the reply text, usage numbers, and the pacing
  delays; deterministic and offline.
- **Demo fixture**: the committed JSON script and any local tool data that make the demo turn
  reproducible from the repository.
- **Capture session**: the environment used to record: fixed viewport, dashboard theme, window
  chrome removed, cursor hidden, fixed timezone/locale, screen-recording tool and encoder.
- **Demo asset**: the committed GIF; carries its path, byte size, dimensions, duration, frame rate,
  loop behavior and content stages.
- **Embed entry**: the README reference and the copyable HTML snippet; carries the alt text, width,
  caption and the stages the text promises.
- **Regeneration procedure**: the documented steps from fresh checkout to verified asset, including
  the demo command, capture, trim, encode, checks and update rule.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a review with at least five people unfamiliar with the project, at least four can
  correctly name the four stages shown (gate, tool call, reply, timeline) after watching one loop
  of the embedded GIF.
- **SC-002**: The GIF is 8–15 seconds, at least 12 fps, at most 5 MB, 960–1280 px wide, loops
  cleanly, and its labels are readable at 800 px display width; it renders on GitHub and in a
  plain HTML page.
- **SC-003**: From a fresh clone, a maintainer following only the documented procedure produces a
  compliant GIF in 15 minutes or less, successfully on 3 of 3 attempts, with no model key and no
  network access.
- **SC-004**: 20 consecutive demo runs produce the same ordered stages (gate, one tool call, reply,
  timeline) and the same visible content; zero runs make a model or network call.
- **SC-005**: Reviews and automated scans find zero API keys, credentials, personal data, real
  identities or absolute developer paths in the frames, the fixture, the file name or the caption;
  a demo run leaves the real home directory untouched (byte-for-byte check).
- **SC-006**: `make gate` and `make eval` pass offline, the runtime dependency set does not grow,
  and the CLI and dashboard behave exactly as before the feature.
- **SC-007**: The documented `<img>` snippet renders the GIF with alt text in plain HTML and
  GitHub Markdown, with JavaScript disabled, and introduces no player, audio or autoplay video.
- **SC-008**: With networking disabled, the demo turn completes and the dashboard shows all four
  stages; zero outbound requests are observed.
- **SC-009**: The demo adds at most 5 MB of page weight and is the only new asset the embed
  requires; the README's other images, text and instructions are unchanged.
- **SC-010**: In release review, every change that visibly alters the Overview either refreshes the
  demo asset in the same change or records why the demo is unaffected; no stale demo ships.

## Out of Scope

- Hosted deployment and the earlier Vercel/domain direction, and the multi-platform release-package
  direction; this feature delivers a documentation asset only.
- Automated recording in CI, and browser automation dependencies (Playwright, Puppeteer, Selenium,
  a Node toolchain) for capture or tests.
- Animated SVG, MP4, WebM, APNG or any video format; a video player, audio narration or an
  interactive/clickable demo.
- A public demo site or hosted live instance; the GIF is a static repository asset.
- Light-theme, localized or multiple demo variants; a single fixed demo is in scope.
- Product or visual-design changes, new dashboard features, or performance work on the dashboard.
- Recording other views (Tools, Memory, Chat, Observability) or multiple turns.
- Pixel-diff or visual-regression tests for the GIF; the checks cover presence, format, budget,
  determinism and content review, not frame-level comparison.
- Replacing the wordmark, restructuring the README beyond adding the demo, or creating a new
  website.
- Licensing or attribution pages for third-party assets; none are used.
- Git LFS setup for binary assets.

## Assumptions

- The requested "动图" is a GIF file, deliberately chosen over a video for GitHub README
  compatibility and for embedding as a plain image; one demo is enough.
- The recorded viewport is roughly 1200×750 px at 1×, in the dashboard's light theme, with
  the Overview map and its step labels visible; the final GIF is 960–1280 px wide.
- The demo turn is produced with the existing scripted adapter and a committed fixture, using an
  offline path: the weather tool is fed a committed Open-Meteo snapshot through an injected
  client, and its clock is pinned so the demo's "today" is stable; live weather and web search are
  never invoked.
- Recording is a local, human-run step on the maintainer's machine with the operating system's
  screen-recording facility and an encoder such as ffmpeg or gifski; these are documented external
  tools, not repository dependencies, and CI does not record.
- The README is the primary embed surface; the copyable snippet covers other static pages. The
  target repository is `lambeta/byo-agent`; the asset is committed directly, without Git LFS.
- The demo pins a temporary home directory, a fixed timezone/locale and synthetic content so that
  frames are stable, safe and free of the maintainer's machine details.
- The asset budget is 5 MB hard, with 3 MB as the comfortable target for a README on a slow
  connection; 12–15 fps is sufficient for a dashboard whose steps last about a second.
- The demo is refreshed when the Overview changes, as part of the same reviewed change; automated
  checks catch gross asset problems but cannot judge visual staleness, which review covers.
- The existing offline suite (`make eval`, `make gate`) is the right place for the demo's
  determinism and asset checks; no new test service or browser runner is introduced.
- The audience reads English; the demo's question and reply are in English, matching the current
  README and dashboard copy, with no localization in scope.

## Dependencies

- The existing scripted model adapter (`evals/scripted.py`), its fixtures, and the dashboard
  server's `Agent`/`make_server` injection seams.
- The dashboard's current Overview rendering and static assets; the demo depends on the UI it
  records.
- A local browser and operating-system screen-recording capability, plus a GIF encoder (ffmpeg or
  gifski) on the maintainer's machine; these are documented prerequisites, not package
  dependencies.
- The repository's offline test and lint path for the automated checks.
- GitHub's README rendering of repository-relative images, and a plain static page for the snippet
  test; no external image host is required.
