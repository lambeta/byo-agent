# Implementation Plan: Pi-Style Agent Tools

**Branch**: `012-pi-agent-tools` | **Date**: 2026-11-27 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/012-pi-agent-tools/spec.md`

## Summary

Add pi-inspired local coding capability through seven ordinary byo-agent tools:
`read`, `bash`, `edit`, `write`, `ls`, `grep`, and `find`. Reuse the existing
registry, synchronous loop, JSONL tool event, and dashboard projection rather than creating a
second dispatcher. Capture one canonical workspace at `Agent` startup: reads may inspect
elsewhere, while file mutations and shell writes are confined to that workspace.

Use only Python's standard library for filesystem/search/mutation logic, deterministic bounded
rendering, atomic whole-file/grouped-exact-edit commits, and independent default-on toggles.
Shell commands have a finite timeout, process-group cleanup, combined tail-bounded output, and
named destructive-command refusals. macOS Seatbelt and Linux bubblewrap enforce shell write
confinement; unavailable or blocked backends fail closed with a readable error.

Behavior is measured offline against a recorded **0/20** baseline. The post target is **20/20**
(minimum **19/20**), with per-scenario deltas and zero newly failing deterministic node IDs.
No model API, credentials, network access, or new Python dependency is required.

## Technical Context

**Language/Version**: Python >=3.11; current local runtime 3.14.3.

**Primary Dependencies**: Existing `anthropic`, `openai`, `python-dotenv`, and `rich`;
new implementation uses stdlib `pathlib`, `os`, `re`, `fnmatch`, `subprocess`,
`signal`, `tempfile`, and `threading` for bounded pipe draining.
No agent framework or tool-execution dependency. OS executables: built-in `sandbox-exec` on
macOS or host-installed `bwrap` on Linux for bash only.

**Storage**: Local UTF-8 text files requested by tools; existing JSONL trajectory and dashboard
read models. No database migration, new trace schema, or persisted shell state.

**Testing**: pytest; existing `ScriptedAdapter` and tool-call helpers; isolated temporary
workspaces; injected fake process runner/clock for shell lifecycle and policy tests. Real
Seatbelt/bubblewrap probes are separate host-dependent integration checks and skip with an
explicit reason when unavailable. All default behavior tests run offline.

**Target Platform**: Local byo-agent CLI/application on macOS and Linux. File/search tools use
portable Python filesystem behavior; bash uses the host shell and a supported OS write sandbox.

**Project Type**: Local-first agent runtime/CLI with existing trajectory dashboard.

**Performance Goals**: Bound every result and scan: read defaults to 400 lines (2,000 maximum),
line/search/list output bodies retain at most 64 KiB, grep/find visit at most 50,000 entries and
grep reads at most 16 MiB of candidate content, and bash retains the last 64 KiB. No-match
searches terminate at explicit work limits rather than walking indefinitely.

**Constraints**: Canonical symlink-aware mutation checks; write/edit content and results at most
4 MiB; atomic mutation with no partial group edits; bash timeout 30 seconds by default and 120
seconds maximum; named pre-execution destructive-command refusals; no privilege escalation,
container runtime/daemon, network sandbox, background shell, or persistent shell state. Shell
backends fail closed. Seven independent tool-enablement flags default to true. Preserve sink
redaction and treat tool output as untrusted content.

**Scale/Scope**: Seven tool declarations, five focused new tool modules, startup/config/prompt
wiring, focused offline tests, one twenty-scenario eval runner/baseline/post report, and user
documentation. Existing loop, provider adapters, database, trajectory schema, and dashboard UI
remain unchanged.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Gate | Initial / post-design status | Evidence and design consequence |
|---|---|---|
| **I. Build From Primitives** | **PASS / PASS** | Tool policy, dispatch registration, path handling, search, mutation, and shell lifecycle remain readable in-repository. No orchestration framework owns execution. [research.md](research.md) and module design docstrings state mechanisms and rejected alternatives. |
| **II. Provider-Agnostic Model Boundary** | **PASS / PASS** | No provider adapter changes. Tools use the existing `Tool`/`ToolRegistry` contract, and all core/eval scenarios run with `ScriptedAdapter` without credentials or network. |
| **III. Small Modules With Narrow Contracts** | **PASS / PASS** | Separate workspace/path primitive, file operations, deterministic search, pure shell policy, and injectable shell execution. Typed inputs/results are documented in [data-model.md](data-model.md) and [contracts/](contracts/). Shell policy/lifecycle tests need no real child process. |
| **IV. Observable By Default** | **PASS / PASS** | Every invocation follows the existing `tool` event with args, output, `ok`, call ID, and duration; the existing dashboard Tools view consumes it. Refusals/timeouts are recorded. Existing sink redaction remains mandatory and gains regression coverage for new payloads. |
| **V. Eval-Driven Behavior Change** | **PASS / PASS** | New declarations/descriptions and prompt guidance are measured by a fixed offline twenty-scenario matrix. Report measured 0/20 baseline, >=19/20 post threshold, moved cases, and failure reasons; every fixed behavior bug adds a regression scenario. No score may be inferred from pytest totals. |
| **Additional constraints and workflow** | **PASS / PASS** | Zero new Python dependencies; OS sandbox utilities are justified because user-space path checks cannot confine arbitrary subprocess writes. Settings are configurable, tests are offline-first, policy logic is test-first, slices are independently runnable, and no implementation starts before tasks.md. |

**Post-Phase-1 decision**: **PASS**. No unjustified violation or unresolved clarification
remains. A blocked shell backend is an explicit supported-runtime limitation, not permission to
run unsandboxed. The current host's Seatbelt probe exits 71 with `sandbox_apply: Operation not
permitted`, so real shell-confinement acceptance must also run on a supported host as described
in [quickstart.md](quickstart.md).

## Project Structure

### Documentation (this feature)

```text
specs/012-pi-agent-tools/
├── spec.md                    # Clarified behavior and safety requirements
├── plan.md                    # This file (/speckit-plan output)
├── research.md                # Phase 0 decisions and rejected alternatives
├── data-model.md              # Workspace, request/result, and state invariants
├── quickstart.md              # Offline and supported-host validation guide
├── contracts/
│   ├── tool-schemas.json       # Seven model-facing JSON input schemas
│   └── tool-results.md        # Output, errors, configuration, and event contract
├── checklists/
│   └── requirements.md         # Existing specification quality checklist
└── tasks.md                   # /speckit-tasks output; NOT created here
```

### Source Code (repository root)

```text
byo/
├── app.py                           # Agent captures/injects canonical workspace root
├── config.py                        # Seven independent default-on settings
├── runtime/
│   └── session.py                   # Minimal dedicated-tool/untrusted-output guidance
├── loop/
│   └── agent.py                     # Reused unchanged synchronous execution/event path
├── ops/
│   ├── trajectory.py                # Reused sink redaction and JSONL event persistence
│   └── dashboard.py                 # Reused live registry + recent tool projection
└── tools/
    ├── __init__.py                  # Register enabled local tools in the closed registry
    ├── registry.py                  # Reused Tool/ToolRegistry execution contract
    ├── workspace.py                 # NEW: canonical root, path policy, shared bounds
    ├── file_tools.py                # NEW: read, ls, atomic write, grouped exact edit
    ├── search_tools.py              # NEW: deterministic bounded grep and find
    ├── shell_policy.py              # NEW: pure argument and destructive-command policy
    └── shell_tool.py                # NEW: backend preflight, process group, timeout, output

