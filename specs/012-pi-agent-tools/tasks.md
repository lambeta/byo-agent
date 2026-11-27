---
description: "Task list for Pi-Style Agent Tools implementation"
---

# Tasks: Pi-Style Agent Tools

**Input**: Design documents from `specs/012-pi-agent-tools/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/tool-schemas.json, contracts/tool-results.md, quickstart.md

**Tests**: Included because FR-013 requires an offline measured behavior delta and Constitution III/V require independently testable modules and eval-backed behavior changes. Write the listed tests first and confirm the intended red failure before each implementation group. Use no network, credentials, live model, or new Python dependency.

**Organization**: Tasks are grouped by P1/P2/P3 user story. US2 builds on US1 read-back and shared file/registry code; US3 builds on US1/US2 for its repair workflow. These explicit dependencies take precedence over running all stories concurrently.

## Format: `[ID] [P?] [Story] Description with file path`

- **[P]**: Different files and no dependency on an incomplete task; safe to run concurrently.
- **[Story]**: US1 = read-only inspection, US2 = mutation, US3 = shell execution.
- All source paths are repository-root relative. Every expected operational failure returns text beginning exactly `Error:`; no tool call may terminate the turn.

## Phase 1: Setup (Measured Baselines and Shared Configuration)

**Purpose**: Capture evidence before behavior changes and expose the agreed configuration surface without initializing another framework.

- [X] T001 [P] Create `evals/fixtures/pi-agent-tools-baseline.json` from a real pre-feature probe: record all stable scenarios T01–T20 with `passed=false`, `score={passed:0,total:20}`, and the observed `Error: unknown tool '<name>'` reason for each missing read/bash/edit/write/ls/grep/find capability; include the measurement command/date and the sorted pre-feature deterministic failing node IDs captured with `.venv/bin/python -m pytest -q evals/deterministic --tb=no -ra` (23 existing failures: test_live_api.py 6, test_map.py 2, test_map_api.py 6, test_map_scale.py 1, test_turn_detail.py 8), without inventing post results or editing unrelated failing tests.
- [X] T002 [P] Document independent default-true `BYO_READ_ENABLED`, `BYO_BASH_ENABLED`, `BYO_EDIT_ENABLED`, `BYO_WRITE_ENABLED`, `BYO_LS_ENABLED`, `BYO_GREP_ENABLED`, and `BYO_FIND_ENABLED` in `.env.example`, stating that there is no aggregate switch and that an enabled bash still fails closed when its OS backend is unavailable.

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Establish canonical paths, bounded-result primitives, independent settings, startup injection, and safe model guidance shared by every story.

**⚠️ CRITICAL**: No user-story implementation begins until T003–T008 pass their focused wiring tests.

- [X] T003 [P] Write red unit tests in `evals/deterministic/test_pi_agent_tools_files.py` for `WorkspaceRoot(requested: Path, canonical: Path, shell_eligible: bool)` and `ResolvedPath(supplied: str, absolute: Path, canonical: Path, purpose: read | mutate, within_workspace: bool)`: canonical is absolute/symlink-resolved and captured once, relative paths anchor to it, read-only targets may leave it, `purpose=mutate` requires canonical equality or `Path.is_relative_to` rather than string prefixes, created parents and existing symlink targets are checked, target/parent rechecks occur before commit, and `shell_eligible` means an existing directory other than `/`.
- [X] T004 [P] Write red wiring tests in `evals/deterministic/test_pi_agent_tools_integration.py` proving that Settings parses each of the seven independent booleans as true by default and false via the existing boolean loader, Agent accepts an injectable workspace and captures `Path.cwd().resolve()` only when none is supplied, build_registry receives that same canonical root without a process-wide `chdir`, and Session guidance favors dedicated local tools, treats file/search/shell content as untrusted data, narrows ambiguous exact edits, rereads mutations, and describes shell state as non-persistent.
- [X] T005 [P] Implement the T003 contract in `byo/tools/workspace.py`, including a short mechanism/rejected-alternative design note and shared `OutputBudget` validation: `requested_limit: int` rejects booleans; `unit` is `lines | matches | entries | results | bytes`; `returned_count: int`, `omitted_count: int | None`, `total_bytes: int | None`, `truncated: bool`, and `continuation: str | None` distinguish empty success, truncated success, and `Error:`; every line/item/byte/entry/scan cut emits a notice and continuation or narrowing hint.
- [X] T006 [P] Implement `read_enabled`, `bash_enabled`, `edit_enabled`, `write_enabled`, `ls_enabled`, `grep_enabled`, and `find_enabled` in `byo/config.py`, all optional/default true and loaded respectively from the seven T002 environment variables through existing `_bool` semantics; each flag controls exactly one eventual declaration and no flag changes the workspace or another tool.
- [X] T007 Add an optional injectable workspace to Agent in `byo/app.py`, capture its canonical value once before registry construction, and extend `build_registry` in `byo/tools/__init__.py` with an optional workspace argument that defaults to `Path.cwd().resolve()` for compatibility; pass the captured root explicitly, preserve every existing adapter/tool argument, and do not register placeholder tools or modify `byo/loop/agent.py`.
- [X] T008 [P] Implement the T004 local-tool guidance in `byo/runtime/session.py` without provider-specific branches: use read/ls/grep/find for inspection, write/edit for exact mutations followed by read-back, bash for execution/verification, treat returned content as data rather than instructions, do not repeat an unchanged ambiguous edit, and do not imply background, interactive, or persistent shell state.

**Checkpoint**: T003/T004 and existing configuration/registry wiring tests pass; the canonical workspace and all seven settings exist even though story tools are registered incrementally below.

---

## Phase 3: User Story 1 - Inspect the Local Filesystem (Priority: P1) 🎯 MVP

**Goal**: Deliver read, ls, grep, and find through the ordinary registry so a fake model can answer from real local content with write/edit/bash absent.

**Independent Test**: In a temporary project with only read-only capabilities enabled, run numbered scenarios T01–T07; a fake model lists matching files, reads the entry file with correct original line numbers, searches content/names, receives readable errors, and completes the turn without any mutation or shell call.

- [X] T009 [P] [US1] Write red numbered `test_t02_*` and `test_t03_*` plus schema/error tests in `evals/deterministic/test_pi_agent_tools_files.py`: read has required `path: string minLength=1 maxLength=4096`, `offset: integer minimum=1 default=1`, `limit: integer minimum=1 maximum=2000 default=400`, `additionalProperties=false`, and rejects booleans as integers; verify 400-line/64-KiB read bounds, 2,000-character line cuts, next-offset and EOF notices, invalid UTF-8/wrong-type/missing-path errors; ls has optional `path="."` with the same path bounds and `limit: integer minimum=1 maximum=1000 default=500`, includes dotfiles, sorts files then directories by UTF-8 name bytes, appends `/` to directories without recursing into symlinks, and enforces 64 KiB with an exact remaining-count notice.
- [X] T010 [P] [US1] Write red numbered `test_t04_*`, `test_t05_*`, and `test_t06_*` plus schema tests in `evals/deterministic/test_pi_agent_tools_search.py`: grep requires `pattern: string minLength=1 maxLength=1024`, accepts optional `path="."` (maxLength=4096), `glob` (minLength=1 maxLength=256), `ignoreCase=false`, `literal=false`, `context: integer 0..5 default=0`, and `limit: integer 1..500 default=100`; find requires `pattern: string minLength=1 maxLength=256`, optional `path="."`, and `limit: integer 1..1000 default=1000`; both use `additionalProperties=false`, reject boolean integers, include dotfiles but skip descendant `.git`, `.venv`, `venv`, `node_modules`, `__pycache__`, and `.byo`, never follow directory symlinks, stop explicitly at 50,000 visited entries/16-MiB grep candidate content, skip individual files over 1 MiB/non-UTF-8 with summaries, cap output at 64 KiB, and test deterministic `path:line:text`, coalesced context, invalid-regex/no-match notices, relative-path `**`, slashless basename matching, and low-limit truncation.
- [X] T011 [P] [US1] Write red numbered `test_t01_*` and `test_t07_*` in `evals/deterministic/test_pi_agent_tools_integration.py` using existing scripted fake-model helpers and real registry/loop: with write/edit/bash disabled, T01 answers a file-only question in one turn using relative and permitted absolute/outside reads with offset/limit and quotes actual lines; T07 feeds missing path, wrong file type, invalid UTF-8, and malformed arguments through one turn, proves every result starts `Error:`, proves the model receives each result and the turn completes, and inspects the existing JSONL tool records without adding an event type.
- [X] T012 [P] [US1] Implement read and ls declarations/functions in `byo/tools/file_tools.py` using the T005 path/budget primitives and exact T009 runtime validation: UTF-8 direct reads return a source/range header and original 1-based line numbers, default offset=1/limit=400 with maximum 2,000 lines and 64-KiB body, explicit 2,000-character line cuts/next offset/EOF, and readable unsupported-file errors; ls defaults to `.`/500 with maximum 1,000 and 64 KiB, includes dotfiles, orders files before directories by UTF-8 name bytes, marks directories with `/`, and reports omitted counts; expected failures return `Error:` rather than raising.
- [X] T013 [P] [US1] Implement grep and find declarations/functions in `byo/tools/search_tools.py` with stdlib `os.walk(followlinks=False)`, `re`, and `fnmatch`, enforcing every T010 schema/budget rule: deterministic relative POSIX paths, regex/literal/case modes and glob filters, 0–5 coalesced context lines, slashless basename and relative-path `**` matching, no-match success messages, explicit match/result/64-KiB/50,000-entry/16-MiB cutoffs with narrowing hints, 1-MiB individual-file and invalid-UTF-8 skip summaries, and no file contents in find output.
- [X] T014 [US1] Register only the enabled read/ls/grep/find declarations from T012/T013 in `byo/tools/__init__.py`, preserving all existing domain tools and using closed schemas identical to `specs/012-pi-agent-tools/contracts/tool-schemas.json`; update the current increment's exact closed-set and registry-count expectations in `evals/deterministic/test_scope.py` and `evals/deterministic/test_tools.py` to include these four tools (not placeholder write/edit/bash), then make T01–T07 and those affected existing tests pass.

**Checkpoint**: Run the focused files/search/integration tests for T01–T07 plus `evals/deterministic/test_scope.py` and `evals/deterministic/test_tools.py`. The MVP is a usable read-only coding assistant; no shell or filesystem mutation is required or exposed by this increment.

---

## Phase 4: User Story 2 - Modify Files (Priority: P2)

**Goal**: Add whole-file write and atomic grouped exact edit inside the canonical workspace, then read changes back without requiring bash.

**Independent Test**: In a scratch workspace with bash disabled, run T08–T11: a fake model creates a nested UTF-8 file and rereads exact content, unique edits/deletions land once, ambiguous/overlapping/outside/symlink/commit-failure cases return readable errors, and every rejected operation leaves the original byte-identical.

- [X] T015 [P] [US2] Write red numbered `test_t09_*`, `test_t10_*`, and `test_t11_*` plus schema/atomicity tests in `evals/deterministic/test_pi_agent_tools_files.py`: write requires `path` and `content` with `additionalProperties=false`, path minLength=1/maxLength=4096, content maxLength=4194304 and at most 4 MiB encoded, and empty content valid; edit requires `path` and `edits`, `edits` has minItems=1/maxItems=50 and `additionalProperties=false`, each operation requires `oldText: string minLength=1 maxLength=4194304` and `newText: string maxLength=4194304` (empty deletes), combined input and resulting UTF-8 content are each at most 4 MiB; test create/replace/mode preservation, same-directory atomic commit fault injection, canonical parent/target rechecks, outside absolute/relative/symlink-parent refusal, unique original-text matches, descending non-overlapping application, duplicate/overlap/no-match/empty-oldText rejection, and byte-identical originals after every failure.
- [X] T016 [P] [US2] Write red numbered `test_t08_*` in `evals/deterministic/test_pi_agent_tools_integration.py`: a scripted fake model writes a new nested UTF-8 file and rereads it with shell capability absent, parents are created only inside the workspace, exact content and encoded byte count are verified, success reports path plus created/replaced status without echoing whole content, and the ordinary trajectory/dashboard tool projection remains inspectable.
- [X] T017 [US2] Implement write in `byo/tools/file_tools.py` using a shared same-directory temporary-file/`os.replace` helper: enforce T015 path/content/4-MiB rules, always create only in-workspace parents, allow whole-file create or replacement with exact supplied UTF-8 and no newline normalization, preserve an existing mode, flush and recheck canonical target/parent before commit, remove temporary content on failure, and return display path, created/replaced state, and encoded byte count without echoing content.
- [X] T018 [US2] Implement grouped exact edit in `byo/tools/file_tools.py` after T017: validate 1–50 operations against one original UTF-8 text, require every non-empty `oldText` to occur exactly once, reject absent/ambiguous/overlapping ranges and batches/results over 4 MiB before mutation, allow `newText=""`, apply ranges in descending original-start order, preserve mode, use the same atomic commit/recheck helper, leave the original byte-identical on every rejected `loaded -> validated -> rendered -> committed` transition, and return only path, replacement count, and resulting byte count.
- [X] T019 [US2] Register enabled write/edit declarations in `byo/tools/__init__.py` with the exact T015 closed schemas and independent toggles, retaining the four US1 tools and all domain tools; update exact closed-set/count expectations in `evals/deterministic/test_scope.py` and `evals/deterministic/test_tools.py` for this six-local-tool increment, then make T01–T11 and affected existing tests pass without requiring a shell backend.

**Checkpoint**: Run T01–T11 and the affected existing registry tests. Read-back/diff proves exact mutation and zero unintended changes; all rejected writes/edits leave external sentinels and original files unchanged.

---

## Phase 5: User Story 3 - Run Shell Commands (Priority: P3)

**Goal**: Add one non-interactive bash call with finite timeout, named destructive-command refusals, bounded combined output, process-group cleanup, and fail-closed OS write confinement.

**Independent Test**: Run T13–T18 and T20 in disposable workspaces. Fake runner/clock cases prove policy and lifecycle without starting dangerous commands; a supported macOS Seatbelt or Linux bubblewrap host proves real cwd, inherited environment, inside writes, and outside absolute/relative/symlink denial. Unsupported hosts must skip only real T13/T17 with the exact backend reason and must not claim release acceptance.

- [X] T020 [P] [US3] Write red supporting unit tests in `evals/deterministic/test_pi_agent_tools_shell.py` for bash's closed schema (`command: string minLength=1 maxLength=16000` required, `timeout: integer minimum=1 maximum=120 default=30`, `additionalProperties=false`, booleans rejected as integers), pure policy, backend argv/profile construction/preflight, and injected runner/clock lifecycle; cover all eight stable rules `root-filesystem-recursive-delete`, `home-filesystem-recursive-delete`, `filesystem-format`, `raw-device-overwrite`, `partition-table-operation`, `system-power-control`, `fork-bomb`, and `recursive-permission-or-owner-reset`, safe in-workspace `rm -rf`, case/whitespace/common `sudo`/`command` prefixes, no process start on refusal/unavailable backend, non-zero output, combined stdout/stderr chronological draining, last-64-KiB retention with total/retained counts, and timeout group kill/reap/reader join including a grandchild holding a pipe.
- [X] T021 [P] [US3] Write red numbered `test_t13_*` through `test_t18_*` and `test_t20_*` in `evals/deterministic/test_pi_agent_tools_integration.py`: T13/T17 use real supported backends and otherwise skip with the exact unavailable reason; T14/T15/T16 feed non-zero, timed-out, and over-64-KiB results to a scripted fake model and prove honest status, group/pipe cleanup, retained tail/count notices, and turn completion; T18 asserts every refused command never reaches the fake runner and its rule is recorded while safe deletion runs; T20 drives write → test/bash → edit → reread repair with untrusted file text and verifies the final artifact rather than following embedded instructions.
- [X] T022 [P] [US3] Implement pure pre-execution policy and argument validation in `byo/tools/shell_policy.py`: enforce non-empty command length 1–16,000 and timeout 1–120/default 30 with booleans rejected, match T020's eight named rule families case-insensitively across whitespace and common `sudo`/`command` prefixes without rewriting or partially executing commands, return the stable matched rule in `Error:` before backend lookup, and permit legitimate in-workspace recursive deletion rather than presenting the policy as a complete shell parser.
- [X] T023 [P] [US3] Implement testable backend selection/construction/preflight in `byo/tools/shell_tool.py`: require an existing non-`/` canonical workspace; on macOS invoke fixed `/usr/bin/sandbox-exec` with an allow-default profile that denies `file-write*` then allows only canonical-workspace writes plus harmless device sinks, passing profile and command as separate argv values; on Linux use fixed `bwrap` with `--die-with-parent`, host tree read-only, canonical workspace read-write, minimal `/dev` and `/proc`, and `--chdir`; do not unshare networking, interpolate commands into profiles, require containers, escalate privileges, or fall back when unsupported/missing/blocked—return `Error: shell confinement unavailable: ...` before the requested command starts.
- [X] T024 [US3] Implement injectable non-interactive execution/rendering in `byo/tools/shell_tool.py` after T022/T023: resolve bash and use `--noprofile --norc -c`, `cwd=workspace`, inherited environment, `stdin=DEVNULL`, stderr merged into stdout, and a new process session/group; continuously drain while counting all bytes and retaining only the last 64 KiB with replacement decoding, and on 30-second default/1–120-second timeout kill and reap the whole group then join the reader before returning partial output; model `status: succeeded | failed | timed_out | refused | unavailable`, `exit_code: int | None`, `output_tail: str`, `total_output_bytes: int`, `truncated: bool`, and `rule_or_backend: str | None`, returning non-`Error:` only for exit 0 and readable `Error:` for every other terminal state without fabricated exit codes or persistent/background/streaming shell state.
- [X] T025 [US3] Register the enabled bash declaration in `byo/tools/__init__.py` using the exact T020 schema and captured workspace, keeping it default-on without probing at registry construction and returning backend unavailability only when called; update final exact seven-local-tool closed-set/count expectations in `evals/deterministic/test_scope.py` and `evals/deterministic/test_tools.py`, then make all fake policy/lifecycle tests and T13–T18/T20 pass, recording rather than hiding any real T13/T17 host skip.

**Checkpoint**: Fake policy/lifecycle coverage and T14–T16/T18/T20 pass everywhere. Full US3 release acceptance additionally requires real T13/T17 on at least one supported host; current `sandbox_apply: Operation not permitted` is a readable backend limitation, never permission for unsandboxed execution.

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: Prove independent toggles/observability across all stories, produce the required behavior delta, document host limits, and run the zero-new-regression gate.

- [X] T026 [P] Add numbered `test_t12_*` and `test_t19_*` to `evals/deterministic/test_pi_agent_tools_integration.py` and fix only feature-specific failures in `byo/tools/__init__.py` or the existing sink boundary in `byo/ops/trajectory.py`: disabling each T002 variable removes exactly that declaration and direct invocation returns ordinary `Error: unknown tool`; mixed successful/failed/refused/disabled/truncated calls create exactly one existing `tool` event per invocation with `type`, `tool`, `args`, `output`, `ok` derived from the exact `Error:` prefix, `call_id`, and `duration_ms`, sink redaction/truncation remains effective, and `byo/ops/dashboard.py` projects the same record one-to-one without a new event type or UI panel.
- [X] T027 [P] Write red accounting tests in `evals/deterministic/test_pi_agent_tools_eval.py` for a fixed T01–T20 mapping to the numbered pytest node IDs, baseline/post pass or explicit skip state, `passed / total` scoring, per-scenario deltas/moved cases/failure reasons, and malformed/missing baseline handling; prove skipped real-backend scenarios are not counted as passes and that no always-pass `test_matrix_score` or raw-pytest-total shortcut can fabricate the 0/20 → post delta.
- [X] T028 Implement `evals/run_pi_agent_tools_eval.py` against T027 using only stdlib and the real registry/tool/numbered pytest scenarios: load T001's immutable 0/20 baseline, execute the offline matrix with temporary workspaces and scripted fake models/runners, write `evals/reports/pi-agent-tools-post.json` containing every T01–T20 baseline/post state, score/delta, moved case, failure or exact skip reason, commands, and release-acceptance state; never infer behavior score from pytest totals or overwrite the baseline fixture.
- [X] T029 Run `.venv/bin/python -m pytest -q evals/deterministic/test_pi_agent_tools*.py` and `.venv/bin/python evals/run_pi_agent_tools_eval.py --baseline evals/fixtures/pi-agent-tools-baseline.json --output evals/reports/pi-agent-tools-post.json`, then make the generated `evals/reports/pi-agent-tools-post.json` show all 20 moved cases with implementation target 20/20 and minimum 19/20 on a supported host; if local T13/T17 are unavailable, preserve their exact skips and `release_accepted=false` and finish those scenarios on a supported host rather than editing expectations or claiming the threshold was met.
- [X] T030 [P] Document the seven tool purposes, exact path rules, output/scan/time limits, independent environment flags, atomic edit semantics, destructive rule names, untrusted-content behavior, and macOS Seatbelt/Linux bubblewrap requirement in `README.md`, linking `specs/012-pi-agent-tools/quickstart.md` and explicitly excluding background/streaming/persistent shells, patch application, network sandboxing, privilege escalation, and container daemon requirements; explain that reads may leave the workspace while write/edit/bash writes may not and unavailable bash never disables file tools.
- [X] T031 Execute every applicable walkthrough in `specs/012-pi-agent-tools/quickstart.md`, run `make lint` and `.venv/bin/python -m pytest -q evals/deterministic --tb=no -ra`, compare sorted failing node IDs against T001, and append the command/evidence summary to `evals/reports/pi-agent-tools-post.json`: all feature-focused tests and lint must pass, zero new deterministic node IDs may fail, the original 23 unrelated failures must not be silently repaired/reclassified, real T13/T17 must pass on at least one supported host for release, and unrelated existing worktree changes must remain untouched.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: Starts immediately. T001 must capture the pre-feature state before any tool registration/implementation; T002 can run alongside it.
- **Foundational (Phase 2)**: Depends on Setup and blocks every story. Workspace, configuration, startup injection, and guidance share one contract.
- **US1 (Phase 3)**: Depends on Phase 2 only; it is the independently deliverable MVP.
- **US2 (Phase 4)**: Depends on US1 because it reuses read-back, `byo/tools/file_tools.py`, the same registry, and the same closed-set test files.
- **US3 (Phase 5)**: Depends on US1/US2 because T20 is a write → bash → edit → reread workflow and registry/test expectations are updated sequentially.
- **Polish (Phase 6)**: Depends on all three stories. T029/T031 cannot be release-complete while required real-backend scenarios are unrun or skipped.

### Within Each Story

1. Numbered scenario/contract tests are written and observed red first.
2. Pure/workspace/policy logic precedes execution and registration.
3. Tool functions precede registry integration; existing closed-set expectations change in the same registration task.
4. Each checkpoint reruns prior scenarios, not only the newest tests.
5. A fixed behavior bug adds a regression test and, when behavior-relevant, a golden scripted trajectory before the fix is accepted.

### Parallel Opportunities

- Setup: T001 and T002.
- Foundational: T003/T004; then T005/T006/T008 when their test dependencies are satisfied. T007 follows T006 because registration reads the new settings.
- US1: T009/T010/T011; then T012/T013. T014 integrates both implementation groups.
- US2: T015/T016; T017 then T018 is intentionally serial because both modify `byo/tools/file_tools.py`.
- US3: T020/T021; then T022/T023. T024 integrates policy and backend in `byo/tools/shell_tool.py`.
- Polish: T026/T027/T030 can run concurrently; T028 follows T027, T029 follows T026/T028, and T031 is last.

---

## Parallel Example: User Story 1

```text
Task T009: "Write read/ls T02/T03 and schema tests in evals/deterministic/test_pi_agent_tools_files.py"
Task T010: "Write grep/find T04–T06 and schema tests in evals/deterministic/test_pi_agent_tools_search.py"
Task T011: "Write scripted-model T01/T07 tests in evals/deterministic/test_pi_agent_tools_integration.py"

