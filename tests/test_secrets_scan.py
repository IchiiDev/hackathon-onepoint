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
        "secrets_scan", Path(__file__).resolve().parents[1] / "skills/secrets_scan/run.py"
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
        return text.replace("aB3dE5fG", "[redacted]")


class SecretsScanTests(unittest.TestCase):
    def scan(self, content):
        ctx = types.SimpleNamespace(
            name="secrets_scan",
            axis="security",
            settings={"rules": [
                {"rule_id": "SECRET", "title": "Possible credential",
                 "regex": r"API_KEY=([A-Za-z0-9]+)", "min_entropy": 3.0}
            ]},
            tools=Tools(content),
        )
        return scanner.run(ctx)

    def test_entropy_filter_location_and_redaction(self):
        result = self.scan({"settings.py": "API_KEY=aaaaaa\nAPI_KEY=aB3dE5fG\n"})
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.stats["skipped_low_entropy"], 1)
        self.assertEqual([(f.file, f.line_start) for f in result.findings], [("settings.py", 2)])
        self.assertNotIn("aB3dE5fG", result.findings[0].evidence)

    def test_no_configured_rules_skips(self):
        ctx = types.SimpleNamespace(settings={"rules": []})
        self.assertEqual(scanner.run(ctx).status, "skipped")


if __name__ == "__main__":
    unittest.main()
