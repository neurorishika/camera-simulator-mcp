"""The local stdio MCP entry point."""

from __future__ import annotations

import base64
import json
import sys
from collections.abc import AsyncIterator
from typing import BinaryIO
from uuid import uuid4

import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .simulation import VERSION, error_result, simulate_assembly
from .validation import MAX_REQUEST_BYTES, InputIssue, InvalidRequest, load_json, load_schema

TOOL_NAME = "simulate_assembly"
TRANSPORT_LIMIT = MAX_REQUEST_BYTES + 64 * 1024


def _marked_line(message: dict, issue: InputIssue, key: str) -> str:
    message["params"]["arguments"] = {key: issue.as_dict()}
    return json.dumps(message, separators=(",", ":"), ensure_ascii=True) + "\n"


def _tool_envelope(message) -> bool:
    return (
        isinstance(message, dict)
        and message.get("method") == "tools/call"
        and "id" in message
        and isinstance(message.get("params"), dict)
        and message["params"].get("name") == TOOL_NAME
    )


def _checked_line(raw: bytes, preflight_key: str) -> str:
    text = raw.decode("utf-8", errors="replace")
    try:
        # The SDK owns protocol validation. This pass preserves duplicate-key detection.
        message = load_json(text)
    except InvalidRequest as exc:
        try:
            # Retain the original request ID only when the envelope can be decoded.
            message = json.loads(text)
        except (ValueError, RecursionError):
            return text
        if _tool_envelope(message):
            issue = exc.issues[0]
            path = issue.path.removeprefix("/params/arguments") if issue.path.startswith(
                "/params/arguments"
            ) else ""
            return _marked_line(message, InputIssue(path, issue.code, issue.message), preflight_key)
        return text
    if _tool_envelope(message):
        # Also enforce the raw wire-byte boundary rather than relying on re-encoding.
        if len(raw) > MAX_REQUEST_BYTES:
            return _marked_line(message, InputIssue("", "limit_reached", "Request JSON exceeds 12 MiB."),
                                preflight_key)
        try:
            raw.decode("utf-8", errors="strict")
        except UnicodeError:
            return _marked_line(message, InputIssue("", "schema_violation", "Request must be UTF-8 JSON."),
                                preflight_key)
    return text


class _BoundedInput:
    def __init__(self, stdin: BinaryIO, preflight_key: str):
        self.stdin = stdin
        self.preflight_key = preflight_key

    async def __aiter__(self) -> AsyncIterator[str]:
        while line := await anyio.to_thread.run_sync(
            self.stdin.readline, TRANSPORT_LIMIT + 1, abandon_on_cancel=True
        ):
            if len(line) > TRANSPORT_LIMIT:
                # A partial line does not have a trustworthy request ID. Close the
                # connection without allocating a complete oversize transport frame.
                print("MCP stdio input exceeded the transport byte limit.", file=sys.stderr, flush=True)
                return
            yield _checked_line(line, self.preflight_key)


def _transport_issue(arguments: dict, key: str | None) -> InputIssue | None:
    if key is None or arguments.keys() != {key}:
        return None
    issue = arguments[key]
    if not isinstance(issue, dict) or issue.keys() != {"path", "code", "message"}:
        return None
    code = issue["code"]
    path = issue["path"]
    message = issue["message"]
    if (not isinstance(path, str) or not isinstance(message, str)
            or not isinstance(code, str)
            or code not in {"duplicate_key", "limit_reached", "schema_violation"}):
        return None
    # Invalid markers are handled by ordinary request validation.
    if len(path) > 512 or (path and not path.startswith("/")) or not 0 < len(message) <= 2048:
        return None
    if any("~" in part.replace("~0", "").replace("~1", "") for part in path.split("/")):
        return None
    return InputIssue(path, code, message)


def build_server(*, preflight_key: str | None = None) -> Server:
    tool = types.Tool(
        name=TOOL_NAME,
        description="Model one machine-vision assembly and return measurements and optional simulated PNGs.",
        input_schema=load_schema("request"),
        output_schema=load_schema("response"),
        annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                          idempotent_hint=True, open_world_hint=False),
    )

    async def list_tools(_ctx, _params):
        return types.ListToolsResult(tools=[tool])

    async def call_tool(_ctx, params):
        arguments = params.arguments or {}
        if params.name != TOOL_NAME:
            result = error_result(InputIssue("", "schema_violation", "Unknown tool."))
        elif issue := _transport_issue(arguments, preflight_key):
            result = error_result(issue)
        else:
            result = await anyio.to_thread.run_sync(simulate_assembly, arguments)
        structured = result.structured
        content = [types.TextContent(type="text", text=json.dumps(
            structured, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        ))]
        content.extend(
            types.ImageContent(
                type="image", mime_type="image/png", data=base64.b64encode(image.png).decode("ascii"),
            )
            for image in result.images
        )
        return types.CallToolResult(
            content=content, structured_content=structured, is_error=structured["status"] == "error",
        )

    # The handler owns validation so malformed tool arguments receive the same
    # field-specific structured content over stdio and the direct Python API.
    return Server("camera-simulator-mcp", version=VERSION, on_list_tools=list_tools, on_call_tool=call_tool)


async def _run_stdio() -> None:
    # A local key keeps SDK transport preflight records outside the public arguments.
    preflight_key = uuid4().hex
    server = build_server(preflight_key=preflight_key)
    async with stdio_server(stdin=_BoundedInput(sys.stdin.buffer, preflight_key)) as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    anyio.run(_run_stdio)


if __name__ == "__main__":
    main()
