"""Discover task-local MCP tools without placing the full catalog in context."""
from __future__ import annotations

import base64
import itertools
import json
import re


def decode_rpc(text, request_id):
    """Accept application/json and Streamable HTTP SSE responses."""
    try:
        payloads = [json.loads(text)]
    except ValueError:
        payloads = []
        for event in re.split(r"\r?\n\r?\n", text):
            data = "\n".join(line[5:].lstrip() for line in event.splitlines()
                             if line.startswith("data:"))
            if data and data != "[DONE]":
                payloads.append(json.loads(data))
    for payload in payloads:
        if isinstance(payload, dict) and payload.get("id") == request_id:
            if "error" in payload:
                raise ValueError("MCP error: " + json.dumps(payload["error"]))
            return payload.get("result", {})
    raise ValueError("MCP response missing the requested id")


class MCPTools:
    def __init__(self, session):
        self.session = session
        self.servers = {s["name"]: s for s in session.task.get("mcp_servers", [])}
        self.headers = {}
        self.catalog = {}
        self.ids = itertools.count(1)

    async def rpc(self, server, method, params=None, notification=False):
        if server not in self.servers:
            raise ValueError("Unknown MCP server")
        request_id = next(self.ids)
        body = {"jsonrpc": "2.0", "method": method}
        if not notification:
            body["id"] = request_id
        if params is not None:
            body["params"] = params
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream",
                   **self.headers.get(server, {})}
        result = await self.session.request(
            "http", method="POST", url=self.servers[server]["url"],
            headers=headers, timeout_sec=120,
            body_b64=base64.b64encode(json.dumps(body).encode()).decode())
        if not result.get("ok") or not 200 <= result.get("status", 0) < 300:
            raise ValueError("MCP HTTP request failed: " + str(result.get("status")))
        if result.get("truncated"):
            raise ValueError("MCP response truncated")
        incoming = {k.lower(): v for k, v in result.get("headers", {}).items()}
        if "mcp-session-id" in incoming:
            self.headers.setdefault(server, {})["Mcp-Session-Id"] = incoming["mcp-session-id"]
        if notification:
            return {}
        return decode_rpc(base64.b64decode(result.get("body_b64", "")).decode(), request_id)

    async def load(self, server):
        if server in self.catalog:
            return self.catalog[server]
        result = await self.rpc(server, "initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "evidence-loop", "version": "0.1.0"}})
        self.headers.setdefault(server, {})["MCP-Protocol-Version"] = result["protocolVersion"]
        await self.rpc(server, "notifications/initialized", notification=True)
        tools, cursor, seen = [], None, set()
        for _ in range(50):
            page = await self.rpc(server, "tools/list", {"cursor": cursor} if cursor else {})
            tools.extend(page.get("tools", []))
            cursor = page.get("nextCursor")
            if not cursor:
                self.catalog[server] = tools
                return tools
            if cursor in seen:
                raise ValueError("MCP catalog pagination repeated a cursor")
            seen.add(cursor)
        raise ValueError("MCP catalog pagination exceeded limit")

    async def search(self, query):
        words = re.findall(r"\w+", query.lower())
        matches, failures = [], []
        for server in self.servers:
            try:
                catalog = await self.load(server)
            except (ValueError, TimeoutError) as exc:
                failures.append({"server": server, "error": str(exc)})
                continue
            for tool in catalog:
                text = (tool["name"] + " " + tool.get("description", "")).lower()
                score = sum(word in text for word in words)
                if score or not words:
                    matches.append((score, {"server": server, **tool}))
        matches.sort(key=lambda pair: pair[0], reverse=True)
        return {"servers": list(self.servers), "matches": [m[1] for m in matches[:6]],
                "total_matches": len(matches), "errors": failures}

    async def call(self, server, name, arguments):
        catalog = await self.load(server)
        if name not in {tool["name"] for tool in catalog}:
            raise ValueError("Tool not in server catalog; search for it first")
        return await self.rpc(server, "tools/call", {"name": name, "arguments": arguments})
