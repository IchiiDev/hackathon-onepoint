"""Contract tests for the tracked-file scanner before core is available."""

import importlib.util
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_asset_weight_scan import Finding, SkillResult, Tools


schema = types.ModuleType("core.schema")
schema.Finding = Finding
schema.SkillResult = SkillResult
schema.make_id = lambda name, rule, path, line: f"{name}:{rule}:{path}:{line}"
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    spec = importlib.util.spec_from_file_location(
        "repo_bloat_scan", Path(__file__).resolve().parents[1] / "skills/repo_bloat_scan/run.py"
    )
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class RepoTools(Tools):
    def read_lines(self, path):
        return (self.root / path).read_text().splitlines()


class RepoBloatScanTests(unittest.TestCase):
    def test_tracked_generated_duplicates_and_docker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "dist").mkdir()
            (root / "dist" / "bundle.js").write_bytes(b"a" * 120)
            (root / "copy.bin").write_bytes(b"a" * 120)
            (root / "Dockerfile").write_text("FROM python:3.12\nFROM python:3.12-slim\n")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "add", "dist/bundle.js", "copy.bin", "Dockerfile"], check=True)
            tools = RepoTools([])
            tools.root = root
            ctx = types.SimpleNamespace(repo=root, name="repo_bloat_scan", axis="green_it",
                settings={"thresholds_bytes": {"minor": 100, "major": 500, "critical": 1000},
                          "duplicate_min_bytes": 100, "generated_dirs": ["dist"]}, tools=tools)
            result = scanner.run(ctx)
            self.assertEqual(result.status, "ok")
            self.assertEqual(result.stats["duplicate_groups"], 1)
            self.assertEqual(result.stats["generated_groups"], 1)
            self.assertEqual(len([f for f in result.findings if f.rule_id == "GREEN-REPO-DOCKER-BASE"]), 1)
            self.assertEqual(result.stats["files_scanned"], 3)

    def test_no_git_inventory_skips(self):
        ctx = types.SimpleNamespace(repo=".", settings={}, name="repo_bloat_scan")
        with patch.object(scanner, "_tracked_paths", return_value=None):
            self.assertEqual(scanner.run(ctx).status, "skipped")


if __name__ == "__main__":
    unittest.main()
