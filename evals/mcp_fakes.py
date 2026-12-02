"""A fake MCP server for the offline suite: MinerU's tool surface, no network.

Launched as a subprocess (`python evals/mcp_fakes.py`) over stdio, configured by
environment variables, so a test can drive every failure category deterministically:

- FAKE_MCP_BEHAVIOR: ok (default) | partial | error | slow | die_after_handshake |
  crash_on_call | garbage
- FAKE_MCP_DELAY: seconds to sleep before answering (with behavior ok/slow)
- FAKE_MCP_ARGS_LOG: a path every call's name and arguments are appended to as JSON,
  so a test can assert exactly what crossed the wire

The parse_documents envelope mirrors mineru-open-mcp 1.0.22: status per file,
content, truncated flag, extract_path, summary — so the client's rendering is
tested against the real contract, not an invention.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

BEHAVIOR = os.environ.get("FAKE_MCP_BEHAVIOR", "ok")
DELAY = float(os.environ.get("FAKE_MCP_DELAY", "0") or "0")
ARGS_LOG = os.environ.get("FAKE_MCP_ARGS_LOG", "")

PARSE_SCHEMA = {
    "type": "object",
    "properties": {
        "file_sources": {
            "type": "array",
            "items": {"anyOf": [{"type": "string"}, {"type": "object"}]},
            "description": "Local paths or URLs, optionally {source, pages} dicts.",
        },
        "enable_ocr": {"type": "boolean"},
        "language": {"type": "string"},
        "model": {"type": "string"},
        "output_dir": {"type": "string"},
    },
    "required": ["file_sources"],
}

TOOLS = [
    types.Tool(
        name="parse_documents",
        description="Parse documents (PDF/Word/scans/URLs) into Markdown.",
        input_schema=PARSE_SCHEMA,
    ),
    types.Tool(
        name="get_ocr_languages",
        description="Return supported OCR language codes.",
        input_schema={"type": "object", "properties": {}},
    ),
]


def _log_call(name: str, arguments: dict) -> None:
    if not ARGS_LOG:
        return
    with open(ARGS_LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"tool": name, "arguments": arguments}) + "\n")


def _sources(arguments: dict) -> list[str]:
    sources = []
    for entry in arguments.get("file_sources") or []:
        sources.append(entry.get("source", "") if isinstance(entry, dict) else str(entry))
    return sources


def _envelope(arguments: dict) -> dict:
    sources = _sources(arguments)
    if BEHAVIOR == "error":
        results = [
            {"filename": s, "status": "error", "error": "service unreachable: connection refused"}
            for s in sources
        ]
        return {
            "status": "error",
            "results": results,
            "summary": {
                "total_files": len(results),
                "success_count": 0,
                "error_count": len(results),
            },
        }
    results = []
    for index, source in enumerate(sources):
        name = os.path.basename(source) or source
        if BEHAVIOR == "partial" and index > 0:
            results.append(
                {
                    "filename": name,
                    "status": "error",
                    "error": "file is encrypted; decrypt it and retry",
                }
            )
            continue
        content = (
            f"# Parsed {name}\n\n<!-- page 1 -->\nAlpha content of {name}.\n\n"
            f"<!-- page 2 -->\nBeta content of {name}.\n"
        )
        if os.environ.get("FAKE_MCP_BIG"):
            content = content * 3000
        results.append(
            {
                "filename": name,
                "status": "success",
                "content": content,
                "content_chars": len(content),
                "truncated": False,
            }
        )
    errors = sum(1 for r in results if r["status"] != "success")
    return {
        "status": "partial_success" if errors else "success",
        "results": results,
        "summary": {
            "total_files": len(results),
            "success_count": len(results) - errors,
            "error_count": errors,
        },
    }


async def _on_list_tools(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=TOOLS)


async def _on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    arguments = dict(params.arguments or {})
    _log_call(params.name, arguments)
    if BEHAVIOR == "die_after_handshake":
        os._exit(3)
    if BEHAVIOR == "crash_on_call":
        raise RuntimeError("fake server exploded")
    if BEHAVIOR == "garbage":
        sys.stderr.write("not protocol output\n")
        sys.stderr.flush()
        os._exit(4)
    if BEHAVIOR == "slow" or DELAY:
        await asyncio.sleep(DELAY or 30)
    if params.name == "get_ocr_languages":
        envelope = {"status": "success", "languages": ["ch", "en", "japan", "latin"]}
    else:
        envelope = _envelope(arguments)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(envelope, ensure_ascii=False))],
        structured_content=envelope,
    )


async def _main() -> None:
    server = Server(
        "fake-mineru",
        version="0.0.1",
        instructions="Fake server for offline tests.",
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    if os.environ.get("FAKE_MCP_BEHAVIOR") == "fail_handshake":
        sys.stderr.write("fake server refuses to start: missing dependency\n")
        sys.exit(2)
    if os.environ.get("FAKE_MCP_BEHAVIOR") == "hang_handshake":
        time.sleep(60)
    asyncio.run(_main())