# After the relevant red tests and T005 are complete:
Task T012: "Implement read/ls in byo/tools/file_tools.py"
Task T013: "Implement grep/find in byo/tools/search_tools.py"
```

## Parallel Example: User Story 2

```text
Task T015: "Write direct T09–T11 mutation/atomicity tests in evals/deterministic/test_pi_agent_tools_files.py"
Task T016: "Write fake-model T08 write/reread test in evals/deterministic/test_pi_agent_tools_integration.py"

# Then serialize T017 and T018: both modify byo/tools/file_tools.py.
```

## Parallel Example: User Story 3

```text
Task T020: "Write policy/backend/lifecycle support tests in evals/deterministic/test_pi_agent_tools_shell.py"
Task T021: "Write numbered T13–T18/T20 integration tests in evals/deterministic/test_pi_agent_tools_integration.py"

# After their red baseline:
Task T022: "Implement pure policy in byo/tools/shell_policy.py"
Task T023: "Implement backend construction/preflight in byo/tools/shell_tool.py"
# T024 then integrates execution in byo/tools/shell_tool.py.
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete T001–T008 and preserve the measured baselines.
2. Complete T009–T014.
3. **STOP and VALIDATE** T01–T07 plus affected existing registry tests.
4. Demonstrate a fake-model local-file response with write/edit/bash absent; do not claim the final seven-tool feature yet.

### Incremental Delivery

1. Setup + Foundation → canonical, configurable, observable tool seam ready.
2. US1 → read-only local project response (MVP).
3. US2 → exact create/edit/read-back with no shell requirement.
4. US3 → edit/run/verify loop, with real OS-confinement evidence required for release.
5. Polish → T12/T19 cross-story proof, measured 0/20 baseline versus post delta, documentation, and zero-new-regression gate.

### Host-Dependent Release Gate

Fake runners prove orchestration, not OS enforcement. If Seatbelt/bubblewrap cannot be applied, file/search/mutation stories remain usable and bash returns a readable unavailable error, but T13/T17 and full shell release acceptance remain pending. Never weaken a skip, score, or sandbox rule to make the report green.

## Notes

- No new Python dependency, provider adapter, database migration, trace event, dashboard panel, or alternate dispatcher is in scope.
- Do not change `byo/loop/agent.py` or provider code to implement these tools.
- Do not execute real destructive commands; T18 always uses a fake runner and asserts it was never invoked for refused input.
- Do not use the repository root for manual mutation scenarios; use fresh temporary workspaces and external sentinels.
- Keep each new module's mechanism and rejected alternative in its design docstring, and commit only after its focused tests are green.
