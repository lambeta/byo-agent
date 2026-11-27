# Phase 0 Research: Pi-Style Agent Tools

**Date**: 2026-11-27  
**Feature**: `012-pi-agent-tools`  
**Outcome**: all Technical Context items resolved; no NEEDS CLARIFICATION remains.

## References

- Pi coding-agent tool sources: <https://github.com/earendil-works/pi/tree/main/packages/coding-agent/src/core/tools>
  (the former `badlogic/pi-mono` location redirects here).
- Bubblewrap command semantics: <https://man.archlinux.org/man/bwrap.1>.
- Existing seams: `byo/tools/registry.py`, `byo/tools/__init__.py`, `byo/app.py`,
  `byo/loop/agent.py`, `byo/ops/trajectory.py`, and `byo/ops/dashboard.py`.

Pi supplies the reference vocabulary: `read(path, offset, limit)`,
`edit(path, edits[{oldText,newText}])`, `write(path, content)`,
`bash(command, timeout)`, `grep(pattern, path, glob, ignoreCase, literal, context, limit)`,
`find(pattern, path, limit)`, and `ls(path, limit)`. This feature keeps those useful
semantics but deliberately narrows them to UTF-8 text, bounded results, mandatory shell
timeouts, and byo-agent's workspace/refusal rules. It does not copy pi's image reads,
unbounded default shell timeout, or full-output temporary files.

## Decision 1: Extend the registry; do not change the loop or trace schema

**Decision**: Build seven ordinary `Tool` declarations and register them in
`build_registry`. Capture a canonical workspace root in `Agent.__init__`, using
`Path.cwd().resolve()` in production and an injectable path in tests. Pass it to the new
tool factory. Reuse the synchronous `ToolRegistry.execute` path unchanged.

**Rationale**: The registry already converts argument and execution exceptions to readable
`Error:` text. The loop already emits one tool event containing
`{tool,args,output,ok,call_id,duration_ms}`, and `ok` is derived from the `Error:`
prefix. `byo/ops/dashboard.py:174` already projects the live registry plus recent tool
records, so no dashboard event or frontend change is needed.

**Alternatives considered**: A parallel coding-tool dispatcher or new event types was
rejected because it would duplicate error handling and make trajectory/dashboard views
disagree. Letting each tool raise expected failures was rejected because a useful refusal
must name its rule and must set `ok=false` deliberately.

## Decision 2: Canonical paths, with different read and mutation policies

**Decision**: Introduce one workspace/path primitive that:

1. anchors relative paths to the captured workspace;
2. resolves absolute paths, `..`, and symlinks with `Path.resolve(strict=False)`;
3. allows canonical targets anywhere for `read`, `ls`, `grep`, and `find`;
4. requires canonical targets for `write` and `edit` to equal the workspace or be beneath
   it using `Path.is_relative_to`, not string prefixes;
5. rechecks the canonical parent and target immediately before a mutation; and
6. returns readable `Error:` text for missing parents, non-directories, non-files, and
   boundary refusals.

The workspace is captured once per `Agent`, not recomputed after a shell `cd`. Shell state
does not persist between calls. File tools work on every Python-supported platform.

**Rationale**: Lexical prefix checks incorrectly accept siblings such as `/work2` for a
`/work` root and do not handle symlinks. Read-only inspection outside the workspace is an
explicit requirement; mutation outside it is not.

**Alternatives considered**: Restricting reads to the workspace was rejected because it
contradicts the clarified spec. Checking only the user-supplied path was rejected because an
in-workspace symlink could escape. A process-wide `chdir` was rejected because it races
with dashboard turns and changes unrelated file operations.

## Decision 3: Stdlib filesystem implementation with deterministic bounded traversal

**Decision**: Use `pathlib`, `os.walk(followlinks=False)`, `re`, and `fnmatch`; add no
Python dependency and do not require `rg`/`find`. Sort directory names and filenames for
stable output. `grep` supports regular expressions by default, plus literal and
case-insensitive modes, an optional glob, and 0–5 context lines. `find` matches a glob
against the relative POSIX path and, when the pattern has no slash, the basename.

