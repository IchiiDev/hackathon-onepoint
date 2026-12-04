import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import BaseModel


class Finding(BaseModel):
    id: str
    status: str = "candidate"
    confidence: float = 0.6
    evidence: str = "user input"
    explanation: str = "Entry point"
    remediation: str = "Original fix"
    remediation_source: str = "template"
    produced_by: str = "input_surface_mapper:tool"
    rule_id: str = "SURF-ENTRY-001"
    file: str = "api.py"
    line_start: int = 4
    line_end: int = 4
    severity: str = "minor"
    basis: str = "measured"
    axis: str = "security"


class SkillResult:
    def __init__(self, findings=None, status="ok", notes="", stats=None):
        self.findings = findings or []
        self.status = status
        self.notes = notes
        self.stats = stats or {}


schema_module = types.ModuleType("core.schema")
schema_module.Finding, schema_module.SkillResult = Finding, SkillResult
schema_module.make_id = lambda *parts: ":".join(map(str, parts))
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema_module}):
    validation_spec = importlib.util.spec_from_file_location(
        "input_validation_review",
        Path(__file__).resolve().parents[1] / "skills/input_validation_review/run.py",
    )
    validation = importlib.util.module_from_spec(validation_spec)
    validation_spec.loader.exec_module(validation)
    severity_spec = importlib.util.spec_from_file_location(
        "severity_and_fix",
        Path(__file__).resolve().parents[1] / "skills/severity_and_fix/run.py",
    )
    severity = importlib.util.module_from_spec(severity_spec)
    severity_spec.loader.exec_module(severity)


class Tools:
    def read_context(self, *args):
        return "handler(user_input)"

    def redact(self, text):
        return text


class ReviewContext:
    name = "input_validation_review"
    axis = "security"
    requires = ["input_surface_mapper"]
    settings = {}

    def __init__(self, response=None, fail=False):
        self.finding = Finding(id="entry-1")
        self.response = response
        self.fail = fail
        self.tools = Tools()

    def findings_from(self, dependency):
        return [self.finding] if dependency == "input_surface_mapper" else []

    def map(self, fn, values):
        return [fn(value) for value in values]

    def render_prompt(self, *args, **kwargs):
        return "review"

    def llm(self, prompt, schema, **kwargs):
        if self.fail:
            raise RuntimeError("model unavailable")
        return types.SimpleNamespace(data=schema(**self.response), model="test-model")


class SeverityContext:
    name = "severity_and_fix"
    requires = ["input_validation_review"]
    settings = {}

    def __init__(self, fail=False):
        self.finding = Finding(id="finding-1")
        self.fail = fail
        self.tools = Tools()

    def findings_from(self, dependency):
        return [self.finding] if dependency == "input_validation_review" else []

    def map(self, fn, values):
        return [fn(value) for value in values]

    def render_prompt(self, *args, **kwargs):
        return "severity"

    def llm(self, prompt, schema, **kwargs):
        if self.fail:
            raise RuntimeError("model unavailable")
        return types.SimpleNamespace(
            data=schema(severity="major", remediation="Validate input", rationale="External input"),
            model="test-model",
        )


class ModelReviewSkillTests(unittest.TestCase):
    def test_validation_gap_emits_estimated_finding(self):
        ctx = ReviewContext({"missing_validation": True, "reason": "No schema found"})
        result = validation.run(ctx)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.stats["validation_gaps"], 1)
        self.assertEqual(result.findings[0].basis, "estimated")
        self.assertEqual(result.findings[0].rule_id, "VAL-INPUT-001")

    def test_validation_model_failure_is_counted(self):
        result = validation.run(ReviewContext(fail=True))
        self.assertEqual((result.status, result.stats["errors"]), ("failed", 1))

    def test_severity_review_updates_only_touched_finding(self):
        ctx = SeverityContext()
        result = severity.run(ctx)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.findings[0].severity, "major")
        self.assertEqual(result.findings[0].remediation_source, "llm")
        self.assertEqual(ctx.finding.severity, "minor")

    def test_severity_model_failure_is_counted(self):
        result = severity.run(SeverityContext(fail=True))
        self.assertEqual((result.status, result.stats["errors"]), ("failed", 1))


if __name__ == "__main__":
    unittest.main()
