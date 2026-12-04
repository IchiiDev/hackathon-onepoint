import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import BaseModel


class Finding(BaseModel):
    id: str = "f1"
    axis: str = "accessibility"
    rule_id: str = "A11Y-IMG-ALT-WEAK"
    title: str = "Weak image alt"
    severity: str = "major"
    confidence: float = 0.6
    basis: str = "estimated"
    file: str = "page.html"
    line_start: int = 2
    line_end: int = 2
    evidence: str = "alt='image' SENSITIVE"
    explanation: str = "Weak description"
    remediation: str = "Improve alt text"
    remediation_source: str = "template"
    status: str = "candidate"
    produced_by: str = "markup_a11y_scan:tool"


class SkillResult:
    def __init__(self, findings=None, status="ok", notes="", stats=None):
        self.findings = findings or []
        self.status = status
        self.notes = notes
        self.stats = stats or {}


ROOT = Path(__file__).resolve().parents[1]
schema = types.ModuleType("core.schema")
schema.Finding, schema.SkillResult = Finding, SkillResult
schema.make_id = lambda *parts: ":".join(map(str, parts))
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    skills = {}
    for name in ("alt_text_triage", "a11y_triage", "rendered_a11y_audit", "a11y_severity", "a11y_fix"):
        spec = importlib.util.spec_from_file_location(name, ROOT / "skills" / name / "run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        skills[name] = module


class Tools:
    def __init__(self, hook_items=None):
        self.hook_items = hook_items or []

    def redact(self, text):
        return text.replace("SENSITIVE", "[redacted]")

    def read_context(self, *args):
        return "Nearby source SENSITIVE"

    def run_accessibility_audit(self, repo, settings):
        return self.hook_items


class Context:
    def __init__(self, name, finding=None, response=None, fail=False, hook_items=None):
        self.name = name
        self.axis = "accessibility"
        self.finding = finding or Finding()
        self.response = response
        self.fail = fail
        self.settings = {}
        self.requires = ["markup_a11y_scan"]
        self.repo = "."
        self.tools = Tools(hook_items)
        self.prompt_vars = None

    def findings_from(self, dependency):
        return [self.finding] if dependency in {
            "markup_a11y_scan", "a11y_triage", "rendered_a11y_audit", "a11y_severity"
        } else []

    def map(self, fn, values):
        return [fn(value) for value in values]

    def render_prompt(self, name, **kwargs):
        self.prompt_vars = kwargs
        return "prompt"

    def llm(self, prompt, schema, **kwargs):
        if self.fail:
            raise RuntimeError("model unavailable")
        return types.SimpleNamespace(data=schema(**self.response), model="test-model")


class AccessibilityModelSkillTests(unittest.TestCase):
    def test_alt_text_triage_redacts_and_suggests_guidance(self):
        ctx = Context("alt_text_triage", response={
            "verdict": "confirmed", "confidence": 0.9,
            "reason": "The text is generic", "remediation": "Describe the chart's key trend.",
        })
        result = skills["alt_text_triage"].run(ctx)
        self.assertEqual(result.findings[0].status, "confirmed")
        self.assertEqual(result.findings[0].remediation_source, "llm")
        self.assertNotIn("SENSITIVE", ctx.prompt_vars["safe_evidence"] + ctx.prompt_vars["code_context"])

    def test_alt_text_model_failure_is_counted(self):
        result = skills["alt_text_triage"].run(Context("alt_text_triage", fail=True))
        self.assertEqual((result.status, result.stats["errors"]), ("failed", 1))

    def test_a11y_triage_counts_model_errors_without_raising(self):
        ctx = Context("a11y_triage", fail=True)
        result = skills["a11y_triage"].run(ctx)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stats["errors"], 1)

    def test_rendered_audit_requires_runner_tool_and_maps_tool_result(self):
        no_tool = Context("rendered_a11y_audit")
        no_tool.tools.run_accessibility_audit = None
        self.assertEqual(skills["rendered_a11y_audit"].run(no_tool).status, "skipped")
        ctx = Context("rendered_a11y_audit", hook_items=[{
            "rule_id": "axe/label", "file": "src/form.jsx", "line_start": 8,
            "impact": "serious", "evidence": "label missing",
        }])
        result = skills["rendered_a11y_audit"].run(ctx)
        self.assertEqual((result.findings[0].severity, result.findings[0].line_start), ("critical", 8))

    def test_severity_and_fix_update_only_their_fields(self):
        severity_ctx = Context("a11y_severity", response={
            "severity": "critical", "rationale": "The only submit control is unnamed",
        })
        severity_ctx.requires = ["a11y_triage"]
        severity_result = skills["a11y_severity"].run(severity_ctx)
        self.assertEqual(severity_result.findings[0].severity, "critical")
        self.assertEqual(severity_ctx.finding.severity, "major")

        fix_ctx = Context("a11y_fix", response={"remediation": "Add a visible label to the submit control."})
        fix_ctx.requires = ["a11y_severity"]
        fixed = skills["a11y_fix"].run(fix_ctx).findings[0]
        self.assertEqual(fixed.remediation_source, "llm")
        self.assertEqual(fixed.severity, "major")

    def test_severity_and_fix_model_failures_are_counted(self):
        severity_ctx = Context("a11y_severity", fail=True)
        severity_ctx.requires = ["a11y_triage"]
        severity_result = skills["a11y_severity"].run(severity_ctx)
        self.assertEqual((severity_result.status, severity_result.stats["errors"]), ("failed", 1))

        fix_ctx = Context("a11y_fix", fail=True)
        fix_ctx.requires = ["a11y_severity"]
        fix_result = skills["a11y_fix"].run(fix_ctx)
        self.assertEqual((fix_result.status, fix_result.stats["errors"]), ("failed", 1))


if __name__ == "__main__":
    unittest.main()