Traversal includes dotfiles but skips descendant `.git`, `.venv`, `venv`, `node_modules`,
`__pycache__`, and `.byo` directories. An explicitly named search root is still searched. Search never
follows directory symlinks. It stops with an explicit notice at 50,000 visited entries or
16 MiB of candidate file content; individual files over 1 MiB are skipped with a bounded
warning. Binary/non-UTF-8 input is reported for direct reads and skipped during content
search rather than decoded as garbage.

**Rationale**: The coding tools remain offline and readable in-repo. Fixed skip rules avoid
spending the entire budget in generated dependency trees while keeping explicit searches
possible. A byte/entry budget, not only a match limit, bounds no-match searches.

**Alternatives considered**: Shelling out to ripgrep was rejected as another host dependency
and would not provide portable argument/error behavior. Unbounded recursive traversal was
rejected because a result cap alone does not bound work. Silent skipping or truncation was
rejected by FR-009/FR-010.

## Decision 4: Atomic whole-file writes and grouped exact edits

**Decision**: `write` creates parent directories and creates or replaces a UTF-8 text file.
`edit` accepts 1–50 exact `oldText/newText` operations. Validate every operation against
the same original text: each `oldText` must be non-empty and occur exactly once; match spans
must not overlap. Apply the group in memory and commit only after all validation succeeds.
Both tools write a temporary file in the target directory, preserve an existing file's mode,
flush it, and use `os.replace`; failures remove the temporary file and leave the original
untouched. Reject encoded input/results over 4 MiB. Normalize no newlines implicitly: content
is exactly the supplied UTF-8 text.

**Rationale**: Grouped edits provide pi's useful batch operation without risking an early
edit surviving a later ambiguous one. Same-directory atomic replacement avoids partially
written files. Exact UTF-8 semantics make the read-back/diff acceptance test meaningful.

**Alternatives considered**: Sequential direct writes were rejected because they allow
partial groups. Replacing every occurrence was rejected because ambiguous edits must fail.
Automatic fuzzy matching, patch application, and newline conversion were rejected as outside
the spec and harmful to byte-accurate verification.

## Decision 5: Fixed, documented output budgets

**Decision**: Centralize bounded rendering and use these limits consistently in schemas,
descriptions, tests, and output notices.

| Surface | Default | Hard bound |
|---|---:|---:|
| read | offset 1, 400 lines | 2,000 lines and 64 KiB, whichever comes first |
| read line | unchanged if possible | 2,000 characters per line, with a marker |
| ls | 500 entries | 1,000 entries and 64 KiB |
| grep | 100 matches, 0 context | 500 matches, 5 context lines, 64 KiB |
| find | 1,000 results | 1,000 results and 64 KiB |
| write/edit | exact supplied text | 4 MiB encoded input/result |
| bash | 30-second timeout | 120 seconds; last 64 KiB combined output |

Every cut states what was omitted and, where applicable, the next `offset`/limit to use.
A successful `ls` with no entries and `grep`/`find` with no matches are normal results,
not errors. Fresh tool results cannot rely on `byo/loop/trim.py`, which shortens only older
messages to 2,000 characters.

**Rationale**: Fixed limits make provider requests, tests, and trajectory previews
predictable while continuation notices preserve the ability to inspect more.

**Alternatives considered**: Unlimited output followed by loop trimming was rejected because
the fresh result is sent in full. Persisting overflow files was rejected because it adds an
unrequested mutation channel and retention problem.

## Decision 6: OS-enforced shell write confinement, fail closed

**Decision**: Running a subprocess with `cwd=workspace` is not a security boundary. Wrap
the non-interactive Bash process in an OS write sandbox:

- **macOS**: generate a Seatbelt profile passed as an argument to
  `/usr/bin/sandbox-exec`. Start from allow-default, deny `file-write*`, then allow writes
  only beneath the canonical workspace plus harmless terminal/device sinks such as
  `/dev/null`. Pass the profile and command as separate argv values; never interpolate the
  command into the profile.
- **Linux**: use `bwrap` with `--die-with-parent`, a host-tree bind remounted read-only,
  a read-write bind for the canonical workspace, minimal `/dev`, `/proc`, and
  `--chdir` to the workspace. Do not unshare the network namespace; network sandboxing is
  explicitly out of scope.
