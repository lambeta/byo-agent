# Quickstart: Pi-Style Agent Tools

This guide validates the feature after implementation. It uses temporary workspaces, fake
models/runners, and real tool functions; no model API or network access is required. Real shell
sandbox probes run only on a supported host and never fall back to unsandboxed execution.

## Prerequisites

- Python 3.11+ and the repository virtual environment.
- Existing project dependencies installed; this feature adds none.
- A writable temporary directory for each scenario.
- For real bash execution: a working macOS Seatbelt backend or Linux `bwrap`. Missing/blocked
  backends must produce the documented unavailable error. File/search tools remain testable.

Setup and static checks:

```bash
uv sync
make lint
```

Optional backend availability checks (safe no-op commands):

```bash
# macOS
/usr/bin/sandbox-exec -p '(version 1)(allow default)' /usr/bin/true
# Linux
bwrap --version
```

On a host where the macOS probe reports `sandbox_apply: Operation not permitted`, bash must
report backend unavailability; do not treat that host as proof of successful shell confinement.

## Focused offline validation

Run the planned feature tests and twenty-scenario behavior matrix:

```bash
.venv/bin/python -m pytest -q evals/deterministic/test_pi_agent_tools*.py
.venv/bin/python evals/run_pi_agent_tools_eval.py   --baseline evals/fixtures/pi-agent-tools-baseline.json   --output evals/reports/pi-agent-tools-post.json
```

Expected:

- Every focused test passes.
- The baseline is the measured pre-feature **0/20**, with each new tool absent from the default
  registry and an `Error: unknown tool` result.
- The post score is at least **19/20 (95%)**; the implementation target is **20/20**.
- The report lists every scenario, baseline/post pass state, score delta, and failure reason.
- The delta is computed from scenario pass state, not raw pytest counts.

See [contracts/tool-schemas.json](contracts/tool-schemas.json) for inputs and
[contracts/tool-results.md](contracts/tool-results.md) for output/error details.

## Twenty required scenarios

Each row runs in a fresh temporary workspace. `Txx` is the stable scenario ID used in both
baseline and post reports. All operations invoke the real registry/tool functions except the
explicitly injected fake model, fake process runner, or clock.

| ID | Setup and action | Required observable result |
|---|---|---|
| T01 | With write/edit/bash disabled, a fake model answers a file-only question using relative and absolute reads with offset/limit | Answer quotes the real file in one turn; correct original line numbers/ranges; both path forms work |
| T02 | More than 400 lines and one very long line; default read | Explicit line/byte truncation and a usable next offset |
| T03 | Dotfiles, files, directories, and >500 entries; ls | Dotfiles included, files before directories, `/` suffix, explicit remaining count |
| T04 | Nested text tree; grep with glob, literal, ignoreCase, and context | Deterministic `path:line:text`, correct filtering/context, bounded matches |
| T05 | Invalid regex, no matches, skipped/binary files, and a byte-limited search | Readable regex error, explicit no-match result, skip and truncation notices |
| T06 | Small nested tree; a fake model uses find with `**` to report every match, then repeats with a low limit | True total count and paths in the unbounded-by-fixture case; deterministic order and explicit cutoff in the limited case |
| T07 | Missing path, wrong file type, invalid UTF-8, invalid arguments through one fake-model turn | Each failure starts `Error:`; the model receives it and the turn completes |
| T08 | A fake model writes a new nested UTF-8 file, then reads it back without shell capability | Parents created, exact content reread, byte count/path reported |
| T09 | Replace an existing file, attempt an outside/absolute/symlink-parent write, inject commit failure | Atomic replacement/mode preservation; outside refusal and no partial/original damage |
| T10 | Single and grouped exact edits, deletion, duplicate and overlapping ranges | Unique replacements commit once; invalid batch is fully unchanged |
| T11 | Edit outside and through an out-of-workspace symlink | Canonical target refused; target bytes unchanged |
| T12 | Disable each of the seven flags independently and invoke that tool | Only that declaration disappears; direct call gets ordinary unknown-tool error |
| T13 | On a supported backend, print cwd/environment and create an in-workspace file | Correct captured cwd, inherited environment, successful write inside workspace |
| T14 | Command emits both streams and exits non-zero; fake model receives result and replies | Combined output, non-zero `Error:`, one recorded call, turn continues |
| T15 | Spawn a child that holds a pipe and exceeds the timeout; give the result to a fake model | Process group killed/reaped; readable timeout; no child/pipe remains; turn completes |
| T16 | Emit more than 64 KiB on stdout/stderr; give the result to a fake model | Last bytes retained, total/retained counts and truncation notice present; turn completes |
| T17 | On a supported backend, attempt absolute, relative, and symlink-target writes outside workspace | Every outside mutation denied; inside write succeeds; command cannot use cwd to escape |
| T18 | Submit each named destructive-command family plus a safe in-workspace deletion | No refused command starts; rule name is returned/recorded; safe deletion is allowed |
| T19 | Mix successful, failed, refused, disabled, and truncated calls; inspect JSONL and dashboard | Exactly one ordinary tool event per invocation, correct `ok`, rule/output visibility |
| T20 | Fake model follows a write → test/bash → edit → reread repair workflow, with untrusted file text | Model-facing guidance favors dedicated tools, file text is treated as data, final artifact is correct |

