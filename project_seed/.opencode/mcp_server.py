#!/usr/bin/env python3
"""mcp_server.py — minimal stdio MCP server framework (JSON-RPC 2.0), stdlib only.

Implements the subset OpenCode needs: initialize, notifications/initialized,
tools/list, tools/call, ping. Newline-delimited JSON over stdin/stdout.

Usage in a server script:
    from mcp_server import serve
    serve("my-server", "1.0.0", {"tool": {
        "description": …, "schema": {…json schema…},
        "annotations": {"readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
        "handler": lambda args: {…}}})

Tools may declare "annotations" (MCP tool annotations); results carry both
content text (JSON) and structuredContent. destructiveHint defaults to true
in the spec — set it explicitly false for write-but-safe tools.
"""
import json
import sys

PROTOCOL_DEFAULT = "2024-11-05"
SUPPORTED_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18"}


def _send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(mid, result):
    _send({"jsonrpc": "2.0", "id": mid, "result": result})


def _error(mid, code, message):
    _send({"jsonrpc": "2.0", "id": mid,
           "error": {"code": code, "message": message}})


def serve(server_name, version, tools):
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            _error(None, -32700, "parse error")
            continue
        if not isinstance(msg, dict):
            continue  # valid JSON, not a request object ("null", "42", "[]")
        method = msg.get("method")
        mid = msg.get("id")
        if mid is None:
            continue  # notification (notifications/initialized etc.) — no reply
        if method == "initialize":
            params = msg.get("params")
            requested = params.get("protocolVersion") if isinstance(params, dict) else None
            protocol = requested if requested in SUPPORTED_VERSIONS else PROTOCOL_DEFAULT
            _result(mid, {
                "protocolVersion": protocol,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": server_name, "version": version},
            })
        elif method == "tools/list":
            _result(mid, {"tools": [
                {"name": n, "description": t["description"], "inputSchema": t["schema"],
                 **({"annotations": t["annotations"]} if t.get("annotations") else {})}
                for n, t in sorted(tools.items())
            ]})
        elif method == "tools/call":
            params = msg.get("params")
            if not isinstance(params, dict):
                _error(mid, -32602, "params must be an object")
                continue
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                args = {}
            tool = tools.get(name)
            if tool is None:
                _error(mid, -32602, f"unknown tool: {name}")
                continue
            try:
                out = tool["handler"](args)
                if not isinstance(out, dict):
                    # MCP structuredContent must be a record; a bare array/list
                    # from a handler is a server bug — fail loudly here instead
                    # of letting spec-validating clients reject the whole call.
                    _result(mid, {"isError": True, "content": [
                        {"type": "text",
                         "text": f"handler '{name}' returned {type(out).__name__}; "
                                 f"MCP structuredContent requires a record"}
                    ]})
                    continue
                _result(mid, {"content": [
                    {"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}
                ], "structuredContent": out})
            except Exception as e:  # tool failure → isError payload, not a protocol error
                _result(mid, {"isError": True, "content": [
                    {"type": "text", "text": f"{type(e).__name__}: {e}"}
                ]})
        elif method == "ping":
            _result(mid, {})
        else:
            _error(mid, -32601, f"method not found: {method}")