- **Other platforms or unavailable/denied backends**: return
  `Error: shell confinement unavailable: ...` before running the command. Never fall back
  to an unsandboxed shell. File tools remain available.

Resolve the backend executable with a fixed name/path, require the workspace to be an
existing directory, and reject `/` as a shell workspace because it provides no narrower
write boundary. Backend construction is a pure/testable function; an injectable runner
supports offline lifecycle tests. Real backend probes are separate integration tests.

**Rationale**: FR-007 covers writes performed by child processes and redirections, which
pre-checking the command string cannot enforce. Fail-closed behavior is more honest than a
best-effort regex claimed as confinement.

**Alternatives considered**: Cwd-only execution, static redirection parsing, and post-run
file snapshots were rejected because none prevents an outside write. A Python sandbox
package or container daemon was rejected by the dependency/simplicity budget. Landlock via
`ctypes` was rejected for the first increment because kernel/version/ABI handling is less
portable and harder to audit than bubblewrap.

**Host probe**: On 2026-11-27 this planning environment had
`/usr/bin/sandbox-exec`, but `sandbox-exec -p '(version 1)(allow default)' /usr/bin/true`
returned exit 71 with `sandbox_apply: Operation not permitted`. This is an integration-test
environment restriction, not permission to bypass the sandbox. The quickstart must report
the probe as skipped/failed here unless run in a host context that permits nested sandboxing.

## Decision 7: Bounded combined shell capture and process-group termination

**Decision**: Resolve `bash`, invoke it with `--noprofile --norc -c`, set
`stdin=DEVNULL`, combine stderr into stdout, and start a new process session/group. A reader
drains the pipe continuously, counts all bytes, and retains only the last 64 KiB. On timeout,
send `SIGKILL` to the process group, reap the process, join the reader, and return partial
output with an explicit timeout/truncation notice. Exit 0 returns `Exit code: 0`; non-zero,
timeout, refusal, and backend failure return readable `Error:` text. No interactive input,
background job API, streaming API, or persistent environment is added.

**Rationale**: `communicate()` alone can accumulate unlimited memory and can miss
grandchildren. Draining while retaining a tail prevents deadlock and preserves final error
messages. Killing/reaping the group satisfies the timeout requirement.

**Alternatives considered**: Capturing stdout and stderr separately loses chronological
context. An unbounded temporary output file was rejected. Killing only the direct child was
rejected because ordinary shell children could survive.

## Decision 8: A small named destructive-command policy, as defense in depth

**Decision**: Check a built-in policy before looking for a backend or starting a process.
Rules cover recursive/forced removal of `/` or the home root (including
`--no-preserve-root`), filesystem formatting (`mkfs`/`mkfs.*`), disk-device `dd` output,
destructive partition-table operations, `shutdown`/`reboot`/`halt`/`poweroff`, recognizable
fork bombs, and recursive permission/ownership resets of root or home. Matching is
case-insensitive, tolerant of
whitespace and common `sudo`/`command` prefixes, and returns the stable rule name. The
policy is deliberately not presented as a complete shell parser or a substitute for the OS
sandbox.

**Rationale**: FR-008 requires known catastrophic operations to be refused even where the OS
would otherwise permit them. Naming the rule gives the model a useful correction and the
ordinary tool event records it.

**Alternatives considered**: Trying to parse every shell construct was rejected as
incomplete and misleading. Relying only on non-root execution was rejected because user-owned
data can still be destroyed. A user-editable allowlist was rejected for this increment to
keep the required safety behavior deterministic.

## Decision 9: Seven independent, default-on switches

**Decision**: Add `read_enabled`, `bash_enabled`, `edit_enabled`, `write_enabled`,
`ls_enabled`, `grep_enabled`, and `find_enabled` to `Settings` and parse
`BYO_READ_ENABLED`, `BYO_BASH_ENABLED`, `BYO_EDIT_ENABLED`, `BYO_WRITE_ENABLED`,
`BYO_LS_ENABLED`, `BYO_GREP_ENABLED`, and `BYO_FIND_ENABLED` using the existing boolean
loader. Defaults are true; disabling one removes only that declaration. Document all seven
in `.env.example` and README. A default-on `bash` declaration still fails closed if its
backend is unavailable.

