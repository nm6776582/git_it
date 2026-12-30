"""Small implementation of PLE serve protocol v1 (docs/protocol.md)."""
from __future__ import annotations

import asyncio
import base64
import itertools
import json
import time
from contextlib import suppress


class TaskCancelled(Exception):
    pass


class Session:
    def __init__(self, ws, task):
        self.ws = ws
        self.task = task
        self.workdir = task.get("workdir") or "/app"
        self.limits = task.get("limits") or {}
        seconds = self.limits.get("agent_timeout_sec")
        self.deadline = time.monotonic() + seconds if seconds is not None else None
        self.pending = {}
        self.ids = itertools.count(1)
        self.slots = asyncio.Semaphore(8)
        self.lock = asyncio.Lock()
        self.cancelled = asyncio.Event()
        self.cancel_reason = "task connection closed"
        self.final_message = "No verified deliverables yet."

    def remaining(self):
        return max(0, self.deadline - time.monotonic()) if self.deadline else float("inf")

    async def send(self, frame):
        payload = json.dumps(frame, ensure_ascii=True, allow_nan=False)
        if len(payload.encode()) > 16 * 1024 * 1024:
            raise ValueError("Frame exceeds 16 MiB")
        async with self.lock:
            await self.ws.send(payload)

    async def receive(self):
        try:
            async for raw in self.ws:
                frame = json.loads(raw)
                if frame.get("type") == "cancel":
                    self.cancel_reason = frame.get("reason", "cancelled")
                    break
                if frame.get("type") == "result":
                    future = self.pending.get(frame.get("id"))
                    if future is not None and not future.done():
                        future.set_result(frame)
        finally:
            self.cancelled.set()
            for future in tuple(self.pending.values()):
                if not future.done():
                    future.set_exception(TaskCancelled(self.cancel_reason))

    async def request(self, kind, **fields):
        async with self.slots:
            if self.cancelled.is_set():
                raise TaskCancelled(self.cancel_reason)
            request_id = str(next(self.ids))
            future = asyncio.get_running_loop().create_future()
            self.pending[request_id] = future
            try:
                await self.send({"type": kind, "id": request_id, **fields})
                # The evaluator applies the command timeout; this also catches
                # a dead connection without consuming the entire task budget.
                timeout = min(self.remaining(), fields.get("timeout_sec", 120) + 30)
                return await asyncio.wait_for(future, max(0.01, timeout))
            finally:
                self.pending.pop(request_id, None)
                if not future.done():
                    future.cancel()

    async def exec(self, command, timeout_sec=120):
        if not isinstance(command, str) or not command or "\0" in command:
            raise ValueError("command must be nonempty text without NUL")
        timeout = max(1, min(int(timeout_sec), self.limits.get("exec_timeout_sec", 600)))
        return await self.request("exec", command=command, timeout_sec=timeout)

    async def read(self, path):
        self._path(path)
        return await self.request("read_file", path=path)

    async def write(self, path, content, append=False):
        self._path(path)
        data = content.encode("utf-8")
        cap = min(10_000_000, self.limits.get("max_write_bytes", 10_000_000))
        if len(data) > cap:
            raise ValueError("Write too large; split the file using bash")
        return await self.request("write_file", path=path,
                                  content_b64=base64.b64encode(data).decode(), append=append)

    @staticmethod
    def _path(path):
        if not isinstance(path, str) or not path or "\0" in path:
            raise ValueError("path must be nonempty text without NUL")


async def handle_connection(ws, solve):
    """Always finish with done/error, including during evaluator cancellation."""
    reader = runner = cancellation = None
    session = None
    try:
        task = json.loads(await asyncio.wait_for(ws.recv(), 30))
        if task.get("type") != "task" or task.get("protocol") != 1:
            raise ValueError("Expected a protocol 1 task")
        if not isinstance(task.get("instruction"), str):
            raise ValueError("Missing task instruction")
        session = Session(ws, task)
        reader = asyncio.create_task(session.receive())
        runner = asyncio.create_task(solve(session))
        cancellation = asyncio.create_task(session.cancelled.wait())
        done, _ = await asyncio.wait({runner, cancellation}, return_when=asyncio.FIRST_COMPLETED)
        if cancellation in done:
            runner.cancel()
            await session.send({"type": "done", "final_message":
                session.final_message + "\nStopped: " + session.cancel_reason})
        else:
            summary = await runner
            await session.send({"type": "done", "final_message": summary})
    except Exception as exc:
        # Never echo provider exception bodies or headers (may contain secrets).
        frame = {"type": "error", "message": "Harness stopped: " + type(exc).__name__}
        with suppress(Exception):
            if session:
                await session.send(frame)
            else:
                await ws.send(json.dumps(frame))
    finally:
        for task in (runner, reader, cancellation):
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task
