import json
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness import Agent
from workflow import inspection_request, stage_check_command, validate_record
from test_harness import FakeSession, FakeModel, answer, calls


def evidence():
    return {"facts": [{"name": "capacity", "value": 36, "unit": "kip", "source": "input.csv", "location": "row 2"}],
            "deliverables": ["output/submission.zip"], "unresolved": []}


class DraftRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def stages(self,paths):
        agent=Agent(FakeSession(),FakeModel([]));agent.required_paths=paths
        recorded=[]
        async def handoff(stage,extra,budget,deadline=None):
            recorded.append((stage,budget));return 'fixture saved',True
        async def phase(system,extra,budget,**kwargs):
            recorded.append((kwargs.get('stage'),budget));return 'fixture saved',True
        with patch.object(agent,'handoff_stage',side_effect=handoff), patch.object(agent,'phase',side_effect=phase), patch.dict(os.environ,{'EARLY_PACKAGE_CALLS':'4','STOP_AFTER_DRAFT':'0'}):
            _,complete=await agent.staged_work(52,0)
        self.assertTrue(complete)
        return recorded

    async def test_non_archive_outputs_retain_calculation_budget_without_zip_only_draft(self):
        for paths in [['/app/output/solution.py'],['/app/output/model.ifc'],
                ['/app/output/report.pdf'],['/app/output/submission.zip','/app/output/script.py']]:
            with self.subTest(paths=paths):
                self.assertEqual(await self.stages(paths),[('evidence',13),('calculation',26),('package',13)])

    async def test_archive_contract_keeps_the_checked_early_package(self):
        self.assertEqual(await self.stages(['/app/output/submission.zip']),
            [('evidence',13),('draft',4),('calculation',22),('package',13)])


