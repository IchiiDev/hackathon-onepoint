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
    spec = importlib.util.spec_from_file_location("asset_triage", Path(__file__).resolve().parents[1] / "skills/asset_triage/run.py")
    triage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(triage)


class Finding(BaseModel):
    id: str = "a1"
    status: str = "candidate"
    confidence: float = 0.6
    evidence: str = "size SECRET"
    explanation: str = "Large image"
    remediation: str = "Original suggestion"
    remediation_source: str = "template"
    produced_by: str = "asset_weight_scan:tool"
    file: str = "hero.png"


class Context:
    name = "asset_triage"
    settings = {}

    def __init__(self, finding=None, verdict="confirmed", fail=False):
        self.finding, self.verdict, self.fail = finding, verdict, fail
        self.tools = types.SimpleNamespace(redact=lambda text: text.replace("SECRET", "[redacted]"))

    def findings_from(self, name):
        return [self.finding] if self.finding else []

    def map(self, fn, values):
        return [fn(value) for value in values]

    def render_prompt(self, name, **kwargs):
        assert "SECRET" not in kwargs["safe_evidence"]
        return "prompt"

    def llm(self, prompt, schema, **kwargs):
        if self.fail:
            raise RuntimeError("model unavailable")
        return types.SimpleNamespace(data=schema(verdict=self.verdict, confidence=0.8,
            reason="Visual use checked", remediation="Export smaller version"), model="test")


class AssetTriageTests(unittest.TestCase):
    def test_confirmed_updates_remediation(self):
        result = triage.run(Context(Finding()))
        self.assertEqual(result.findings[0].remediation_source, "llm")
        self.assertEqual(result.findings[0].evidence, "size [redacted]")

    def test_uncertain_keeps_original_remediation(self):
        result = triage.run(Context(Finding(), "uncertain"))
        self.assertEqual(result.findings[0].remediation, "Original suggestion")
        self.assertEqual(result.findings[0].confidence, 0.6)

    def test_empty_and_failure(self):
        self.assertEqual(triage.run(Context()).status, "skipped")
        self.assertEqual(triage.run(Context(Finding(), fail=True)).status, "failed")


if __name__ == "__main__":
    unittest.main()
