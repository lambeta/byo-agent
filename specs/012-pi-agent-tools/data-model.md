# Data Model: Pi-Style Agent Tools

## Overview

This feature adds no database table and no trajectory schema version. Its durable state is
the user-requested filesystem mutation plus the existing JSONL tool event. All other models
below are in-memory values used to validate, execute, and render one call.

## WorkspaceRoot

| Field | Type | Rule |
|---|---|---|
| requested | `Path` | Directory supplied by the application/test, or process cwd |
| canonical | `Path` | Absolute, symlink-resolved, captured once per `Agent` |
| shell_eligible | `bool` | Existing directory and not the filesystem root |

**Invariants**

- A later shell `cd` never changes this value.
- Relative tool paths resolve against `canonical`.
- Read-only calls may leave it; write/edit/bash mutations may not.
- An unavailable shell backend does not invalidate file-only use of the workspace.

## ResolvedPath

| Field | Type | Rule |
|---|---|---|
| supplied | `str` | Original model argument, used in diagnostics |
| absolute | `Path` | Workspace-anchored if relative |
| canonical | `Path` | `resolve(strict=False)`; includes symlink targets |
| purpose | `read | mutate` | Selects the boundary policy |
| within_workspace | `bool` | Canonical path equality/`is_relative_to`, never string prefix |

**Validation**

- `purpose=mutate` requires `within_workspace=True`.
- Read targets must exist and have the required file/directory type.
- Write targets require a canonical parent inside the workspace; created parents are also
  inside it.
- Edit targets must be existing regular UTF-8 text files.
- Recheck the target and parent immediately before committing a mutation.

## ToolToggleSet

Seven independent booleans, all defaulting to true:
`read_enabled`, `bash_enabled`, `edit_enabled`, `write_enabled`, `ls_enabled`,
`grep_enabled`, and `find_enabled`.

Each flag controls exactly one registry declaration. It does not disable another tool or
change the working directory. Environment names are specified in
[contracts/tool-results.md](contracts/tool-results.md).

## ToolDeclaration

Reuses the existing `Tool` shape:

| Field | Type | Rule |
|---|---|---|
| name | `str` | One of read/bash/edit/write/ls/grep/find |
| description | `str` | States purpose, important bounds, and safe-use guidance |
| input_schema | `dict` | Closed JSON object schema; see contracts/tool-schemas.json |
| fn | `Callable[..., str]` | Returns a model-readable result; expected failures start Error: |

The closed registry gains only these seven optional declarations. It retains all existing
domain tools and their behavior.

## OutputBudget

| Field | Type | Rule |
|---|---|---|
| requested_limit | `int` | Validated per tool schema; booleans are not integers |
| unit | `lines | matches | entries | results | bytes` | Named in truncation notices |
| returned_count | `int` | Count before byte-budget truncation |
| omitted_count | `int | None` | Included when known |
| total_bytes | `int | None` | Shell/search accounting |
| truncated | `bool` | True for line, item, byte, entry, or scan-budget cuts |
| continuation | `str | None` | Next read offset or a concrete narrower-search suggestion |

**Invariant**: no truncation is silent. Empty success and truncated success are distinct from
an `Error:` result.

## EditOperation

| Field | Type | Rule |
|---|---|---|
| oldText | `str` | Non-empty; exactly one occurrence in the original text |
| newText | `str` | May be empty for deletion |
| match_start | `int` | Character offset in the original, derived internally |
| match_end | `int` | Exclusive character offset, derived internally |

An `EditBatch` contains 1–50 operations plus the original/result text and target mode.

**State transitions**

`loaded -> validated -> rendered -> committed`

- `loaded -> rejected`: unreadable/non-text/outside target.
- `validated -> rejected`: absent, ambiguous, overlapping, or oversized operation.
- `rendered -> rejected`: target changed/recheck failed or temporary write failed.
- Every rejected state leaves the original file byte-identical.
- Only `committed` changes the file, via same-directory `os.replace`.

## WriteRequest

| Field | Type | Rule |
|---|---|---|
| target | `ResolvedPath` | `purpose=mutate` |
| content | `str` | UTF-8, at most 4 MiB encoded; empty is valid |
| create_parents | `bool` | Always true for this tool |
| replace_existing | `bool` | True; the model description says whole-file replacement |
| prior_mode | `int | None` | Preserved when replacing an existing file |

`requested -> validated -> staged -> committed` or `rejected`; rejection never exposes a
partial temporary file as the target.

## ShellRequest

| Field | Type | Rule |
|---|---|---|
| command | `str` | Non-empty, at most 16,000 characters |
| timeout_seconds | `int` | 1–120; default 30 |
| workspace | `WorkspaceRoot` | Must be shell_eligible |
| backend | `seatbelt | bubblewrap` | Selected from the host platform |
| policy_rule | `str | None` | Set when refused before execution |
| environment | mapping | Inherited; no cross-call shell state |

## ShellResult

| Field | Type | Rule |
|---|---|---|
| status | `succeeded | failed | timed_out | refused | unavailable` | Terminal state |
| exit_code | `int | None` | Present for an executed/reaped command |
| output_tail | `str` | Combined stdout/stderr, last 64 KiB, replacement decoding |
| total_output_bytes | `int` | Counted while draining, not derived from retained tail |
| truncated | `bool` | True when total exceeds retained bytes |
| rule_or_backend | `str | None` | Names a refusal or unavailable backend |
| duration_ms | `int` | Existing tool event also records call duration |

**State transitions**

`received -> policy_refused -> rendered`

`received -> backend_unavailable -> rendered`

`received -> preflighted -> running -> succeeded | failed | timed_out -> rendered`

- Policy refusal and unavailable backend never start the requested command.
- Timeout kills and reaps the process group before `rendered`.
- Only `succeeded` has exit code 0 and a non-Error result.
- All other states return readable `Error:` text and are still valid completed tool calls.

## ToolCallRecord

Reuses the existing event, with no new fields required:

| Field | Meaning |
|---|---|
| type | `tool` |
| tool | New tool name |
| args | Validated/model-supplied arguments, subject to sink redaction/truncation |
| output | Exact model-facing result, subject to sink redaction/truncation |
| ok | `False` exactly for the existing `Error:` prefix rule |
| call_id | Provider/model tool-call correlation |
| duration_ms | End-to-end tool execution time |

**Observability invariant**: one invocation produces one tool event; the dashboard Tools view
uses that same event. Policy refusals, non-zero exits, timeouts, and unavailable backends are
not omitted.

## Requirement Traceability

| Requirement | Enforcing models/invariants |
|---|---|
| FR-001–FR-004 | ToolDeclaration, ResolvedPath, OutputBudget |
| FR-005 | WriteRequest, EditOperation/EditBatch atomic transitions |
| FR-006 | ShellRequest/ShellResult, process-group timeout |
| FR-007 | WorkspaceRoot, canonical mutation checks, OS shell backend |
| FR-008 | ShellRequest.policy_rule, refused state, ToolCallRecord |
| FR-009–FR-010 | Error: result convention and OutputBudget |
| FR-011 | ToolToggleSet |
| FR-012 | Existing ToolCallRecord and Tools-view projection |
| FR-013 | Twenty numbered eval scenarios; no persisted model change required |