class HandoffTests(unittest.TestCase):
    def test_qualitative_facts_accept_null_units_without_inventing_a_unit(self):
        record = evidence()
        record['facts'][0].update(name='governing edition', value='Standard 7, 2016 edition', unit=None)
        checked = validate_record('evidence', record)
        self.assertIsNone(checked['facts'][0]['unit'])
        self.assertEqual(checked['unresolved'], [])

    def test_missing_numeric_units_become_explicit_unresolved_issues(self):
        record = evidence()
        record['facts'][0]['unit'] = None
        checked = validate_record('evidence', record)
        self.assertEqual(record['unresolved'], [])
        self.assertIsNone(checked['facts'][0]['unit'])
        self.assertEqual(len(checked['unresolved']), 1)
        self.assertIn('facts[0] (capacity)', checked['unresolved'][0])
        self.assertIn('before calculation', checked['unresolved'][0])
        self.assertEqual(validate_record('evidence', checked), checked)

    def test_nested_or_numeric_string_values_with_missing_units_are_flagged(self):
        for value in ('36', [36, 42], {'capacity': 36}):
            with self.subTest(value=value):
                record = evidence()
                record['facts'][0]['unit'] = None
                record['facts'].append({**record['facts'][0], 'value': value})
                checked = validate_record('evidence', record)
                self.assertEqual(len(checked['unresolved']), 2)

    def test_bad_fact_fields_identify_the_actual_index(self):
        record = evidence()
        record['facts'].append({**record['facts'][0], 'unit': 5})
        with self.assertRaisesRegex(ValueError, r'facts\[1\].*unit'):
            validate_record('evidence', record)

    def test_unit_warning_is_carried_through_real_gate_and_file_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'input.csv').write_text('capacity\n36\n')
            (root / '.evidence-loop').mkdir()
            record = evidence()
            record['facts'][0]['unit'] = None
            (root / '.evidence-loop/evidence.json').write_text(json.dumps(record))
            result = subprocess.run(stage_check_command('evidence'), shell=True, cwd=root,
                                    capture_output=True, text=True, check=True)
            receipt = json.loads(result.stdout)
            self.assertTrue(receipt['ok'])
            self.assertEqual(receipt['unresolved_count'], 1)
            self.assertEqual(json.loads((root / '.evidence-loop/evidence.json').read_text()), record)

    def test_file_inventory_with_na_locations_is_not_extracted_evidence(self):
        record = {"facts": [{"name": "Criteria", "value": "criteria.pdf", "unit": "N/A",
                             "source": "criteria.pdf", "location": "N/A"}],
                  "deliverables": ["output/submission.zip"], "unresolved": []}
        with self.assertRaisesRegex(ValueError, "actual page"):
            validate_record("evidence", record)
        record["facts"][0]["location"] = "page 1"
        with self.assertRaisesRegex(ValueError, "File references alone"):
            validate_record("evidence", record)

    def test_qualitative_decision_and_file_metadata_can_accompany_real_evidence(self):
        record = evidence()
        record["facts"][0].update(name="governing edition", value="Standard 7, 2016 edition", unit="edition")
        record["facts"].append({"name": "criteria filename", "value": "criteria.pdf", "unit": "filename",
                                "source": "manifest.json", "location": "key current_criteria"})
        self.assertEqual(validate_record("evidence", record), record)

    def test_missing_value_belongs_in_unresolved(self):
        for value in (None, "unknown", ""):
            record = evidence()
            record["facts"][0]["value"] = value
            with self.assertRaisesRegex(ValueError, "extracted value"):
                validate_record("evidence", record)

    def test_values_and_source_coordinates_are_required(self):
        self.assertEqual(validate_record("evidence", evidence()), evidence())
        for bad in ({"facts": [], "deliverables": ["x"], "unresolved": []},
                    {**evidence(), "facts": [{"name": "found a document"}]}):
            with self.assertRaises(ValueError):
                validate_record("evidence", bad)

    def test_claimed_checks_must_have_boolean_outcomes(self):
        record = {"script": "calc.py", "results": ["results.csv"], "checks": [{"description": "units", "passed": "yes"}], "unresolved": []}
        with self.assertRaises(ValueError):
            validate_record("calculation", record)
        record["checks"][0]["passed"] = False
        self.assertEqual(validate_record("calculation", record), record)

    def test_gate_rejects_missing_source_and_nonfinite_json(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".evidence-loop").mkdir()
            record = root / ".evidence-loop/evidence.json"
            record.write_text(json.dumps(evidence()))
            def check():
                result = subprocess.run(stage_check_command("evidence"), shell=True, cwd=folder,
                    capture_output=True, text=True, check=True)
                return json.loads(result.stdout)
            self.assertFalse(check()["ok"])
            (root / "input.csv").write_text("capacity_kip\n36\n")
            self.assertTrue(check()["ok"])
            record.write_text(json.dumps(evidence()).replace('36,', 'NaN,'))
            self.assertFalse(check()["ok"])

    def test_large_handoff_preserves_literal_paths_and_returns_small_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "project/00_admin/Long_Actual_Source_Name_Revision2.csv"
            path.parent.mkdir(parents=True)
            path.write_text("capacity\n36\n")
            record = {"facts": [{"name": "value " + str(i), "value": i, "unit": "kip",
                "source": str(path.relative_to(root)), "location": "row " + str(i + 2)} for i in range(120)],
                "deliverables": ["output/submission.zip"], "unresolved": []}
            (root / ".evidence-loop").mkdir()
            data = json.dumps(record, indent=2)
            self.assertGreater(len(data), 12000)
            (root / ".evidence-loop/evidence.json").write_text(data)
            result = subprocess.run(stage_check_command("evidence"), shell=True, cwd=directory,
                                    capture_output=True, text=True, check=True)
            check = json.loads(result.stdout)
            self.assertTrue(check["ok"])
            self.assertNotIn("record", check)
            self.assertEqual(check["record_sha256"], hashlib.sha256(data.encode()).hexdigest())
            self.assertLess(len(result.stdout), 1500)

    def test_only_known_inspections_are_classified(self):
        self.assertTrue(inspection_request("bash", {"command": "ls -R /app"}))
        for cmd in ("python3 calculation.py", "find /app -delete", "ls /app > inventory.txt", "ls /app; touch x"):
            self.assertFalse(inspection_request("bash", {"command": cmd}))
        self.assertFalse(inspection_request("inspect_ifc", {"save_csv": "walls.csv"}))


class StageLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_draft_only_probe_also_stops_when_the_package_check_fails(self):
        session=FakeSession(); session.task['instruction']='Write your deliverable to `/app/output/submission.zip`.'
        model=FakeModel([calls(('write_file',json.dumps({'path':'.evidence-loop/evidence.json','content':json.dumps(evidence())}))),
                         answer('Evidence saved'),*[answer('Still drafting') for _ in range(8)]])
        with patch.dict(os.environ,{'STAGED_WORKFLOW':'1','MAX_MODEL_CALLS':'48','ENABLE_REVIEW':'0',
                                    'EARLY_PACKAGE_CALLS':'8','STOP_AFTER_DRAFT':'1'}):
            agent=Agent(session,model)
            with patch.object(agent,'verify_stage',return_value={'ok':True,'record':evidence()}), \
                 patch.object(agent,'verify_outputs',return_value={'ok':False,'files':[]}):
                result=await agent.run()
        self.assertIn('initial package contract was not met',result)
        starts=[json.loads(f['text'])['stage'] for f in session.frames
                if f.get('type')=='log' and '"event": "stage_start"' in f['text']]
        self.assertEqual(starts,['evidence','draft'])

    async def test_draft_only_probe_is_explicitly_incomplete_and_does_not_start_calculation(self):
        session = FakeSession()
        session.task['instruction'] = 'Write your deliverable to `/app/output/submission.zip`.'
        model = FakeModel([
            calls(('write_file',json.dumps({'path':'.evidence-loop/evidence.json','content':json.dumps(evidence())}))),
            answer('Evidence saved'),
            calls(('write_file',json.dumps({'path':'output/submission.zip','content':'synthetic draft'}))),
            answer('Initial draft saved')])
        with patch.dict(os.environ, {'STAGED_WORKFLOW':'1','MAX_MODEL_CALLS':'48','ENABLE_REVIEW':'0',
                                     'EARLY_PACKAGE_CALLS':'8','STOP_AFTER_DRAFT':'1'}):
            agent = Agent(session,model)
            with patch.object(agent,'verify_stage',return_value={'ok':True,'record':evidence()}), \
                 patch.object(agent,'verify_outputs',return_value={'ok':True}):
                result = await agent.run()
        self.assertIn('Incomplete:',result)
        self.assertIn('calculation, refinement and review were not performed',result)
        starts = [json.loads(f['text'])['stage'] for f in session.frames
                  if f.get('type')=='log' and '"event": "stage_start"' in f['text']]
        self.assertEqual(starts,['evidence','draft'])

    async def test_early_package_survives_later_calculation_provider_failure(self):
        class BrokenCalculation(FakeModel):
            async def complete(self, messages, tools):
                if len(self.inputs) == 4:
                    raise ConnectionError("synthetic provider failure")
                return await super().complete(messages, tools)

        session = FakeSession()
        session.task["instruction"] = 'Write your deliverable to `/app/output/submission.zip`.'
        model = BrokenCalculation([
            calls(("write_file", json.dumps({"path": ".evidence-loop/evidence.json", "content": json.dumps(evidence())}))),
            answer("Evidence saved"),
            calls(("write_file", json.dumps({"path": "output/submission.zip", "content": "synthetic draft results"}))),
            answer("First version saved")])
        with patch.dict(os.environ, {"STAGED_WORKFLOW": "1", "ENABLE_REVIEW": "0",
                                     "MAX_MODEL_CALLS": "48", "EARLY_PACKAGE_CALLS": "8"}):
            agent = Agent(session, model)
            with patch.object(agent, "verify_stage", return_value={"ok": True, "record": evidence()}), \
                 patch.object(agent, "verify_outputs", return_value={"ok": True}):
                result = await agent.run()
        starts = [json.loads(f["text"]) for f in session.frames
                  if f.get("type") == "log" and '"event": "stage_start"' in f["text"]]
        self.assertEqual([s["stage"] for s in starts], ["evidence", "draft", "calculation"])
        self.assertEqual(session.files["/app/output/submission.zip"], "synthetic draft results")
        self.assertIn("Incomplete: calculation", result)
        self.assertIn("ConnectionError", result)
        self.assertIn("First version saved", agent.stage_records["draft"]["summary"])
        self.assertEqual([s["call_budget"] for s in starts], [12, 8, 16])

    async def test_evidence_checkpoint_is_required_before_truncation_and_survives_recovery(self):
        class TruncatedModel(FakeModel):
            async def complete(self, messages, tools):
                reply = await super().complete(messages, tools)
                return (*reply[:2], "length", reply[3]) if len(self.inputs) == 8 else reply

        state = dict(contract="output/report.zip", evidence="criteria.csv row 2: capacity 36 kip",
                     progress="Use saved source values", checks="Source read", open_issues="none")
        model = TruncatedModel([
            *[calls(("read_file", json.dumps({"path": "criteria.csv"}))) for _ in range(6)],
            calls(("checkpoint", json.dumps(state))),
            calls(("write_file", json.dumps({"path": "partial.json", "content": "discard"}))),
            answer("Evidence saved")])
        agent = Agent(FakeSession(), model)
        with patch.object(agent, "verify_stage", return_value={"ok": True, "record": evidence()}):
            _, complete = await agent.phase("system", "evidence instructions", 14, stage="evidence")
        self.assertTrue(complete)
        self.assertEqual([t["function"]["name"] for t in model.toolsets[6]], ["checkpoint"])
        self.assertIn("criteria.csv row 2: capacity 36 kip", model.inputs[8][1]["content"])
        self.assertNotIn("/app/partial.json", agent.session.files)

    async def test_verified_handoff_is_transferred_by_file_and_hash_checked(self):
        session = FakeSession()
        record = evidence()
        data = json.dumps(record)
        session.files["/app/.evidence-loop/evidence.json"] = data
        async def execute(command, timeout_sec=30):
            return {"exit_code": 0, "output": json.dumps({"ok": True, "record_path": ".evidence-loop/evidence.json",
                "record_sha256": hashlib.sha256(data.encode()).hexdigest()})}
        session.exec = execute
        agent = Agent(session, FakeModel([]))
        self.assertEqual((await agent.verify_stage("evidence"))["record"], record)
        session.files["/app/.evidence-loop/evidence.json"] = data + " "
        self.assertFalse((await agent.verify_stage("evidence"))["ok"])

    async def test_gate_repair_uses_reserved_calls_without_increasing_stage_budget(self):
        session = FakeSession()
        bad, good = evidence(), evidence()
        bad["facts"][0]["source"] = "abbreviated.csv"
        good["facts"][0]["source"] = "actual_input_full_name.csv"
        def write(record):
            return calls(("write_file", json.dumps({"path": ".evidence-loop/evidence.json", "content": json.dumps(record)})))
        model = FakeModel([write(bad), *[answer("Ready") for _ in range(5)], write(good), answer("Repaired")])
        agent = Agent(session, model)
        async def gate(stage):
            record = json.loads(session.files["/app/.evidence-loop/evidence.json"])
            if record["facts"][0]["source"] != "actual_input_full_name.csv":
                return {"ok": False, "error": "Missing source abbreviated.csv"}
            return {"ok": True, "record": record}
        with patch.object(agent, "verify_stage", new=gate):
            _, complete = await agent.handoff_stage("evidence", "stage instructions", 8)
        self.assertTrue(complete)
        self.assertEqual(agent.calls, 8)
        self.assertIn("Missing source abbreviated.csv", model.inputs[6][1]["content"])
        self.assertEqual(agent.stage_records["evidence"]["facts"][0]["source"], "actual_input_full_name.csv")

    async def test_reserved_repair_does_not_retry_a_provider_error(self):
        class Broken:
            async def complete(self, messages, tools):
                raise ConnectionError("test")
        agent = Agent(FakeSession(), Broken())
        _, complete = await agent.handoff_stage("evidence", "", 8)
        self.assertFalse(complete)
        self.assertEqual(agent.calls, 1)

    async def test_seventh_call_read_of_saved_evidence_needs_no_eighth_summary(self):
        session = FakeSession()
        model = FakeModel([
            calls(("bash", json.dumps({"command": "ls /app", "timeout_sec": 1}))),
            *[calls(("read_file", json.dumps({"path": name}))) for name in ("manifest.json", "criteria.json", "cases.csv")],
            calls(("bash", json.dumps({"command": "mkdir -p .evidence-loop", "timeout_sec": 1}))),
            calls(("write_file", json.dumps({"path": ".evidence-loop/evidence.json", "content": json.dumps(evidence())}))),
            calls(("read_file", json.dumps({"path": ".evidence-loop/evidence.json"})))])
        agent = Agent(session, model)
        async def gate(stage):
            record = json.loads(session.files["/app/.evidence-loop/evidence.json"])
            return {"ok": True, "record": validate_record(stage, record)}
        with patch.object(agent, "verify_stage", new=gate):
            _, complete = await agent.phase("system", "", 7, stage="evidence")
        self.assertTrue(complete)
        self.assertEqual(agent.calls, 7)
        self.assertEqual(agent.stage_records["evidence"], evidence())

    async def test_budget_boundary_rejects_an_invalid_handoff(self):
        session = FakeSession()
        model = FakeModel([calls(("write_file", json.dumps({"path": ".evidence-loop/evidence.json", "content": "{}"})))])
        agent = Agent(session, model)
        async def gate(stage):
            return {"ok": False, "error": "facts missing"}
        with patch.object(agent, "verify_stage", new=gate):
            _, complete = await agent.phase("system", "", 1, stage="evidence")
        self.assertFalse(complete)
        self.assertFalse(agent.stage_records)
        self.assertIn("facts missing", agent.stop_reason)

    async def test_package_written_on_last_turn_is_checked_without_extra_summary(self):
        session = FakeSession()
        session.task["instruction"] = 'Write your deliverable to `/app/output/submission.zip`.'
        model = FakeModel([calls(("write_file", json.dumps({"path": "output/submission.zip", "content": "archive bytes"})))])
        agent = Agent(session, model)
        async def check():
            return {"ok": True, "scope": "Test substitutes basic archive validation"}
        with patch.object(agent, "verify_outputs", new=check):
            _, complete = await agent.phase("system", "", 1, stage="package")
        self.assertTrue(complete)
        self.assertEqual(agent.calls, 1)

    async def test_boundary_gate_cannot_mask_a_provider_error(self):
        class BrokenModel:
            async def complete(self, messages, tools):
                raise ConnectionError("test failure")
        agent = Agent(FakeSession(), BrokenModel())
        checked = []
        async def gate(stage):
            checked.append(stage)
            return {"ok": True, "record": evidence()}
        with patch.object(agent, "verify_stage", new=gate):
            _, complete = await agent.phase("system", "", 1, stage="evidence")
        self.assertFalse(complete)
        self.assertEqual(checked, [])
        self.assertIn("ConnectionError", agent.stop_reason)

    async def test_repeated_inventory_is_blocked_and_run_stops_early(self):
        session = FakeSession()
        model = FakeModel([calls(("bash", json.dumps({"command": "ls /app", "timeout_sec": 1})))] * 6)
        agent = Agent(session, model)
        agent.inspection_repeat_limit = 2
        _, complete = await agent.phase("system", "", 8, stage="evidence")
        self.assertFalse(complete)
        self.assertEqual(len(session.commands), 2)
        self.assertEqual(agent.calls, 5)
        self.assertIn("stopped early", agent.stop_reason)

    async def test_missing_evidence_stops_before_calculation(self):
        session = FakeSession()
        model = FakeModel([answer("I found the files")] * 3)
        with patch.dict(os.environ, {"STAGED_WORKFLOW": "1", "ENABLE_REVIEW": "0", "MAX_MODEL_CALLS": "12"}):
            agent = Agent(session, model)
            async def missing(stage):
                return {"ok": False, "error": "missing handoff"}
            with patch.object(agent, "verify_stage", new=missing):
                result = await agent.run()
        self.assertIn("evidence stage incomplete", result)
        starts = [json.loads(f["text"])["stage"] for f in session.frames
                  if f.get("type") == "log" and '"event": "stage_start"' in f["text"]]
        self.assertEqual(starts, ["evidence"])

    async def test_fresh_stages_receive_saved_values_and_files_are_required(self):
        session = FakeSession()
        calc = {"script": "calc.py", "results": ["results.csv"],
                "checks": [{"description": "computed capacity", "passed": True}], "unresolved": []}
        def write(path, text):
            return ("write_file", json.dumps({"path": path, "content": text}))
        model = FakeModel([
            calls(write(".evidence-loop/evidence.json", json.dumps(evidence()))), answer("Evidence saved"),
            calls(write("calc.py", "print(36)"), write("results.csv", "36\n"),
                  write(".evidence-loop/calculation_check.json", json.dumps(calc))), answer("Computed"),
            calls(write("memo.md", "capacity 36 kip")), answer("Packaged")])
        with patch.dict(os.environ, {"STAGED_WORKFLOW": "1", "ENABLE_REVIEW": "0", "MAX_MODEL_CALLS": "12"}):
            agent = Agent(session, model)
            async def gate(stage):
                filename = "evidence" if stage == "evidence" else "calculation_check"
                path = "/app/.evidence-loop/" + filename + ".json"
                record = json.loads(session.files[path])
                validate_record(stage, record)
                return {"ok": True, "record": record}
            with patch.object(agent, "verify_stage", new=gate):
                result = await agent.run()
        self.assertIn("Packaged", result)
        self.assertEqual(agent.stage_records["evidence"]["facts"][0]["value"], 36)
        self.assertEqual(len(model.inputs[2]), 2)
        self.assertFalse(any(message["role"] in ("tool", "assistant") for message in model.inputs[4]))
        self.assertIn('"value": 36', model.inputs[2][1]["content"])
        self.assertIn('"script": "calc.py"', model.inputs[4][1]["content"])
        self.assertEqual(session.files["/app/memo.md"], "capacity 36 kip")


if __name__ == "__main__":
    unittest.main()