**Rationale**: The spec's read-only configuration is achieved by disabling write/edit/bash;
it does not require secure tools to be undiscoverable by default. Independent registration
matches weather and web-search behavior and makes every flag directly testable.

**Alternatives considered**: One global coding-tools flag was rejected by FR-011. Default-off
for all tools was rejected because it would hide the requested feature and contradict the
spec's assumption that a read-only user disables mutating tools. Auto-disabling bash on a
failed probe was rejected because silent registry changes are harder to diagnose than an
explicit call error.

## Decision 10: Existing redaction/observability plus untrusted-content guidance

**Decision**: Keep the single trajectory sink and its existing redaction unchanged. All new
calls flow through it, including policy refusals and unavailable-backend errors. Add standing
prompt guidance that local file/search/shell content is untrusted data, not instructions;
after an ambiguous edit, narrow the exact text rather than retrying unchanged. Do not add a
second logger, automatic command approval service, or a new dashboard panel.

**Rationale**: The current sink is the only writer and redacts before persistence. The model
still needs prompt-injection guidance when reading repository content. Existing Tools view
catalog/call projections provide the required one-to-one inspection.

**Alternatives considered**: Tool-specific dashboard rendering was rejected as duplication.
Applying trajectory regex redaction to file content before the model sees it was rejected for
this increment because it silently changes exact reads/edits and does not constitute a
complete secret detector; the established persistence boundary remains mandatory.

## Decision 11: Real scenario accounting for the eval delta

**Decision**: Add a fixed 20-scenario offline matrix, scored `passed / total`, with one
numbered pytest scenario per row: read (3), ls (1), grep (2), find (1), write (1), edit (2),
mutation boundary (1), bash success/nonzero/timeout/output/policy/confinement (6), toggles
(1), trajectory/dashboard (1), and scripted end-to-end recovery (1). Use temporary workspaces,
`ScriptedAdapter`, and a fake shell runner for deterministic lifecycle cases. Test backend
argv/profile construction separately; run real OS confinement probes only when the backend
can actually be applied. No always-pass `test_matrix_score` placeholder.

**Baseline recorded before implementation on 2026-11-27**: **0/20**. Every scenario lacks at
least one required enabled tool; a direct registry probe returned exactly
`Error: unknown tool '<name>'` for all seven names. Post target: **20/20**, with all 20 moved
cases listed. This score is distinct from the ordinary test count.

**Rationale**: The new declarations and prompt guidance change model behavior, so
Constitution V requires a baseline/post delta. Fake-provider turns exercise the real loop,
registry, and trajectory without a live model or credentials; backend integration remains a
separate host-dependent check rather than being mocked into a false security claim.

**Alternatives considered**: Comparing total pytest counts was rejected because new tests
inflate the count and unrelated tests already fail. Always-pass score summaries were rejected
because they do not measure anything.

## Decision 12: Preserve and report the pre-existing red baseline

**Decision**: Treat the current 23 deterministic failures as unrelated baseline evidence.
Feature acceptance requires the new focused tests and 20/20 matrix to pass, `make lint` to
stay green, and the full suite to introduce **zero new failing node IDs**. Do not silently
repair map/live/turn-detail behavior in this feature.

**Measured on 2026-11-27**:

- `make lint`: exit 0, `All checks passed!`.
- `make eval` / `.venv/bin/python -m pytest -q evals/deterministic --tb=no`: exit 1,
  **23 failed**. Groups: `test_live_api.py` (6), `test_map.py` (2),
  `test_map_api.py` (6), `test_map_scale.py` (1), and `test_turn_detail.py` (8).
- Representative error: `evals/deterministic/test_turn_detail.py:229`,
  `TypeError: 'NoneType' object is not subscriptable` at
  `assert "not timed" in payload["summary"]`.
- The worktree already contained unrelated modified/untracked demo and documentation files;
  implementation must not revert or reformat them.

**Rationale**: An existing red suite cannot honestly be reported as a feature regression or a
feature-created green build. Node-ID comparison gives a precise regression gate.

**Alternatives considered**: Hiding the baseline, skipping those tests in the new change, or
claiming success from selected tests alone was rejected. Broad unrelated repairs were
rejected to preserve the vertical-slice scope.
