# Feature Specification: Pi-Style Agent Tools

**Feature Branch**: `012-pi-agent-tools`

**Created**: 2026-11-27

**Status**: Draft

## Clarifications

### Session 2026-11-27

- Q: 写入类工具（写文件、编辑、执行命令）的文件系统边界如何划定？ → A: 限定会话工作目录内，越界拒绝；符号链接按解析后的真实路径判断（FR-007）。
- Q: 对具有破坏性的 shell 命令是否需要额外防护？ → A: 内置阻断清单，已知危险命令（rm -rf /、mkfs、shutdown 等）直接拒绝并向模型说明原因（FR-008）。

**Input**: User description: "增加 pi agent tools 一样的功能"

## Overview

The agent currently carries a closed set of domain tools (calendar, notes, messages, weather,
web search, memory admin) and cannot touch the machine it runs on. The pi coding agent
(`pi-mono`) ships a small, general tool set for working with a codebase — read, bash, edit,
write, ls, grep, find — and this feature gives byo-agent the same capability: the agent can
inspect the local filesystem, modify files, and run shell commands, so it can act as a
coding-capable local assistant instead of only a personal-data assistant.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Inspect the Local Filesystem (Priority: P1)

The user asks the agent a question that requires looking at local files — "这个项目的入口在哪
里", "README 里写了怎么安装吗", "搜一下哪里用到了 BYO_API_KEY". The agent lists directories,
reads files, and searches file contents to answer with real file content and locations instead
of guessing.

**Why this priority**: Read-only inspection is the foundation of every coding-agent workflow,
delivers value on its own (a question-answering assistant over local files), and carries no
mutation risk.

**Independent Test**: Start a chat in any project directory, ask "这个目录下有哪些 Python 文件,
主入口是哪个" and verify the agent lists matching files, reads the candidate entry file, and
answers from its actual content — all without any write or shell capability enabled.

**Acceptance Scenarios**:

1. **Given** the agent runs in a project directory, **When** the user asks what files exist
   under a subdirectory, **Then** the agent lists the directory contents and answers with real
   names.
2. **Given** a file with known content, **When** the user asks about a specific passage,
   **Then** the agent reads the file and quotes the actual lines rather than paraphrasing from
   memory.
3. **Given** a multi-file project, **When** the user asks where a term is used, **Then** the
   agent searches file contents and reports file names with matching line context.
4. **Given** the user names a file that does not exist, **When** the agent tries to read it,
   **Then** the agent reports the miss and continues the turn instead of failing.

---

### User Story 2 - Modify Files (Priority: P2)

The user asks the agent to change something — "把 README 的安装命令更新一下", "新建一个
hello.py 打印一句话", "修一下这个函数的拼写错误". The agent creates files and applies
targeted edits to existing files, then reads back the changed region to confirm the result.

**Why this priority**: Editing turns the agent from a reader into a collaborator, but it depends
on read/search (Story 1) to locate what to change, and it introduces mutation risk that Story 1
does not have.

**Independent Test**: In a scratch directory, ask the agent to create a new file with given
content and to fix a specific line in an existing file; verify on disk that both changes landed
exactly and nothing else changed.

**Acceptance Scenarios**:

1. **Given** a new file request with explicit content, **When** the agent finishes, **Then** the
   file exists on disk with exactly that content.
2. **Given** an existing file, **When** the user asks for a specific change, **Then** the agent
   edits only the targeted passage and leaves the rest of the file byte-identical.
3. **Given** an edit whose target text appears multiple times or not at all, **When** the edit
   cannot be applied unambiguously, **Then** the agent reports the failure in words and asks or
   narrows the target instead of corrupting the file.

---

### User Story 3 - Run Shell Commands (Priority: P3)

The user asks the agent to execute something — "跑一下测试", "看看 git status", "这个脚本能不能
跑起来". The agent runs the command in the session's working directory and reports what happened:
the output and whether it succeeded or failed.

**Why this priority**: Shell access closes the loop (edit → run → verify) but is the
highest-risk capability and depends on Stories 1-2 to be useful; it ships last.

**Independent Test**: Ask the agent to run a known command (e.g. `make eval` or
`git status`) and verify the reply reports the real exit status and the command's actual
output, including for a command that fails.

**Acceptance Scenarios**:

1. **Given** a valid shell command, **When** the agent runs it, **Then** the reply states
   whether it succeeded and reflects the command's real output.
2. **Given** a command that exits non-zero or times out, **When** the agent runs it, **Then**
   the agent reports the failure honestly and the chat turn survives.
3. **Given** a long-running command exceeding the execution time limit, **When** the limit
   hits, **Then** the command is stopped and the agent reports the timeout as a readable
   result, not a crash.

---

### Edge Cases

- A file is larger than the readable output budget: the agent gets a clearly-bounded portion
  plus the information that truncation happened, never a silent cut.
- A search matches thousands of lines: results are capped and the cap is stated.
- The user references a path outside the session's working directory: the mutation is
  refused per FR-007 and the agent explains the boundary (read-only tools are unaffected).
