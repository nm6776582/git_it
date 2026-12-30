import asyncio
import base64
import copy
import json
import os
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch

from bridge import Session, TaskCancelled, handle_connection
from harness import Agent, context_size, project_workdir
from mcp_tools import MCPTools, decode_rpc
from model import IncompleteStream, Model


TASK = {"type": "task", "protocol": 1, "instruction": "Write a calculation memo.",
        "workdir": "/app", "limits": {"agent_timeout_sec": 300, "exec_timeout_sec": 600},
        "mcp_servers": []}


class FakeWS:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def recv(self):
        return await self.incoming.get()

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.recv()


class FakeSession:
    def __init__(self):
        self.task = copy.deepcopy(TASK)
        self.workdir = "/app"
        self.limits = self.task["limits"]
        self.cancelled = asyncio.Event()
        self.final_message = "No verified deliverables yet."
        self.frames, self.commands, self.files = [], [], {}
        self.writes = []

    def remaining(self):
        return 300

    async def send(self, frame):
        self.frames.append(frame)

    async def exec(self, command, timeout_sec=120):
        self.commands.append(command)
        return {"exit_code": 0, "output": "ok"}

    async def write(self, path, content, append=False):
        self.writes.append((path, content))
        self.files[path] = self.files.get(path, "") + content if append else content
        return {"ok": True}

    async def read(self, path):
        if path not in self.files:
            return {"ok": False, "error": "missing"}
        return {"ok": True, "content_b64": base64.b64encode(self.files[path].encode()).decode()}


class FakeModel:
    name = "test-model"

    def __init__(self, turns):
        self.turns = iter(turns)
        self.inputs = []
        self.toolsets = []

    async def complete(self, messages, tools):
        # Mimic LM Studio's strict JSON.parse of every historical tool call.
        for message in messages:
            for call in message.get("tool_calls", []):
                if not isinstance(json.loads(call["function"]["arguments"]), dict):
                    raise ValueError("Model server cannot render malformed tool arguments")
        self.inputs.append(copy.deepcopy(messages))
        self.toolsets.append(copy.deepcopy(tools))
        return next(self.turns), {"input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 0}, "stop", 15


def answer(text):
    return {"role": "assistant", "content": text}


def calls(*specs):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": str(i), "type": "function", "function": {"name": name, "arguments": args}}
        for i, (name, args) in enumerate(specs)]}


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_results_routed_by_id(self):
        ws = FakeWS()
        session = Session(ws, TASK)
        reader = asyncio.create_task(session.receive())
        first = asyncio.create_task(session.exec("first"))
        second = asyncio.create_task(session.exec("second"))
        await asyncio.sleep(0)
        for request in reversed(ws.sent):
            await ws.incoming.put(json.dumps({"type": "result", "id": request["id"],
                                            "output": request["command"]}))
        results = await asyncio.gather(first, second)
        self.assertEqual([r["output"] for r in results], ["first", "second"])
        reader.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await reader

    async def test_cancellation_fails_pending_and_still_sends_done(self):
        ws = FakeWS()
        await ws.incoming.put(json.dumps(TASK))

        async def solve(session):
            session.final_message = "Partial memo written to /app/memo.md"
            await ws.incoming.put(json.dumps({"type": "cancel", "reason": "timeout"}))
            await asyncio.Future()

        await asyncio.wait_for(handle_connection(ws, solve), 1)
        self.assertEqual(ws.sent[-1]["type"], "done")
        self.assertIn("Partial memo", ws.sent[-1]["final_message"])
        self.assertIn("timeout", ws.sent[-1]["final_message"])

    async def test_pending_cancel_and_write_limit(self):
        ws = FakeWS()
        session = Session(ws, {**TASK, "limits": {"max_write_bytes": 2}})
        with self.assertRaises(ValueError):
            await session.write("x", "four")
        session.cancelled.set()
        with self.assertRaises(TaskCancelled):
            await session.exec("echo no")

    async def test_invalid_protocol_reports_error(self):
        ws = FakeWS()
        await ws.incoming.put(json.dumps({**TASK, "protocol": 9}))
        await handle_connection(ws, None)
        self.assertEqual(ws.sent[-1]["type"], "error")


class LoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_calculation_boundary_provisions_before_first_model_call(self):
        session=FakeSession();model=FakeModel([answer('Calculation saved')]);agent=Agent(session,model)
        async def execute(command,timeout_sec):
            session.commands.append(command)
            return {'exit_code':0,'output':json.dumps({'ok':True,'path':'/app/.evidence-loop/lib/numerics.py',
                'sha256':'fixture-hash','api':'boundary fixture API'})}
        session.exec=execute
        with patch.dict(os.environ,{'PROVISION_NUMERICS':'1'}), patch.object(agent,'verify_stage',return_value={'ok':True,'record':{}}):
            _,complete=await agent.phase('system','fixture',1,stage='calculation')
        self.assertTrue(complete)
        self.assertEqual(agent.calls,1)
        self.assertEqual(len(session.commands),1)
        self.assertIn('boundary fixture API',model.inputs[0][1]['content'])

    async def test_numerics_provision_is_once_and_persists_into_fresh_context(self):
        session=FakeSession();agent=Agent(session,FakeModel([]))
        async def execute(command, timeout_sec):
            session.commands.append(command)
            return {'exit_code':0,'output':json.dumps({'ok':True,'path':'/app/.evidence-loop/lib/numerics.py',
                'sha256':'fixture-hash','api':'fixture API'})}
        session.exec=execute
        await agent.provision_numerics();await agent.provision_numerics()
        self.assertEqual(len(session.commands),1)
        self.assertIn('fixture API',agent.initial('system')[1]['content'])
        self.assertIn('numerics_provisioned',session.frames[0]['text'])

    async def test_numerics_dependency_failure_is_reported_without_claiming_installation(self):
        session=FakeSession();agent=Agent(session,FakeModel([]))
        result=await agent.provision_numerics()
        self.assertFalse(result['ok'])
        self.assertIn('numerics_unavailable',session.frames[0]['text'])

    async def test_numerical_install_targets_task_project_and_reviewer_cannot_install(self):
        session = FakeSession()
        session.task['instruction'] = 'You are working in `/filesystem/project with spaces`.'
        agent = Agent(session, FakeModel([]))
        with patch('harness.numerical_command', return_value='INSTALL FIXTURE') as install:
            await agent.execute('install_numerics', {'directory':'lib'})
            install.assert_called_once_with('/filesystem/project with spaces/lib')
            self.assertIn('INSTALL FIXTURE', session.commands[-1])
        with self.assertRaisesRegex(ValueError, 'not available'):
            await agent.execute('install_numerics', {'directory':'lib'}, review=True)

    async def test_append_uses_protocol_flag_and_is_unavailable_to_reviewer(self):
        session = FakeSession()
        agent = Agent(session, FakeModel([]))
        await agent.execute("write_file", {"path": "calc.py", "content": "first\n"})
        await agent.execute("append_file", {"path": "calc.py", "content": "second\n"})
        self.assertEqual(session.files["/app/calc.py"], "first\nsecond\n")
        with self.assertRaisesRegex(ValueError, "not available"):
            await agent.execute("append_file", {"path": "calc.py", "content": "bad"}, review=True)

    def test_project_root_is_taken_from_explicit_instruction_only(self):
        self.assertEqual(project_workdir('You are working in `/filesystem/site A`.', '/filesystem'), '/filesystem/site A')
        self.assertEqual(project_workdir('Read /app/source.csv.', '/app'), '/app')

    async def test_all_task_tools_use_explicit_project_root_for_relative_paths(self):
        session = FakeSession()
        session.workdir = "/filesystem"
        session.task["instruction"] = 'You are working in `/filesystem/site A`.'
        session.files["/filesystem/site A/task.md"] = "project instructions"
        agent = Agent(session, FakeModel([]))
        await agent.execute("write_file", {"path": "output/memo.md", "content": "draft"})
        result, _ = await agent.execute("read_file", {"path": "task.md"})
        self.assertIn("project instructions", result)
        self.assertEqual(session.files["/filesystem/site A/output/memo.md"], "draft")
        await agent.execute("bash", {"command": "pwd", "timeout_sec": 1})
        await agent.execute("run_python", {"code": "print('calculation')", "timeout_sec": 1})
        await agent.execute("read_document", {"path": "input.csv", "start": 1, "count": 3, "section": ""})
        await agent.execute("inspect_ifc", {"path": "model.ifc", "element_type": "IfcWall", "start": 1,
                                           "count": 50, "save_csv": "/tmp/walls.csv"})
        self.assertTrue(all(command.startswith("cd -- '/filesystem/site A' || exit\n") for command in session.commands))
        self.assertEqual(json.loads(agent.initial("system")[1]["content"].split("Environment:\n")[1].split("\nLatest checkpoint:")[0])["workdir"], "/filesystem/site A")

    async def test_empty_argument_call_is_repaired_before_server_replay(self):
        session = FakeSession()
        model = FakeModel([calls(("bash", "")),
            calls(("write_file", json.dumps({"path": "/app/memo.md", "content": "draft"}))),
            answer("Wrote memo")])
        result, complete = await Agent(session, model).phase("system", "", 5)
        self.assertTrue(complete)
        self.assertEqual(result, "Wrote memo")
        self.assertEqual(model.inputs[1][2]["tool_calls"][0]["function"]["arguments"], "{}")
        self.assertIn("request not executed", model.inputs[1][3]["content"])
        self.assertFalse(session.commands)
        self.assertEqual(session.files["/app/memo.md"], "draft")

    async def test_truncated_response_executes_no_partial_tools_and_is_not_replayed(self):
        class TruncatedModel(FakeModel):
            async def complete(self, messages, tools):
                result = await super().complete(messages, tools)
                return (result[0], result[1], "length", result[3]) if len(self.inputs) == 1 else result
        session = FakeSession()
        model = TruncatedModel([
            calls(("write_file", json.dumps({"path": "/app/partial.md", "content": "partial"}))),
            calls(("write_file", json.dumps({"path": "/app/memo.md", "content": "complete"}))),
            answer("Wrote memo")])
        result, complete = await Agent(session, model).phase("system", "", 5)
        self.assertTrue(complete)
        self.assertEqual(session.writes, [("/app/memo.md", "complete")])
        self.assertFalse(any(m.get("tool_calls") for m in model.inputs[1]))
        self.assertIn("token limit", model.inputs[1][-1]["content"])

    async def test_unparsed_native_tool_request_is_retried_and_never_accepted_as_final(self):
        raw = '<|channel>call:bash{command:<|"|>ls /app/data<|"|>,timeout_sec:600}<tool_call|>'
        session = FakeSession()
        model = FakeModel([answer(raw),
            calls(("write_file", json.dumps({"path": "/app/memo.md", "content": "calculation"}))),
            answer("Wrote memo")])
        result, complete = await Agent(session, model).phase("system", "", 5)
        self.assertTrue(complete)
        self.assertEqual(result, "Wrote memo")
        self.assertEqual(session.files["/app/memo.md"], "calculation")
        self.assertFalse(session.commands)
        self.assertNotIn(raw, json.dumps(model.inputs[1]))
        self.assertIn("did not execute", model.inputs[1][-1]["content"])

    async def test_repeated_unparsed_calls_stop_with_a_protocol_diagnostic(self):
        raw = '<|tool_call>call:bash{command:<|"|>ls<|"|>}<tool_call|>'
        session = FakeSession()
        model = FakeModel([answer(raw)] * 3)
        agent = Agent(session, model)
        result, complete = await agent.phase("system", "", 5)
        self.assertFalse(complete)
        self.assertIn("unparsed tool responses", agent.stop_reason)
        self.assertFalse(session.commands)

    async def test_plain_completion_rejected_until_requested_output_is_written(self):
        session = FakeSession()
        session.task["instruction"] = 'Write your deliverable to `/app/memo.md`.'
        model = FakeModel([answer("Done"),
            calls(("write_file", json.dumps({"path": "/app/memo.md", "content": "calculation"}))),
            answer("Wrote /app/memo.md")])
        agent = Agent(session, model)
        checks = []
        async def verify():
            checks.append(True)
            return {"ok": bool(session.files.get("/app/memo.md")), "files": ["/app/memo.md"]}
        with patch.object(agent, "verify_outputs", new=verify):
            result, complete = await agent.phase("system", "", 5)
        self.assertTrue(complete)
        self.assertEqual(len(checks), 2)
        self.assertIn("Completion rejected", model.inputs[1][-1]["content"])
        self.assertEqual(result, "Wrote /app/memo.md")

    async def test_bad_tool_json_does_not_drop_later_tool_results(self):
        session = FakeSession()
        model = FakeModel([calls(("write_file", "not json"),
            ("write_file", json.dumps({"path": "/app/memo.md", "content": "calculation"}))),
            answer("Wrote /app/memo.md")])
        agent = Agent(session, model)
        result, complete = await agent.phase("system", "", 4)
        self.assertTrue(complete)
        self.assertIn("memo", result)
        results = [m for m in model.inputs[1] if m["role"] == "tool"]
        self.assertEqual([r["tool_call_id"] for r in results], ["0", "1"])
        self.assertIn("error", results[0]["content"])
        self.assertEqual(session.files["/app/memo.md"], "calculation")

    async def test_review_repair_review_uses_fresh_context(self):
        session = FakeSession()
        model = FakeModel([answer("Wrote memo"), answer("Fix units in memo"),
                           answer("Fixed units"), answer("PASS")])
        result = await Agent(session, model).run()
        self.assertIn("review returned PASS", result)
        self.assertEqual(len(model.inputs), 4)
        self.assertEqual(model.inputs[1][0]["role"], "system")
        self.assertEqual(len(model.inputs[1]), 2)
        self.assertIn("Fix units", model.inputs[2][1]["content"])
        self.assertEqual(len([f for f in session.frames if f["type"] == "usage"]), 4)

    async def test_review_write_tool_rejected(self):
        agent = Agent(FakeSession(), FakeModel([]))
        with self.assertRaises(ValueError):
            await agent.execute("write_file", {"path": "/app/no", "content": "x"}, review=True)

    async def test_budget_cannot_be_mistaken_for_pass(self):
        session = FakeSession()
        model = FakeModel([answer("Wrote memo"), answer("PASS")])
        with patch.dict(os.environ, {"MAX_MODEL_CALLS": "1"}):
            result = await Agent(session, model).run()
        self.assertNotIn("returned PASS", result)
        self.assertIn("did not establish", result)
        self.assertEqual(len(model.inputs), 1)

    async def test_checkpoint_preserves_working_history_until_context_fills(self):
        ledger = {"contract": "memo.md", "evidence": "source p2", "progress": "draft",
                  "checks": "not run", "open_issues": "units"}
        session = FakeSession()
        session.files["/app/small.md"] = "critical source value: 17 kN"
        session.files["/app/big.md"] = "x" * 15000
        model = FakeModel([
            calls(("read_file", json.dumps({"path": "/app/small.md"}))),
            calls(("checkpoint", json.dumps(ledger))),
            calls(("read_file", json.dumps({"path": "/app/big.md"}))),
            answer("Done")])
        agent = Agent(session, model)
        agent.context_chars = 8000
        await agent.phase("system", "", 5)
        self.assertEqual(agent.state, ledger)
        self.assertIn("17 kN", json.dumps(model.inputs[2]))
        self.assertTrue(any(m["role"] == "tool" for m in model.inputs[2]))
        self.assertIn("source p2", model.inputs[3][1]["content"])
        self.assertFalse(any(m["role"] == "tool" for m in model.inputs[3]))

    async def test_context_overflow_without_checkpoint_preserves_sources_and_keeps_working(self):
        session = FakeSession()
        session.files["/app/source.md"] = "SOURCE_MARKER " + "x" * 15000
        model = FakeModel([
            calls(("read_file", json.dumps({"path": "/app/source.md"}))),
            calls(("write_file", json.dumps({"path": "/app/memo.md", "content": "draft from source"}))),
            answer("Wrote /app/memo.md")])
        agent = Agent(session, model)
        agent.context_chars = 8000
        summary, complete = await agent.phase("system", "", 5)
        self.assertTrue(complete)
        self.assertEqual(session.files["/app/memo.md"], "draft from source")
        recovered = model.inputs[1]
        self.assertIn("/app/source.md", recovered[1]["content"])
        self.assertIn("SOURCE_MARKER", recovered[1]["content"])
        self.assertFalse(any(m["role"] == "tool" for m in recovered))
        self.assertLess(context_size(recovered), agent.context_chars)
        self.assertTrue(any('"event": "context_recovery"' in frame.get("text", "") for frame in session.frames))

    async def test_checkpoint_requested_after_three_turns_then_work_continues(self):
        ledger = {"contract": "memo.md", "evidence": "source p2", "progress": "inspected",
                  "checks": "not run", "open_issues": "compute next"}
        session = FakeSession()
        model = FakeModel([
            *[calls(("bash", json.dumps({"command": "inspect " + str(i), "timeout_sec": 1}))) for i in range(3)],
            calls(("checkpoint", json.dumps(ledger))),
            calls(("write_file", json.dumps({"path": "/app/memo.md", "content": "calculation"}))),
            answer("Wrote memo")])
        agent = Agent(session, model)
        summary, complete = await agent.phase("system", "", 10)
        self.assertTrue(complete)
        self.assertEqual([t["function"]["name"] for t in model.toolsets[3]], ["checkpoint"])
        self.assertIn("source p2", json.dumps(model.inputs[4]))
        self.assertTrue(any(m["role"] == "tool" for m in model.inputs[4]))
        self.assertEqual(session.files["/app/memo.md"], "calculation")

    async def test_plain_text_checkpoint_reply_is_not_task_completion(self):
        model = FakeModel([
            *[calls(("bash", json.dumps({"command": "inspect " + str(i), "timeout_sec": 1}))) for i in range(3)],
            answer("I have inspected the folder"),
            answer("I still have work to do"),
            calls(("write_file", json.dumps({"path": "/app/memo.md", "content": "draft"}))),
            answer("Wrote memo")])
        session = FakeSession()
        result, complete = await Agent(session, model).phase("system", "", 8)
        self.assertTrue(complete)
        self.assertEqual(result, "Wrote memo")
        self.assertIn("/app/memo.md", session.files)

    async def test_repeated_command_is_executed_with_progress_guidance(self):
        model = FakeModel([
            calls(("bash", json.dumps({"command": "ls /app", "timeout_sec": 1}))),
            calls(("bash", json.dumps({"command": "ls /app\n", "timeout_sec": 1}))),
            answer("Done")])
        session = FakeSession()
        await Agent(session, model).phase("system", "", 4)
        self.assertEqual(len(session.commands), 2)
        results = [m["content"] for m in model.inputs[2] if m["role"] == "tool"]
        self.assertIn("Repeated request (2 times)", results[-1])

    def test_images_do_not_look_like_megabytes_of_context(self):
        size = context_size([{"role": "user", "content": [{"type": "image_url",
            "image_url": {"url": "data:image/png;base64," + "a" * 1_000_000}}]}])
        self.assertLess(size, 10000)


