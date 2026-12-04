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
    health_spec = importlib.util.spec_from_file_location(
        "dependency_health", Path(__file__).resolve().parents[1] / "skills/dependency_health/run.py"
    )
    health = importlib.util.module_from_spec(health_spec)
    health_spec.loader.exec_module(health)
    vuln_spec = importlib.util.spec_from_file_location(
        "dependency_vuln_scan", Path(__file__).resolve().parents[1] / "skills/dependency_vuln_scan/run.py"
    )
    vuln = importlib.util.module_from_spec(vuln_spec)
    vuln_spec.loader.exec_module(vuln)


class Tools:
    def __init__(self, content, osv_items=None):
        self.content = content
        self.osv_items = osv_items or []

    def iter_files(self, **kwargs):
        return iter(map(Path, self.content))

    def read_lines(self, path):
        return self.content[str(path)].splitlines()

    def redact(self, text):
        return text

    def run_osv_scanner(self, repo, settings):
        return self.osv_items


class DependencyScanTests(unittest.TestCase):
    def test_health_is_disabled_without_network(self):
        ctx = types.SimpleNamespace(settings={}, tools=Tools({}))
        self.assertEqual(health.run(ctx).status, "skipped")

    def test_health_finds_deprecated_package_without_live_network(self):
        ctx = types.SimpleNamespace(
            name="dependency_health", axis="security", settings={"allow_network": True},
            tools=Tools({"package.json": '{"dependencies":{"old-lib":"1.0"}}'}),
        )
        with patch.object(health, "_check_npm_health", return_value=(True, "deprecated")) as check:
            result = health.run(ctx)
        check.assert_called_once_with("old-lib", timeout=6)
        self.assertEqual(result.findings[0].title, "Deprecated or inactive dependency: old-lib")

    def test_vulnerability_scan_uses_offline_hook_and_deduplicates(self):
        hook_item = {"file": "requirements.txt", "line": 1, "rule_id": "OSV-1",
                     "evidence": "OSV-1", "severity": "major"}
        ctx = types.SimpleNamespace(
            name="dependency_vuln_scan", axis="security", repo=".",
            settings={"allow_network": False},
            tools=Tools({"requirements.txt": "requests==2.0\n"}, [hook_item, hook_item]),
        )
        result = vuln.run(ctx)
        self.assertEqual(result.stats["packages_parsed"], 1)
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.findings[0].produced_by, "dependency_vuln_scan:osv_scanner")

    def test_vulnerability_severity_mapping(self):
        self.assertEqual(vuln._map_osv_severity({"database_specific": {"severity": "CRITICAL"}}), "critical")
        self.assertEqual(vuln._map_osv_severity({"database_specific": {"severity": "HIGH"}}), "major")
        self.assertEqual(vuln._map_osv_severity({}), "minor")


if __name__ == "__main__":
    unittest.main()