- A shell command hangs: it is stopped at the time limit and reported as timed out.
- A binary or non-text file is read: the agent is told the content is not readable text
  instead of being fed garbage.
- A tool is called with malformed arguments: the call returns a readable error and the turn
  continues (consistent with the existing registry contract: a turn never dies on a tool).
- Symlinks inside the working directory that point outside it: the boundary check applies to
  the resolved target, not the literal path.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The agent MUST be able to read a text file by path and receive its content (or a
  bounded portion with an explicit truncation notice).
- **FR-002**: The agent MUST be able to list the entries of a directory, distinguishing files
  from directories.
- **FR-003**: The agent MUST be able to search file contents by pattern and receive matching
  lines with their file locations, with results capped and the cap disclosed.
- **FR-004**: The agent MUST be able to locate files by name or path pattern under a directory.
- **FR-005**: The agent MUST be able to create a new file with given content, and to replace a
  specific text passage in an existing file; an edit MUST fail safely (no partial write) when
  the target passage is absent or ambiguous.
- **FR-006**: The agent MUST be able to run a shell command in the session's working directory
  and receive its output and success/failure status; commands MUST have an execution time
  limit after which they are stopped and reported as timed out.
- **FR-007**: Mutating tools (file write, file edit, shell commands) MUST be confined to the
  session's working directory: any target path resolving outside it — including through
  symlinks — is refused with a readable explanation, and the turn continues.
- **FR-008**: The shell tool MUST refuse commands matching a built-in blocklist of known
  destructive operations (e.g. recursive deletion of the filesystem root, disk formatting,
  system shutdown); a refused command returns a readable explanation naming the matched rule,
  and the refusal is recorded in the trajectory like any other tool result.
- **FR-009**: Every tool failure (missing file, permission denied, malformed arguments, command
  error, timeout) MUST be returned to the model as a readable message; a tool call MUST never
  terminate the chat turn.
- **FR-010**: Tool outputs MUST be bounded: oversized file content, search results, and command
  output are truncated to a documented budget with an explicit truncation marker.
- **FR-011**: Each new tool MUST be individually disable-able via configuration, consistent with
  how the weather and web search tools are gated today.
- **FR-012**: Every call to the new tools MUST appear in the recorded trajectory and in the
  dashboard's Tools view like any existing tool (name, arguments, result), so a turn using them
  stays fully inspectable.
- **FR-013**: The behavior change MUST be covered by the offline deterministic eval suite
  (Constitution V): baseline score recorded before the change and post-change score with moved
  cases reported.

### Key Entities

- **Tool declaration**: name, description, and argument schema exposed to the model; the new
  tools extend the existing closed registry rather than changing its shape.
- **Tool call record**: one trajectory entry per invocation — tool name, arguments, result or
  error — the same record the dashboard's Tools view projects.
- **Session working directory**: the canonical directory captured when the agent starts; the
  reference point for relative paths and the FR-007 filesystem mutation boundary.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Given a question answerable only from a local file's content, the agent answers
  correctly from the real file in one chat turn, with no user-provided excerpts.
- **SC-002**: Given a multi-file project, the agent locates all files matching a user-given
  name pattern and reports the true count and paths.
- **SC-003**: A requested single-passage edit lands exactly: re-reading the file shows the new
  content at the target and zero unintended changes elsewhere (verifiable by diff).
- **SC-004**: Asked to run the project's test suite, the agent reports the real pass/fail
  outcome; asked to run a failing command, it reports the failure instead of claiming success
  — 100% honest status reporting across the eval scenarios.
- **SC-005**: Across all eval scenarios that force tool errors (missing file, bad arguments,
  hanging command, oversized output), 100% of turns complete with a readable explanation and
  no turn terminates abnormally.
- **SC-006**: Every new-tool call made during a turn is visible in the dashboard Tools view
  with its arguments and result, matching the trajectory record one-to-one.

## Assumptions

- The reference tool set is pi-mono's core coding tools: read, bash, edit, write, ls, grep,
  find. "一样的功能" is read as feature parity with that set, adapted to this project's tool
  contract (readable errors, bounded output), not as a byte-for-byte clone of pi's schemas.
- The seven tools arrive as one feature but are independently toggleable (FR-011), so a user
  who wants read-only inspection can disable the mutating tools.
- Shell commands execute with the same OS user and environment as the agent process. No
  privilege escalation, container runtime/daemon, or network isolation is introduced. An
  OS-level write sandbox (macOS Seatbelt or Linux bubblewrap) enforces FR-007; if that backend
  cannot be applied, the shell call fails closed with a readable error instead of running
  unsandboxed.
- Interactive prompts inside shell commands are unsupported: commands run non-interactively,
  and a command waiting on input simply hits the time limit.
- Relative paths resolve against the session's working directory, matching how the terminal
  chat is launched.

## Out of Scope

- Background or streaming shell processes (long-lived servers, watch mode).
- A persistent shell session that carries state (environment variables, current directory)
  between commands.
- Applying whole-file diffs/patches produced by the model; edits are targeted text
  replacements plus whole-file creation.
- Network-level sandboxing of shell commands.
