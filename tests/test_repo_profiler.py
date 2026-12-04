import importlib.util
import sys
import tempfile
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
        "repo_profiler", Path(__file__).resolve().parents[1] / "skills/repo_profiler/run.py"
    )
    profiler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(profiler)


class Tools:
    def __init__(self, content):
        self.content = content

    def iter_files(self, **kwargs):
        return iter(map(Path, self.content))

    def read_lines(self, path):
        return self.content.get(str(path))

    def redact(self, text):
        return text


class RepoProfilerTests(unittest.TestCase):
    def test_profile_counts_languages_frameworks_and_manifest(self):
        with tempfile.TemporaryDirectory() as workdir:
            ctx = types.SimpleNamespace(
                repo="/tmp/demo-project", workdir=workdir, name="repo_profiler", axis="general",
                settings={}, tools=Tools({
                    "package.json": ['{"dependencies":{"express":"*"}}'],
                    "src/index.js": ["const express = require('express');", "app.get('/health', handler);"],
                    "index.html": ["<main></main>"],
                    "asset.bin": None,
                }),
            )
            result = profiler.run(ctx)
            self.assertEqual(result.status, "ok")
            self.assertEqual(ctx.profile["app_type"], "web")
            self.assertIn("javascript", ctx.profile["languages"])
            self.assertIn("express", ctx.profile["frameworks"])
            self.assertEqual(result.stats["skipped_binary"], 1)
            self.assertEqual([f.file for f in result.findings], ["package.json"])
            self.assertTrue((Path(workdir) / "profile.json").is_file())


if __name__ == "__main__":
    unittest.main()
