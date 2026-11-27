"""Offline checks for the Overview demo asset, its embed and its scripted turn.

Mechanism: the GIF's own bytes are parsed with the standard library (no Pillow, no
ffprobe), the README and docs are read as text, and the demo turn runs through the real
Agent against a throwaway BYO_HOME with the scripted adapter. Everything here stays
offline, so `make eval` never needs a browser, a key or the network.

Rejected alternative: asserting that a file merely exists. A truncated, LFS-pointer or
oversized GIF renders as a broken image on GitHub, which is exactly the failure this
feature must not ship.
"""

from __future__ import annotations

import re
import socket
import tempfile
from pathlib import Path

import pytest
from demo_dashboard import build_agent, build_settings, prepare_home

ROOT = Path(__file__).resolve().parents[2]
ASSET = ROOT / "docs" / "media" / "overview.gif"
README = ROOT / "README.md"
DOCS = ROOT / "docs" / "overview-demo.md"
FIXTURE = ROOT / "evals" / "fixtures" / "models" / "overview-demo.json"
PROMPT = "成都今天适合穿什么衣服？"
EXPECTED_REPLY = "成都今天 9.9–13.8°C，阴有小雨，建议穿薄羽绒或风衣加毛衣，出门带伞。"
MAX_BYTES = 5 * 1024 * 1024


def gif_metadata(path: Path) -> dict[str, float]:
    """Width, height, frame count, duration and fps from the GIF block stream."""
    data = path.read_bytes()
    if not data.startswith((b"GIF87a", b"GIF89a")):
        raise AssertionError(f"{path} does not start with a GIF signature")
    if len(data) < 13:
        raise AssertionError(f"{path} is shorter than a GIF logical screen descriptor")
    width = int.from_bytes(data[6:8], "little")
    height = int.from_bytes(data[8:10], "little")
    pos = 13
    packed = data[10]
    if packed & 0x80:
        pos += 3 * (2 ** ((packed & 0x07) + 1))
    frames = 0
    delay_cs = 0
    while pos < len(data):
        marker = data[pos]
        pos += 1
        if marker == 0x3B:  # trailer
            break
        if marker == 0x21:  # extension
            label = data[pos]
            pos += 1
            if label == 0xF9:  # graphic control extension
                size = data[pos]
                if size != 4:
                    raise AssertionError("malformed graphic control extension")
                delay_cs += data[pos + 2] | (data[pos + 3] << 8)
                pos += 1 + 4
                if data[pos] != 0:
                    raise AssertionError("unterminated graphic control extension")
                pos += 1
            else:
                while True:
                    size = data[pos]
                    pos += 1
                    if size == 0:
                        break
                    pos += size
        elif marker == 0x2C:  # image descriptor
            frames += 1
            local = data[pos + 8]
            pos += 9
            if local & 0x80:
                pos += 3 * (2 ** ((local & 0x07) + 1))
            pos += 1  # LZW minimum code size
            while True:
                size = data[pos]
                pos += 1
                if size == 0:
                    break
                pos += size
        else:
            raise AssertionError(f"unexpected GIF marker {marker:#x} at byte {pos - 1}")
    if frames == 0 or delay_cs == 0:
        raise AssertionError("GIF has no frames or no frame delays")
    duration = delay_cs / 100.0
    return {
        "width": width,
        "height": height,
        "frames": frames,
        "duration": duration,
        "fps": frames / duration,
    }


def check_asset(path: Path) -> dict[str, float]:
    """The asset contract: a real GIF inside the review budget."""
    data = path.read_bytes()
    if len(data) > MAX_BYTES:
        raise AssertionError(f"{path} is {len(data)} bytes, over the {MAX_BYTES}-byte budget")
    if data.startswith(b"version https://git-lfs"):
        raise AssertionError(f"{path} is a Git LFS pointer, not the GIF")
    try:
        meta = gif_metadata(path)
    except (IndexError, ValueError) as exc:
        raise AssertionError(f"{path} is a truncated or malformed GIF: {exc}") from exc
    if not 960 <= int(meta["width"]) <= 1280:
        raise AssertionError(f"{path} is {meta['width']}px wide, outside 960–1280")
    if not 8 <= meta["duration"] <= 15:
        raise AssertionError(f"{path} runs {meta['duration']:.1f}s, outside 8–15s")
    if meta["fps"] < 12:
        raise AssertionError(f"{path} runs at {meta['fps']:.1f}fps, under 12fps")
    return meta