evals/
├── run_pi_agent_tools_eval.py        # NEW: baseline/post twenty-scenario runner
├── fixtures/
│   └── pi-agent-tools-baseline.json  # NEW: measured pre-feature 0/20 record
├── reports/
│   └── pi-agent-tools-post.json      # Generated report; not a hand-written expectation
└── deterministic/
    ├── test_scope.py                 # Update closed dependency/tool-name expectations
    ├── test_tools.py                 # Update registry construction expectations
    ├── test_pi_agent_tools_files.py  # NEW: paths/read/ls/write/edit/atomicity
    ├── test_pi_agent_tools_search.py # NEW: grep/find/filter/order/truncation
    ├── test_pi_agent_tools_shell.py  # NEW: policy/backend/process lifecycle with fakes
    ├── test_pi_agent_tools_integration.py # NEW: loop/trajectory/dashboard/toggles/prompt
    └── test_pi_agent_tools_eval.py   # NEW: scenario accounting and baseline delta

README.md                             # Tool behavior and host-backend limitations
.env.example                          # Seven enablement flags
```

**Structure Decision**: Extend the existing single Python project. New code lives under
`byo/tools/` because these are ordinary registry tools, not a second agent subsystem. Shared
workspace rules are separate from file/search/shell behavior so each module is independently
testable. Shell policy is pure and shell execution is injectable; only opt-in integration tests
require a real OS backend. Documentation and contracts stay under this feature directory.

## Design Artifacts and Acceptance Links

- **Research**: [research.md](research.md) resolves registry reuse, workspace policy, stdlib
  traversal, atomic mutation, output budgets, OS confinement, process lifecycle, destructive
  policy, toggles, observability, prompt guidance, and evaluation.
- **Data and transitions**: [data-model.md](data-model.md) defines canonical paths, request and
  result models, edit/write atomicity, shell terminal states, and FR traceability.
- **External contracts**: [contracts/tool-schemas.json](contracts/tool-schemas.json) and
  [contracts/tool-results.md](contracts/tool-results.md) define all model-facing inputs,
  outputs, errors, environment flags, and event projection.
- **Validation**: [quickstart.md](quickstart.md) defines stable T01–T20 scenarios, commands,
  expected baseline/post score, real-backend limitations, and the zero-new-regression gate.
- **Reference semantics**: Pi coding-agent tools at
  <https://github.com/earendil-works/pi/tree/main/packages/coding-agent/src/core/tools>;
  bubblewrap semantics at <https://man.archlinux.org/man/bwrap.1>. Pi behavior is adapted to
  this spec's stricter text, timeout, output, and workspace-safety requirements.

## Complexity Tracking

No constitutional violations require justification. No additional abstraction, dependency, or
parallel execution/trace system is introduced.
