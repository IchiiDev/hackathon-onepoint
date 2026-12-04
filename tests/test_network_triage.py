import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import BaseModel
from test_asset_weight_scan import SkillResult

schema = types.ModuleType("core.schema")
schema.Finding, schema.SkillResult = object, SkillResult
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    spec = importlib.util.spec_from_file_location("network_triage", Path(__file__).resolve().parents[1] / "skills/network_triage/run.py")
    triage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(triage)


class Finding(BaseModel):
    id: str = "n1"
    status: str = "candidate"
    confidence: float = 0.5
    evidence: str = "fetch(SECRET)"
    explanation: str = "Possible repeat"
    remediation: str = "Original"
    remediation_source: str = "template"
    produced_by: str = "network_patterns_scan:tool"
    file: str = "app.js"
    line_start: int = 2


class Context:
    name = "network_triage"
    settings = {"context_lines": 3}

    def __init__(self, finding=None, verdict="confirmed", fail=False):
        self.finding, self.verdict, self.fail = finding, verdict, fail
        self.tools = types.SimpleNamespace(redact=lambda text: text.replace("SECRET", "[redacted]"),
                                           read_context=lambda *args: "for (;;) fetch(SECRET)")

    def findings_from(self, name):
        return [self.finding] if self.finding else []

    def map(self, fn, values):
        return [fn(value) for value in values]

    def render_prompt(self, name, **kwargs):
        assert "SECRET" not in kwargs["safe_evidence"] + kwargs["code_context"]
        return "prompt"

    def llm(self, prompt, schema, **kwargs):
        if self.fail:
            raise RuntimeError("model unavailable")
        return types.SimpleNamespace(data=schema(verdict=self.verdict, confidence=0.9,
            reason="Loop is repeated", remediation="Batch requests"), model="test")


class NetworkTriageTests(unittest.TestCase):
    def test_confirmed_uses_safe_remediation(self):
        result = triage.run(Context(Finding()))
        self.assertEqual(result.findings[0].remediation, "Batch requests")
        self.assertEqual(result.findings[0].remediation_source, "llm")

    def test_dismissed_keeps_original_remediation(self):
        result = triage.run(Context(Finding(), "dismissed"))
        self.assertEqual(result.findings[0].remediation, "Original")
        self.assertAlmostEqual(result.findings[0].confidence, 0.1)

    def test_uncertain_keeps_confidence(self):
        self.assertEqual(triage.run(Context(Finding(), "uncertain")).findings[0].confidence, 0.5)

    def test_empty_and_failure(self):
        self.assertEqual(triage.run(Context()).status, "skipped")
        self.assertEqual(triage.run(Context(Finding(), fail=True)).status, "failed")


if __name__ == "__main__":
    unittest.main()
