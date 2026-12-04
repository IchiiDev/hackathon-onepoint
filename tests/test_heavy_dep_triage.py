import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import BaseModel
from test_asset_weight_scan import SkillResult

schema = types.ModuleType("core.schema")
schema.Finding = object
schema.SkillResult = SkillResult
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    spec = importlib.util.spec_from_file_location("heavy_triage", Path(__file__).resolve().parents[1] / "skills/heavy_dep_triage/run.py")
    triage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(triage)


class Finding(BaseModel):
    id: str = "f1"
    status: str = "candidate"
    confidence: float = 0.5
    evidence: str = "SECRET"
    explanation: str = "Candidate"
    produced_by: str = "scan"
    file: str = "package.json"
    line_start: int = 1


class Context:
    name = "heavy_dep_triage"
    requires = ["heavy_deps_scan", "unused_deps_scan"]
    settings = {"context_lines": 3}

    def __init__(self, finding=None, verdict="confirmed", fail=False):
        self.finding, self.verdict, self.fail = finding, verdict, fail
        self.tools = types.SimpleNamespace(redact=lambda s: s.replace("SECRET", "[redacted]"),
                                           read_context=lambda *args: "SECRET context")

    def findings_from(self, dependency):
        return [self.finding] if dependency == "heavy_deps_scan" and self.finding else []

    def map(self, fn, values):
        return [fn(value) for value in values]

    def render_prompt(self, name, **kwargs):
        assert "SECRET" not in kwargs["safe_evidence"] + kwargs["code_context"]
        return "prompt"

    def llm(self, prompt, schema, **kwargs):
        if self.fail:
            raise RuntimeError("model unavailable")
        return types.SimpleNamespace(data=schema(verdict=self.verdict, confidence=0.9, reason="Checked usage"), model="test")


class HeavyDepTriageTests(unittest.TestCase):
    def test_confirmed_updates_finding(self):
        result = triage.run(Context(Finding()))
        self.assertEqual((result.findings[0].status, result.findings[0].confidence), ("confirmed", 0.9))
        self.assertEqual(result.findings[0].evidence, "[redacted]")

    def test_dismissed_inverts_confidence(self):
        result = triage.run(Context(Finding(), "dismissed"))
        self.assertAlmostEqual(result.findings[0].confidence, 0.1)

    def test_uncertain_keeps_original_confidence(self):
        result = triage.run(Context(Finding(), "uncertain"))
        self.assertEqual(result.findings[0].confidence, 0.5)

    def test_empty_and_model_failure(self):
        self.assertEqual(triage.run(Context()).status, "skipped")
        self.assertEqual(triage.run(Context(Finding(), fail=True)).status, "failed")


if __name__ == "__main__":
    unittest.main()
