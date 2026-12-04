"""Manifest and import matching tests for unused_deps_scan."""

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_asset_weight_scan import Finding, SkillResult


schema = types.ModuleType("core.schema")
schema.Finding = Finding
schema.SkillResult = SkillResult
schema.make_id = lambda name, rule, path, line: f"{name}:{rule}:{path}:{line}"
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    spec = importlib.util.spec_from_file_location(
        "unused_deps_scan", Path(__file__).resolve().parents[1] / "skills/unused_deps_scan/run.py"
    )
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class Tools:
    def __init__(self, root):
        self.root = root

    def iter_files(self, **kwargs):
        return (p.relative_to(self.root) for p in self.root.rglob("*") if p.is_file())

    def read_lines(self, path):
        return (self.root / path).read_text().splitlines()

    def redact(self, text):
        return text


class UnusedDepsTests(unittest.TestCase):
    def scan(self, files, settings=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, content in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            ctx = types.SimpleNamespace(name="unused_deps_scan", axis="green_it",
                settings=settings or {}, tools=Tools(root))
            return scanner.run(ctx)

    def test_javascript_import_forms_and_unused(self):
        result = self.scan({"package.json": '{"dependencies":{"react":"*","lodash":"*","left-pad":"*"}}',
            "src/main.ts": "import React from 'react';\nconst x = require('lodash/get');\n"})
        self.assertEqual([f.title for f in result.findings], ["Possibly unused dependency: left-pad"])

    def test_scoped_dynamic_import_and_types(self):
        result = self.scan({"package.json": '{"dependencies":{"@scope/lib":"*","@types/node":"*","unused":"*"}}',
            "index.js": "await import('@scope/lib/feature')"})
        self.assertEqual([f.title for f in result.findings], ["Possibly unused dependency: unused"])

    def test_nested_package_scope(self):
        result = self.scan({"package.json": '{"dependencies":{"inner-only":"*"}}',
            "packages/a/package.json": '{"dependencies":{"inner-only":"*"}}',
            "packages/a/index.js": "import 'inner-only'"})
        self.assertEqual([f.file for f in result.findings], ["package.json"])

    def test_python_ast_alias_and_from_import(self):
        result = self.scan({"requirements.txt": "requests==2\nclick>=8\nunused==1\n",
            "app.py": "import requests as r\nfrom click.core import Command\n"})
        self.assertEqual([f.title for f in result.findings], ["Possibly unused dependency: unused"])

    def test_python_override_and_literal_dynamic_import(self):
        result = self.scan({"requirements.txt": "PyYAML\nplugin\n",
            "app.py": "import yaml\nimportlib.import_module('plugin')\n"},
            {"import_name_overrides": {"PyYAML": ["yaml"]}})
        self.assertEqual(result.findings, [])

    def test_pyproject_optional_and_poetry(self):
        result = self.scan({"pyproject.toml": '[project]\ndependencies = ["requests>=2", "unused>=1"]\n'
            '[project.optional-dependencies]\ndev = ["pytest>=8"]\n'
            '[tool.poetry.dependencies]\npython = "^3.11"\nPyYAML = "^6"\n',
            "app.py": "import requests\nimport pytest\nimport yaml\n"},
            {"import_name_overrides": {"PyYAML": ["yaml"]}})
        self.assertEqual([f.title for f in result.findings], ["Possibly unused dependency: unused"])

    def test_multiple_dependencies_one_line_have_unique_ids(self):
        result = self.scan({"pyproject.toml": '[project]\ndependencies = ["alpha", "beta"]\n'})
        self.assertEqual(len({f.id for f in result.findings}), 2)

    def test_invalid_manifest_is_reported_without_crash(self):
        result = self.scan({"package.json": "{bad", "index.js": "import 'react'"})
        self.assertEqual(result.stats["errors"], 1)

    def test_invalid_settings_fail_cleanly(self):
        ctx = types.SimpleNamespace(settings={"max_file_bytes": 0})
        self.assertEqual(scanner.run(ctx).status, "failed")


if __name__ == "__main__":
    unittest.main()
