import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

from completion import declared_archive_members, explicit_output_paths, has_unparsed_tool_call, output_check_command, tool_arguments


class CompletionTests(unittest.TestCase):
    def test_bad_arguments_are_not_executed_and_history_remains_strict_json(self):
        for arguments in ("", '{"command":', "[]", '{"timeout_sec":NaN}'):
            with self.subTest(arguments=arguments):
                call = {"id": "bad", "type": "function", "function": {
                    "name": "bash", "arguments": arguments}}
                with self.assertRaisesRegex(ValueError, "request not executed"):
                    tool_arguments(call)
                self.assertEqual(json.loads(call["function"]["arguments"]), {})

    def test_valid_tool_arguments_are_preserved(self):
        arguments = '{"command":"ls /app","timeout_sec":120}'
        call = {"function": {"name": "bash", "arguments": arguments}}
        self.assertEqual(tool_arguments(call), {"command": "ls /app", "timeout_sec": 120})
        self.assertEqual(call["function"]["arguments"], arguments)

    def test_explicit_paths_ignore_inputs_and_keep_quoted_spaces(self):
        text = ('Read `/app/source.csv`. Write your deliverable to `/app/output/submission.zip`.\n'
                'Save the report as "/app/output/final memo.pdf".')
        self.assertEqual(explicit_output_paths(text), ["/app/output/submission.zip", "/app/output/final memo.pdf"])

    def test_application_tasks_do_not_get_invented_output_paths(self):
        self.assertEqual(explicit_output_paths("Review the application records and update its status."), [])
        self.assertEqual(explicit_output_paths("Read /app/input.csv and inspect /app/output/."), [])

    def test_gemma_control_tokens_are_not_natural_language_completion(self):
        self.assertTrue(has_unparsed_tool_call('<|channel>call:bash{command:<|"|>ls<|"|>}<tool_call|>'))
        self.assertTrue(has_unparsed_tool_call('<|tool_call>call:read_file{path:<|"|>/app/a<|"|>}<tool_call|>'))
        self.assertFalse(has_unparsed_tool_call("Wrote the verified calculation report to /app/report.pdf."))

    def check(self, paths, members=None):
        result = subprocess.run(output_check_command([str(path) for path in paths], members),
                                shell=True, check=True, capture_output=True, text=True)
        return json.loads(result.stdout)

    def test_declared_members_come_from_handoff_without_invented_names(self):
        paths = ['/app/output/submission.zip']
        self.assertEqual(declared_archive_members(paths, {'deliverables':['output/submission.zip']}), {})
        record = {'deliverables':['output/submission.zip','output/results.csv','memo.md','memo.md']}
        self.assertEqual(declared_archive_members(paths, record), {paths[0]:['results.csv','memo.md']})
        self.assertEqual(declared_archive_members(paths+['/app/other.zip'], record), {})

    def test_member_names_in_prose_are_not_mistaken_for_one_long_filename(self):
        paths=['/app/output/submission.zip']
        record={'deliverables':['output/submission.zip containing results.csv (2 rows), memo.md']}
        self.assertEqual(declared_archive_members(paths,record),{paths[0]:['results.csv','memo.md']})
        record={'deliverables':['bundle.zip containing "final memo.pdf", results.csv']}
        self.assertEqual(declared_archive_members(paths,record),{paths[0]:['final memo.pdf','results.csv']})
        record={'deliverables':['output/submission.zip','output/final memo.pdf']}
        self.assertEqual(declared_archive_members(paths,record),{paths[0]:['final memo.pdf']})

    def test_valid_zip_with_missing_or_empty_declared_members_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory)/'submission.zip'
            expected = {str(archive):['results.csv','memo.md']}
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('results.csv','case,demand_kip\nA,30\n')
            result = self.check([archive], expected)
            self.assertFalse(result['ok'])
            self.assertEqual(result['files'][0]['missing_members'], ['memo.md'])
            with zipfile.ZipFile(archive,'a') as z: z.writestr('memo.md','')
            self.assertEqual(self.check([archive], expected)['files'][0]['empty_members'], ['memo.md'])
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('results.csv','case,demand_kip\nA,30\n')
                z.writestr('memo.md','Actual synthetic calculation, units kip.')
            self.assertTrue(self.check([archive], expected)['ok'])

    def test_missing_and_empty_files_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.md"
            empty = Path(directory) / "empty.md"
            empty.touch()
            result = self.check([missing, empty])
        self.assertFalse(result["ok"])
        self.assertEqual([item["reason"] for item in result["files"]], ["missing file", "empty file"])

    def test_invalid_and_empty_archives_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            invalid = Path(directory) / "bad.zip"
            invalid.write_text("not an archive")
            empty = Path(directory) / "empty.zip"
            with zipfile.ZipFile(empty, "w"):
                pass
            result = self.check([invalid, empty])
        self.assertFalse(result["ok"])
        self.assertEqual(result["files"][0]["reason"], "BadZipFile")
        self.assertIn("no nonempty files", result["files"][1]["reason"])

    def test_valid_nonempty_archive_passes_only_basic_file_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "submission.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("memo.md", "A draft with actual content")
            result = self.check([archive])
        self.assertTrue(result["ok"])
        self.assertEqual(result["files"][0]["archive_files"], 1)
        self.assertIn("engineering content is not validated", result["scope"])


if __name__ == "__main__":
    unittest.main()
