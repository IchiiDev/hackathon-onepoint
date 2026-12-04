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
        "config_scan", Path(__file__).resolve().parents[1] / "skills/config_scan/run.py"
    )
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class Tools:
    def __init__(self, content):
        self.content = content

    def iter_files(self, **kwargs):
        return iter(map(Path, self.content))

    def read_lines(self, path):
        return self.content[str(path)].splitlines()

    def redact(self, text):
        return text


class ConfigScanTests(unittest.TestCase):
    def scan(self, content, rules):
        ctx = types.SimpleNamespace(
            name="config_scan", axis="security", settings={"rules": rules}, tools=Tools(content)
        )
        return scanner.run(ctx)

    def test_file_and_line_rules_are_applied(self):
        result = self.scan(
            {"Dockerfile": "FROM app:latest\nUSER root\n", "app.py": "DEBUG = True\n"},
            [
                {"rule_id": "ROOT", "title": "root user", "file_regex": r"Dockerfile",
                 "regex": r"^\s*USER root"},
                {"rule_id": "DEBUG", "title": "debug", "regex": r"DEBUG\s*=\s*True",
                 "stop_after_first_match": True},
            ],
        )
        self.assertEqual([(f.rule_id, f.file, f.line_start) for f in result.findings],
                         [("ROOT", "Dockerfile", 2), ("DEBUG", "app.py", 1)])

    def test_no_rules_skips(self):
        result = self.scan({"app.py": "DEBUG = True"}, [])
        self.assertEqual(result.status, "skipped")
        self.assertEqual(result.findings, [])


if __name__ == "__main__":
    unittest.main()
