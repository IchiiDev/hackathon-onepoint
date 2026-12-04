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
    spec = importlib.util.spec_from_file_location("hot_path", Path(__file__).resolve().parents[1] / "skills/hot_path_review/run.py")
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
        return text.replace("SECRET", "[redacted]")


class Context:
    name = "hot_path_review"
    axis = "green_it"

    def __init__(self, content, issues, settings=None):
        self.tools = Tools(content)
        self.issues = issues
        self.settings = settings or {}
        self.prompts = []

    def map(self, fn, items):
        return [fn(item) for item in items]

    def render_prompt(self, name, **kwargs):
        self.prompts.append(kwargs)
        return kwargs["code"]

    def llm(self, prompt, schema):
        return types.SimpleNamespace(data=schema(issues=self.issues), model="test-model")


class HotPathTests(unittest.TestCase):
    def test_grounded_finding_and_redaction(self):
        ctx = Context({"main.py": "for item in items: # SECRET\n    compute(item)"},
                      [{"line": 1, "title": "Repeated work", "explanation": "Cache SECRET", "remediation": "Memoize", "confidence": 0.9}])
        result = scanner.run(ctx)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.stats["reviews"], 1)
        self.assertEqual((result.findings[0].line_start, result.findings[0].basis), (1, "estimated"))
        self.assertNotIn("SECRET", ctx.prompts[0]["code"] + result.findings[0].explanation)

    def test_rejects_invented_line_and_low_confidence(self):
        ctx = Context({"main.py": "for x in xs:\n    pass"},
                      [{"line": 100, "title": "x", "explanation": "x", "remediation": "x", "confidence": 0.9}])
        self.assertEqual(scanner.run(ctx).findings, [])
        ctx.issues[0]["line"] = 1
        ctx.issues[0]["confidence"] = 0.1
        self.assertEqual(scanner.run(ctx).findings, [])

    def test_review_budget_and_empty_source(self):
        ctx = Context({"main.py": "for x in xs:\n    pass\n" * 10}, [], {"max_reviews": 1})
        self.assertEqual(scanner.run(ctx).stats["reviews"], 1)
        self.assertEqual(scanner.run(Context({"main.py": "pass"}, [])).status, "skipped")

    def test_invalid_settings(self):
        ctx = Context({}, [], {"max_reviews": 0})
        self.assertEqual(scanner.run(ctx).status, "failed")


if __name__ == "__main__":
    unittest.main()
