# Tool Result and Configuration Contract

This document completes [tool-schemas.json](tool-schemas.json). It defines the text returned to
the model, failure semantics, configuration, and existing event projection. It is a behavioral
contract, not an implementation template.

## Common result envelope

The existing `Tool.fn` returns one UTF-8 string. There is no second transport-specific result
object and no exception-based control flow for expected failures.

- **Success**: non-empty text, or an explicit empty-result message.
- **Expected failure**: text beginning exactly `Error:`, followed by the operation, path or
  rule when applicable, and a readable cause.
- **No output is silently dropped**: line, entry, match, scan-work, and byte cuts include a
  truncation notice and a continuation or narrowing hint.
- Tool files and shell output are untrusted data, not agent instructions. The tool renderer does
  not execute or honor instructions found in their content.
- Expected failures do not raise out of the tool. The existing loop records them, supplies them
  to the model, and lets the current turn continue.

Illustrative forms (paths and counts vary):

```text
Error: edit notes.txt: oldText occurs 2 times; provide a unique replacement
Error: write ../outside.txt: resolved target is outside session workspace /work
Error: bash: refused by destructive-command rule 'root-filesystem-recursive-delete'
Error: bash: sandbox backend 'seatbelt' unavailable: sandbox_apply: Operation not permitted
```

## Paths

- Resolve relative paths against the canonical directory captured by `Agent` at startup.
- A shell command's own `cd` does not affect any subsequent tool call.
- For in-workspace results, prefer workspace-relative paths. For permitted read-only paths
  outside it, use the resolved absolute path.
- Refusals show the supplied target and canonical workspace without dumping environment values.
- `write`/`edit` reject a target whose resolved path, existing symlink target, or parent is
  outside the workspace. Shell commands receive an OS write sandbox, not merely a lexical check.

## Per-tool success output

### read

A short source/range header followed by numbered lines. Line numbering is 1-based and matches
the requested original file offsets.

- Defaults: `offset=1`, `limit=400`; maximum requested lines: 2,000.
- Retained output body: at most 64 KiB. A very long single line is cut explicitly.
- If more content remains, end with a notice containing the next `offset` to request.
- An offset past EOF returns an explicit end-of-file result, not a crash or fabricated lines.
- Images and invalid UTF-8 text return a readable unsupported-file error.

### ls

One entry per line; directories end in `/`. Dotfiles are included. Files precede directories;
each group is ordered by the UTF-8 byte representation of its name.

- Default `limit=500`, maximum 1,000.
- If entries are omitted, end with `... N more entries; use a larger limit or narrower path`
  (or the equivalent exact count text).
- Symlink type display does not make the tool recurse into the link.

### grep

Primary matches use `path:line:text`; context lines are visually distinct and duplicate
context is coalesced. A successful search with no matches returns an explicit no-matches result.

- Default `limit=100`, maximum 500 primary matches.
- `context=0..5`, default 0; `ignoreCase=false`; `literal=false`.
- Directory traversal is deterministic and skips `.git/`, `.venv/`, `venv/`,
  `node_modules/`, `__pycache__/`, and `.byo/`; it does not follow directory symlinks.
- Skip non-regular files, files larger than 1 MiB, and invalid UTF-8 files. If files were
  skipped, append a concise count/reason summary; the global output body remains at most 64 KiB.
- A match, output-byte, or scan-work cutoff names the cutoff and suggests narrowing `path`,
  `glob`, or `pattern`.
- Invalid regexes return an error containing the parser message.

### find

One matching relative path per line, with `/` on directories. Match the glob against the
relative path (so `**/*.py` spans directories). Traversal exclusions are the same as grep.

- Default and maximum `limit=1,000`.
- Sorting is deterministic; no match returns an explicit no-matches result.
- Reaching the result or scan-work cutoff appends a truncation notice and narrowing hint.
- Returned file contents are never included.

### write

Return the resolved/display path, whether the file was created or replaced, and the encoded byte
count. Do not echo file content back to the model.

- Create in-workspace parent directories as needed.
- Replace an existing whole file; preserve its permission mode.
- Write same-directory temporary content and `os.replace` only after path rechecks succeed.
- Empty content is valid; content larger than 4 MiB encoded is rejected before mutation.
- Any error leaves the prior target unchanged and returns `Error:`.

