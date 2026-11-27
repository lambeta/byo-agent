"""Canonical workspace capture, path resolution, and shared output budgets.

Mechanism: the Agent captures one WorkspaceRoot at startup (its canonical,
symlink-resolved directory plus a shell_eligible flag), and every local tool
resolves user-supplied paths against that captured root. Read-only targets may
leave the workspace; mutations must resolve inside it, with the target and its
parent re-resolved immediately before commit so a swapped symlink cannot
redirect a validated write. OutputBudget is the shared truncation record: every
tool reports what it returned and what it cut, and a cut must carry a
continuation or narrowing hint, so no truncation is silent.

Rejected alternative: process-wide os.chdir plus relative-path checks. Chdir
races with the dashboard and other sessions in the same process, and string
prefix checks accept sibling directories like /work2. Capturing an immutable
root and using Path.is_relative_to avoids both.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

UNITS = ("lines", "matches", "entries", "results", "bytes")

PURPOSES = ("read", "mutate")


@dataclass(frozen=True)
class WorkspaceRoot:
    """The one directory a session's mutations are confined to.

    requested is what the caller passed (or the process cwd); canonical is its
    absolute, symlink-resolved form. shell_eligible marks an existing directory
    other than the filesystem root, where a shell may start.
    """

    requested: Path
    canonical: Path
    shell_eligible: bool


@dataclass(frozen=True)
class ResolvedPath:
    """One user-supplied path resolved against the workspace root."""

    supplied: str
    absolute: Path
    canonical: Path
    purpose: str
    within_workspace: bool


def resolve_workspace(requested: Path | str | None = None) -> WorkspaceRoot:
    """Capture the workspace root once; never re-resolves or changes the cwd."""
    anchor = Path(requested) if requested is not None else Path.cwd()
    canonical = anchor.resolve()
    shell_eligible = canonical.is_dir() and canonical.parent != canonical
    return WorkspaceRoot(requested=anchor, canonical=canonical, shell_eligible=shell_eligible)


def resolve_path(root: WorkspaceRoot, supplied: str, purpose: str = "read") -> ResolvedPath:
    """Resolve one path against the captured root and enforce the boundary.

    Relative paths anchor to the canonical root; canonical is resolved with
    strict=False so targets that do not exist yet (write/edit) still resolve.
    within_workspace uses Path.is_relative_to, never a string prefix. A mutate
    target outside the workspace raises ValueError; a read target may leave.
    """
    if purpose not in PURPOSES:
        raise ValueError(f"purpose must be 'read' or 'mutate', got {purpose!r}")
    raw = Path(supplied)
    absolute = raw if raw.is_absolute() else root.canonical / raw
    canonical = absolute.resolve()
    within_workspace = canonical.is_relative_to(root.canonical)
    if purpose == "mutate" and not within_workspace:
        raise ValueError(
            f"{supplied}: resolved target is outside session workspace {root.canonical}"
        )
    return ResolvedPath(
        supplied=supplied,
        absolute=absolute,
        canonical=canonical,
        purpose=purpose,
        within_workspace=within_workspace,
    )


def recheck_mutation(resolved: ResolvedPath, root: WorkspaceRoot) -> None:
    """Re-resolve the target and its parent immediately before a commit.

    resolve_path ran before any slow work (reading the old file, rendering the
    new one); a directory on that path may have been swapped for a symlink in
    the meantime. Raise ValueError if either now resolves outside the
    workspace, so the caller never commits through a redirected path.
    """
    if resolved.purpose != "mutate":
        raise ValueError(f"recheck_mutation needs a mutate path, got {resolved.purpose!r}")
    for label, fresh in (
        ("target", resolved.absolute.resolve()),
        ("parent", resolved.absolute.parent.resolve()),
    ):
        if not fresh.is_relative_to(root.canonical):
            raise ValueError(
                f"{resolved.supplied}: resolved {label} is outside session workspace "
                f"{root.canonical}"
            )


@dataclass(frozen=True)
class OutputBudget:
    """The shared truncation record for bounded tool output.

    requested_limit is the cap the tool asked for; returned_count/omitted_count
    describe what survived; total_bytes names the full size for byte cuts;
    truncated marks a cut, and a cut must carry a continuation or narrowing
    hint so no truncation is silent. Empty success (returned_count == 0,
    truncated=False) is distinct from a truncated success and from Error:.
    """

    requested_limit: int
    unit: str
    returned_count: int
    omitted_count: int | None = None
    total_bytes: int | None = None
    truncated: bool = False
    continuation: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.requested_limit, bool) or not isinstance(self.requested_limit, int):
            raise ValueError(f"requested_limit must be an integer, got {self.requested_limit!r}")
        if self.requested_limit < 1:
            raise ValueError(f"requested_limit must be at least 1, got {self.requested_limit}")
        if self.unit not in UNITS:
            raise ValueError(f"unit must be one of {', '.join(UNITS)}, got {self.unit!r}")
        for name in ("returned_count", "omitted_count", "total_bytes"):
            value = getattr(self, name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer, got {value!r}")
            if value < 0:
                raise ValueError(f"{name} must not be negative, got {value}")
        if not isinstance(self.truncated, bool):
            raise ValueError(f"truncated must be a boolean, got {self.truncated!r}")
        if self.continuation is not None and not isinstance(self.continuation, str):
            raise ValueError(f"continuation must be a string, got {self.continuation!r}")
        if self.truncated and not self.continuation:
            raise ValueError("a truncated result must carry a continuation or narrowing hint")
        if self.omitted_count and not self.truncated:
            raise ValueError("omitted_count without truncated=True would be a silent cut")

    @property
    def is_empty(self) -> bool:
        """Empty success is a normal result, distinct from truncation or Error:."""
        return self.returned_count == 0 and not self.truncated

    def notice(self) -> str | None:
        """The line tools append when output was cut; None when nothing was cut."""
        if not self.truncated:
            return None
        if self.unit == "bytes" and self.total_bytes is not None:
            cut = f"showing the last {self.returned_count} of {self.total_bytes} bytes"
        elif self.omitted_count is not None:
            cut = f"{self.omitted_count} more {self.unit} not shown"
        else:
            cut = f"more {self.unit} not shown"
        return f"... {cut}; {self.continuation}"
