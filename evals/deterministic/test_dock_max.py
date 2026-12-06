"""Chat maximize: one button, one grid cell, Escape restores, nothing persisted."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "byo" / "ops" / "static"
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "style.css").read_text(encoding="utf-8")
MAIN = (STATIC / "js" / "main.js").read_text(encoding="utf-8")


def test_max_button_sits_before_close_with_restore_contract():
    head = INDEX.split('<div class="dockhead">', 1)[1].split("</div>", 1)[0]
    assert head.index('id="dock-max"') < head.index('id="dock-close"')
    match = re.search(r'<button[^>]*id="dock-max"[^>]*>', head, re.S)
    assert match is not None
    button = match.group(0)
    assert 'type="button"' in button
    assert 'aria-pressed="false"' in button
    assert 'title="Maximize chat"' in button
    assert 'aria-label="Maximize chat"' in button
    assert "&#10530;" in head[head.index('id="dock-max"') : head.index('id="dock-close"')]
    assert "⤡" in MAIN and "⤢" in MAIN  # restore glyph and maximize glyph
    assert "'Restore chat'" in MAIN


def test_max_state_is_one_cell_and_hides_the_rest_of_the_shell():
    block = CSS.split("body.dock-max {", 1)[1].split("}", 1)[0]
    assert "grid-template-columns: minmax(0, 1fr)" in block
    assert "grid-template-rows: minmax(0, 1fr)" in block
    hidden = re.search(
        r"body\.dock-max \.rail[^{]*\{[^}]*display:\s*none", CSS
    )
    assert hidden is not None
    assert "main" in hidden.group(0) and ".resizer" in hidden.group(0)


def test_max_dock_fills_the_window_on_desktop_and_mobile():
    dock = CSS.split("body.dock-max #dock {", 1)[1].split("}", 1)[0]
    for declaration in (
        "grid-column: 1",
        "grid-row: 1",
        "border-left: 0",
        "width: 100%",
        "height: 100%",
    ):
        assert declaration in dock, declaration
    assert "body.dock-max #dock { max-height: none; border-top: 0; }" in CSS


def test_escape_restores_and_returns_focus_to_chat():
    assert "function setDockMax(on, focusInput)" in MAIN
    escape = MAIN.split("window.addEventListener('keydown'", 1)[1]
    escape = escape.split("}, true);", 1)[0]
    assert "Escape" in escape
    assert "dock-max" in escape
    assert "setDockMax(false, true)" in escape
    assert "getElementById('chat-input')" in MAIN


def test_collapse_never_stacks_closed_on_maximized():
    close = MAIN.split("const dockClose", 1)[1].split("});", 1)[0]
    assert "setDockMax(false, false)" in close
    assert "dock-closed" in close
    assert "byo-dock-max" not in MAIN