def run_demo_turn():
    home = prepare_home()
    agent = build_agent(build_settings(home))
    stages: list[tuple[str, str | None]] = []

    def observe(kind: str, event: dict) -> None:
        if kind in ("gate_start", "gate", "llm_start", "llm", "tool_start", "tool"):
            stages.append((kind, event.get("tool")))

    result = agent.respond(PROMPT, observer=observe, source="demo")
    return home, stages, result


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_asset_is_a_gif_within_budget():
    if not ASSET.is_file():
        pytest.fail(f"missing {ASSET}; record it with docs/overview-demo.md")
    meta = check_asset(ASSET)
    assert meta["height"] > 0
    assert meta["frames"] > 0


def test_readme_embeds_the_asset_with_alt_text():
    text = read(README)
    tag = re.search(r"<img[^>]*src=\"docs/media/overview\.gif\"[^>]*>", text)
    if tag is None:
        match = re.search(r"!\[([^\]]+)\]\(docs/media/overview\.gif\)", text)
        assert match is not None, "README does not reference docs/media/overview.gif"
        assert match.group(1).strip(), "README image reference has empty alt text"
        return
    alt = re.search(r'alt="([^"]+)"', tag.group(0))
    assert alt is not None and alt.group(1).strip(), "README embed has empty alt text"
    assert re.search(r'width="1200"', tag.group(0)), "README embed should set width=1200"


def test_docs_show_the_copyable_embed_snippet():
    text = read(DOCS)
    assert "docs/media/overview.gif" in text
    assert "<img" in text
    assert "alt=" in text


def test_demo_turn_is_deterministic_and_offline():
    first_home, first_stages, first_result = run_demo_turn()
    second_home, second_stages, second_result = run_demo_turn()

    assert first_stages == second_stages
    assert ("tool_start", "query_weather") in first_stages
    assert ("tool", "query_weather") in first_stages
    assert first_result.reply == EXPECTED_REPLY
    output = first_result.tool_calls[0]["output"]
    assert "成都" in output and "overcast" in output and "light drizzle" in output
    assert len(first_result.llm_calls) == 2
    assert len(first_result.tool_calls) == 1

    temp_root = Path(tempfile.gettempdir()).resolve()
    for home in (first_home, second_home):
        resolved = home.resolve()
        assert temp_root in resolved.parents, f"demo home {resolved} is not under {temp_root}"
        assert resolved != (Path.home() / ".byo").resolve()
        assert (home / "state.db").is_file()
        assert str(home) not in output


def test_demo_turn_makes_no_network_call(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("the demo turn attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    _, stages, result = run_demo_turn()
    assert result.reply == EXPECTED_REPLY
    assert ("tool", "query_weather") in stages


def test_sources_have_no_secrets_or_machine_paths():
    secret = re.compile(
        r"sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|tvly-[A-Za-z0-9]{16,}"
        r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    )
    absolute = re.compile(r"/(?:Users|home)/[^/\s]+|[A-Za-z]:\\\\")
    for path in (FIXTURE, DOCS, README):
        text = read(path)
        assert secret.search(text) is None, f"secret-like text in {path}"
        assert absolute.search(text) is None, f"absolute machine path in {path}"


@pytest.mark.parametrize("payload", [b"GIF89a\x00\x00", b"not a gif", b""])
def test_check_asset_rejects_malformed_bytes(tmp_path, payload):
    path = tmp_path / "bad.gif"
    path.write_bytes(payload)
    with pytest.raises(AssertionError):
        check_asset(path)


def test_check_asset_rejects_oversized_and_lfs_files(tmp_path):
    oversized = tmp_path / "big.gif"
    oversized.write_bytes(b"GIF89a" + b"\x00" * MAX_BYTES)
    with pytest.raises(AssertionError, match="budget"):
        check_asset(oversized)

    pointer = tmp_path / "pointer.gif"
    pointer.write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 123\n")
    with pytest.raises(AssertionError, match="LFS"):
        check_asset(pointer)


def test_check_asset_rejects_a_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        check_asset(tmp_path / "absent.gif")