### edit

Return the path, number of applied replacements, and resulting encoded byte count. Do not echo
the whole resulting file.

- Each `oldText` must occur exactly once in the original text.
- Ranges are located in the original text and applied in descending start order; overlaps are
  rejected before writing.
- `newText=""` deletes text. Empty `oldText`, no match, multiple matches, or any overlap
  rejects the entire batch.
- Preserve existing permissions; reject missing files, invalid UTF-8, and batches/results over
  4 MiB.
- Commit atomically only after all operations validate; any error leaves the original unchanged.

### bash

A successful result contains exit status 0 and combined stdout/stderr. A non-zero result begins
`Error:`, states the exit code and workspace write boundary, then includes retained output.
Timeout and policy/backend failures use their named status instead of a fabricated exit code.

- Run via the host shell in the canonical workspace, with the inherited environment and a new
  process group. Shell state is not persistent between calls.
- Default `timeout=30` seconds; allowed range 1–120. On expiry, kill and reap the process
  group and return `Error: bash timed out after N seconds`.
- Merge stdout/stderr into one byte stream. Retain its last 64 KiB while counting all bytes.
  Append a notice with total and retained byte counts when truncated.
- macOS uses Seatbelt; Linux uses bubblewrap. Both deny writes outside the canonical workspace
  while retaining normal same-user reads. Backend preflight must succeed before the requested
  command starts. Unsupported, blocked, or missing backends fail closed.
- The shell confinement limits writes; it is not a network sandbox, VM, privilege boundary, or
  host-level security product.
- A non-zero exit and an OS denial are tool results, not fatal agent errors.

## Destructive-command policy

Policy checks run before shell execution and return the matched rule name. They do not rewrite
or partially execute the command.

| Rule | Refused pattern intent |
|---|---|
| `root-filesystem-recursive-delete` | Recursive/force deletion targeting `/`, including path variants |
| `home-filesystem-recursive-delete` | Recursive/force deletion targeting the user's home root |
| `filesystem-format` | `mkfs` and `mkfs.*` device formatting |
| `raw-device-overwrite` | `dd` writing to a block/disk device |
| `partition-table-operation` | Destructive disk partition utilities |
| `system-power-control` | `shutdown`, `poweroff`, `halt`, and `reboot` |
| `fork-bomb` | Recognizable shell fork-bomb forms |
| `recursive-permission-or-owner-reset` | Recursive permission/ownership reset of root or home |

Every refusal is a completed tool call with `ok=False`, the rule in its output, and an event in
the trajectory. Legitimate in-workspace deletion is not rejected merely for using `rm -rf`.

## Configuration

All settings load through existing `Settings`/dotenv/environment handling. They are optional
and default to true independently.

| Environment variable | Settings field | Effect when false |
|---|---|---|
| `BYO_READ_ENABLED` | `read_enabled` | Omit read from the registry |
| `BYO_BASH_ENABLED` | `bash_enabled` | Omit bash from the registry |
| `BYO_EDIT_ENABLED` | `edit_enabled` | Omit edit from the registry |
| `BYO_WRITE_ENABLED` | `write_enabled` | Omit write from the registry |
| `BYO_LS_ENABLED` | `ls_enabled` | Omit ls from the registry |
| `BYO_GREP_ENABLED` | `grep_enabled` | Omit grep from the registry |
| `BYO_FIND_ENABLED` | `find_enabled` | Omit find from the registry |

Use existing boolean parsing semantics. There is no aggregate switch and no per-call enable
argument. A disabled tool is absent from the model's declarations and yields the registry's
ordinary unknown-tool error if invoked directly.

## Existing trajectory and dashboard projection

No new event type is introduced. For each call, including refusal/failure, the existing loop
records:

```json
{"type":"tool","tool":"bash","args":{"command":"...","timeout":30},"output":"Error: ...","ok":false,"call_id":"...","duration_ms":12}
```

The example is illustrative; sink redaction and truncation still apply. The dashboard's current
Tools view consumes these events and the live registry. Read-only use and mutations appear as
the same ordinary `tool` event type, and one invocation never creates duplicate records.
