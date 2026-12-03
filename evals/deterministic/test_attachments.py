"""Chat attachments end to end, offline: upload, chips, on-demand MinerU parse.

The accepted plan (BYA-25): a multipart upload lands under
<home>/attachments/<session>/, held to the active MinerU mode's published
ceilings at receive time; the chat routes take attachment ids and hand the
model a manifest of name + local path, so it calls mineru__parse_documents on
demand and cites pages; the user row's meta carries the list, so a refresh
redraws the chips. Everything runs against the offline fake MCP server — no
network, no token.
"""

from __future__ import annotations

import http.client
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from scripted import script, text, tool_call

from byo.app import Agent
from byo.mcp.config import ServerConfig
from byo.ops import attachments as attach_mod
from byo.ops.dashboard import make_server

ROOT = Path(__file__).resolve().parents[2]
FAKE = str(Path(__file__).resolve().parents[1] / "mcp_fakes.py")

PDF_BYTES = b"%PDF-1.4\n/Type /Page\n/Type /Page\n%%EOF\n"


def fake_mineru() -> ServerConfig:
    return ServerConfig(
        name="mineru",
        transport="stdio",
        command=sys.executable,
        args=(FAKE,),
        env={"FAKE_MCP_BEHAVIOR": "ok"},
        timeout_seconds=15,
        startup_timeout_seconds=20,
    )


@pytest.fixture
def server(settings):
    settings.mcp_servers = (fake_mineru(),)
    agent = Agent(settings, memory=None, adapter=script(text("好的。")))
    srv = make_server(settings, agent=agent, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def post_json(server, path, payload):
    host, port = server.server_address
    request = urllib.request.Request(
        f"http://{host}:{port}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


def status_json(server, path, payload):
    try:
        return 200, post_json(server, path, payload)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def upload(server, filename, data, session_id="default"):
    """One real multipart POST, built by hand so no client library is involved."""
    boundary = "byo-test-boundary"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="session_id"\r\n\r\n'
        f"{session_id}\r\n"
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    host, port = server.server_address
    conn = http.client.HTTPConnection(host, port, timeout=10)
    conn.request(
        "POST",
        "/api/attachments",
        body=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    response = conn.getresponse()
    payload = json.loads(response.read())
    conn.close()
    return response.status, payload


def test_an_uploaded_pdf_lands_in_the_session_folder_and_is_recorded(server, settings):
    status, payload = upload(server, "论文 v1.pdf", PDF_BYTES)
    assert status == 200
    record = payload["attachments"][0]
    assert record["name"] == "论文 v1.pdf"
    assert record["size"] == len(PDF_BYTES)
    stored = settings.home / "attachments" / "default" / record["id"]
    assert stored.read_bytes() == PDF_BYTES
    events, _ = server.dashboard.feed.snapshot(settings.home)
    uploads = [e for e in events if e.get("type") == "attachment_upload"]
    assert len(uploads) == 1
    assert uploads[0]["name"] == "论文 v1.pdf"
    assert uploads[0]["mode"] == "flash"


def test_an_oversized_upload_is_refused_with_the_mode_and_the_numbers(server):
    big = b"x" * (attach_mod.MODE_LIMITS["flash"]["bytes"] + 1)
    status, payload = upload(server, "big.pdf", big)
    assert status == 413
    message = payload["error"]["message"]
    assert "10 MB" in message and "无 token" in message


def test_a_pdf_over_the_page_ceiling_is_refused_at_receive_time(server):
    pages = b"".join(b"/Type /Page\n" for _ in range(21))
    status, payload = upload(server, "long.pdf", b"%PDF-1.4\n" + pages)
    assert status == 413
    assert "21 页" in payload["error"]["message"] and "20 页" in payload["error"]["message"]


def test_a_new_chat_drops_the_previous_chats_pending_attachments():
    """The captain's ruling on BYA-28: an attachment belongs to the chat that uploaded it.

    The server resolves ids only inside the session folder that holds them, so a chip
    carried into a new chat is refused on send; the composer must start empty.
    """
    main = (ROOT / "byo" / "ops" / "static" / "js" / "main.js").read_text(
        encoding="utf-8"
    )
    start = main.index("document.getElementById('new-chat').addEventListener")
    handler = main[start : main.index("\n  });", start)]
    switched = handler.index("state.session = result.session_id")
    cleared = handler.index("state.attachments = []")
    assert cleared > switched
    assert handler.index("paintAttachChips()") > cleared


def test_an_unsupported_file_type_is_refused_by_name(server):
    status, payload = upload(server, "run.exe", b"MZ")
    assert status == 400
    assert ".exe" in payload["error"]["message"]


def test_a_chat_with_attachments_injects_the_path_and_keeps_chips_after_refresh(
    server, settings
):
    _status, payload = upload(server, "paper.pdf", PDF_BYTES)
    attachment = payload["attachments"][0]
    stored = settings.home / "attachments" / "default" / attachment["id"]
    # The scripted model reads the uploaded file through the mirrored tool, the
    # way the manifest tells it to: by its local path.
    server.dashboard.agent.adapter = script(
        tool_call("mineru__parse_documents", {"file_sources": [str(stored)]}),
        text("第 1 页介绍了 Alpha，第 2 页是 Beta（引用第 1、2 页）。"),
    )
    result = post_json(
        server,
        "/api/chat",
        {"message": "总结这篇论文", "attachments": [attachment["id"]]},
    )
    assert "第 1 页" in result["reply"]
    # The model saw the manifest: the file's name and its local path.
    agent = server.dashboard.agent
    request = agent.adapter.calls[0]
    sent = "\n".join(message.text() for message in request.messages)
    assert "paper.pdf" in sent and str(stored) in sent
    # The scripted model parsed through the mirrored MinerU tool.
    tool_events = [e for e in agent.trajectory.events if e["type"] == "tool"]
    assert tool_events and tool_events[0]["tool"] == "mineru__parse_documents"
    assert tool_events[0]["ok"] is True
    # A refresh redraws the chips: history carries the list, the content stays
    # the words the person typed.
    history = server.dashboard.history("default")
    user_row = [m for m in history["messages"] if m["role"] == "user"][0]
    assert user_row["content"] == "总结这篇论文"
    assert [a["name"] for a in user_row["attachments"]] == ["paper.pdf"]


def test_an_unknown_or_escaping_attachment_id_is_a_400(server):
    for bad in ("no-such-file.pdf", "..%2F..%2Fetc", "../escape.pdf"):
        status, payload = status_json(
            server, "/api/chat", {"message": "hi", "attachments": [bad]}
        )
        assert status == 400, (bad, payload)
        assert payload["error"]["message"]


def test_the_page_counter_counts_page_objects_not_pages_trees():
    assert attach_mod.pdf_page_count(b"/Type /Page\n/Type /Pages\n/Type /Page\n") == 2
    assert attach_mod.pdf_page_count(b"no pdf here") is None


def test_sanitize_filename_strips_traversal_and_keeps_cjk_names():
    assert attach_mod.sanitize_filename("../../etc/passwd") == "passwd"
    assert attach_mod.sanitize_filename("..hidden") == "hidden"
    assert attach_mod.sanitize_filename("论文 v1.pdf") == "论文 v1.pdf"
    assert attach_mod.sanitize_filename("a/b\\c.txt") == "c.txt"