class MCPTests(unittest.IsolatedAsyncioTestCase):
    def test_sse_parser_and_rpc_error(self):
        body = 'event: message\r\ndata: {"jsonrpc":"2.0","id":4,"result":{"tools":[]}}\r\n\r\n'
        self.assertEqual(decode_rpc(body, 4), {"tools": []})
        with self.assertRaises(ValueError):
            decode_rpc('{"id":4,"error":{"code":-1}}', 4)

    async def test_sessions_versions_pagination_and_call(self):
        class RPCSession(FakeSession):
            def __init__(self):
                super().__init__()
                self.task["mcp_servers"] = [{"name": "apps", "url": "http://127.0.0.1/mcp/"}]
                self.requests = []

            async def request(self, kind, **fields):
                self.requests.append(fields)
                body = json.loads(base64.b64decode(fields["body_b64"]))
                method = body["method"]
                if method == "initialize":
                    result = {"protocolVersion": "2025-03-26"}
                elif method == "notifications/initialized":
                    return {"ok": True, "status": 202}
                elif method == "tools/list":
                    if body["params"].get("cursor"):
                        result = {"tools": [{"name": "cad_check", "description": "CAD geometry",
                                              "inputSchema": {"type": "object"}}]}
                    else:
                        result = {"tools": [], "nextCursor": "next"}
                else:
                    result = {"content": [{"type": "text", "text": "ok"}]}
                return {"ok": True, "status": 200, "headers": {"mcp-session-id": "session"},
                    "body_b64": base64.b64encode(json.dumps({"id": body["id"], "result": result}).encode()).decode()}

        session = RPCSession()
        mcp = MCPTools(session)
        found = await mcp.search("geometry")
        self.assertEqual(found["matches"][0]["name"], "cad_check")
        await mcp.call("apps", "cad_check", {})
        self.assertEqual(session.requests[-1]["headers"]["Mcp-Session-Id"], "session")
        self.assertEqual(session.requests[-1]["headers"]["MCP-Protocol-Version"], "2025-03-26")
        with self.assertRaises(ValueError):
            await mcp.call("apps", "nonexistent", {})


class StreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_tool_args_and_usage(self):
        def chunk(content=None, call=None, finish=None, usage=None):
            return Obj(usage=usage, choices=[] if usage else [Obj(
                finish_reason=finish, delta=Obj(content=content, tool_calls=[call] if call else []))])

        chunks = [chunk(call=Obj(index=0, id="call-1", function=Obj(name="bash", arguments='{"command":'))),
                  chunk(call=Obj(index=0, id=None, function=Obj(name=None, arguments='"ls","timeout_sec":1}'))),
                  chunk(finish="tool_calls"),
                  chunk(usage=Obj(prompt_tokens=42, completion_tokens=10,
                                  prompt_tokens_details=Obj(cached_tokens=20)))]

        class Stream:
            def __init__(self):
                self.items = iter(chunks)
                self.closed = False
            def __aiter__(self):
                return self
            async def __anext__(self):
                try:
                    return next(self.items)
                except StopIteration:
                    raise StopAsyncIteration
            async def close(self):
                self.closed = True

        stream = Stream()
        async def create(**kwargs):
            return stream
        model = Model.__new__(Model)
        model.output_limit = 100
        model.client = Obj(chat=Obj(completions=Obj(create=create)))
        message, usage, finish, _ = await model._stream({"messages": []})
        self.assertEqual(json.loads(message["tool_calls"][0]["function"]["arguments"])["command"], "ls")
        self.assertEqual(usage["cache_read_tokens"], 20)
        self.assertEqual(finish, "tool_calls")
        self.assertTrue(stream.closed)
        stream.items = iter([])
        with self.assertRaises(IncompleteStream):
            await model._stream({"messages": []})


if __name__ == "__main__":
    unittest.main()