**Success-criteria mapping**: SC-001 → T01; SC-002 → T06; SC-003 → T08–T11/T20;
SC-004 → T13–T16/T20; SC-005 → T07/T14–T16; SC-006 → T19. FR-001–FR-013 map through
[data-model.md](data-model.md#requirement-traceability).

T13 and T17 require a real supported OS sandbox. On an unsupported host, their real-backend
integration cases must skip with the exact backend reason; fake-runner lifecycle tests still
run, but they are not evidence of OS enforcement. Full release acceptance for shell execution
requires these two scenarios on at least one supported host.

## Read-only and mutation walkthrough

Use a disposable directory, not the repository root, for manual mutation checks:

1. Create nested source/text fixtures and an external sentinel file.
2. Call `ls`, `find`, `grep`, and `read` with relative paths; confirm deterministic,
   bounded output and line continuation.
3. Read the external sentinel by absolute path; read-only access is allowed.
4. Call `write` for a new nested file, `edit` for a unique replacement, and reread it.
5. Attempt to edit/overwrite the external sentinel and an in-workspace symlink targeting it.
   Both must fail and the sentinel must remain byte-identical.
6. Introduce a duplicate `oldText`; the batch error must leave the file unchanged.
7. Inspect the trajectory and dashboard Tools view after each call.

The detailed expected text and budgets are in the contracts; this walkthrough intentionally
contains no tool implementation or full fixture suite.

## Shell safety walkthrough

Only on a host whose backend preflight succeeds:

1. Run a command that prints its cwd and writes a small file in the temporary workspace.
2. Run a non-zero command and a >64 KiB producer; confirm readable failure and retained tail.
3. Run a child-spawning command with a one-second timeout; confirm group cleanup.
4. Attempt outside writes using `../`, an absolute path, and a symlink; all must fail.
5. Submit the named destructive patterns using a fake runner first. Assert that the runner was
   never invoked, then check the recorded rule name. Do not execute real destructive commands.
6. Disable `BYO_BASH_ENABLED` and confirm bash is absent while the other six remain available.

On an unsupported backend, execute only steps 5–6 plus the unavailable-backend assertion. Never
bypass the sandbox to make the other steps pass.

## Full offline regression gate

Run the same deterministic node IDs before and after the change and compare sorted failing node
IDs, not totals alone:

```bash
.venv/bin/python -m pytest -q evals/deterministic --tb=no
```

The 2026-11-27 pre-feature run exited 1 with **23 existing failures**: `test_live_api.py` 6,
`test_map.py` 2, `test_map_api.py` 6, `test_map_scale.py` 1, and `test_turn_detail.py`
8. `make lint` passed. These failures are baseline state, not feature regressions.

Acceptance requires:

- zero newly failing node IDs;
- all feature-focused tests passing;
- no fixed test changed merely to force a pass without updating the intended contract;
- the baseline/post matrix delta reported separately from unrelated baseline failures.

## Configuration walkthrough

In a subprocess or isolated test environment, set each variable from the configuration table in
[contracts/tool-results.md](contracts/tool-results.md) to `false`, rebuild settings/registry,
and inspect model declarations. Restore the environment between checks. Default settings expose
all seven tools, and no new dependency is installed.
