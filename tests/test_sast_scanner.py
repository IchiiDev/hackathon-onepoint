import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_asset_weight_scan import Finding, SkillResult

schema = types.ModuleType("core.schema")
schema.Finding, schema.SkillResult = Finding, SkillResult
schema.make_id = lambda *parts: ":".join(map(str, parts))
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    spec = importlib.util.spec_from_file_location(
        "sast_scanner", Path(__file__).resolve().parents[1] / "skills/sast_scanner/run.py"
    )
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class Tools:
    def __init__(self, content, semgrep_items=None):
        self.content = content
        self.semgrep_items = semgrep_items or []

    def iter_files(self, **kwargs):
        return iter(map(Path, self.content))

    def read_lines(self, path):
        return self.content[str(path)].splitlines()

    def redact(self, text):
        return text

    def run_semgrep(self, repo, settings):
        return self.semgrep_items


class SastScannerTests(unittest.TestCase):
    def test_rule_match_and_tool_duplicate_are_emitted_once(self):
        tools = Tools({"app.py": "dangerous_call(user_input)\n"}, [
            {"file": "app.py", "line": 1, "rule_id": "SAST-001", "title": "Unsafe call"}
        ])
        ctx = types.SimpleNamespace(
            name="sast_scanner", axis="security", repo=".",
            settings={"rules": [
                {"rule_id": "SAST-001", "title": "Unsafe call", "regex": r"dangerous_call"}
            ]},
            tools=tools,
            log=lambda message: None,
        )
        result = scanner.run(ctx)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.findings), 1)
        self.assertEqual((result.findings[0].file, result.findings[0].line_start), ("app.py", 1))

    def test_empty_rules_skips(self):
        ctx = types.SimpleNamespace(settings={"rules": []})
        self.assertEqual(scanner.run(ctx).status, "skipped")


if __name__ == "__main__":
    unittest.main()
