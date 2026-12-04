import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_asset_weight_scan import Finding, SkillResult
from test_unused_deps_scan import Tools

schema = types.ModuleType("core.schema")
schema.Finding, schema.SkillResult = Finding, SkillResult
schema.make_id = lambda *parts: ":".join(map(str, parts))
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    spec = importlib.util.spec_from_file_location("heavy", Path(__file__).resolve().parents[1] / "skills/heavy_deps_scan/run.py")
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class HeavyDepsTests(unittest.TestCase):
    def scan(self, files):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, content in files.items():
                (root / name).write_text(content)
            ctx = types.SimpleNamespace(name="heavy_deps_scan", axis="green_it", tools=Tools(root),
                settings={"packages": {"lodash": "Use focused imports.", "numpy": "Check usage."}})
            return scanner.run(ctx)

    def test_javascript_candidate_is_estimated(self):
        result = self.scan({"package.json": '{"dependencies":{"lodash":"*"}}', "index.js": "import 'lodash'"})
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.findings[0].basis, "estimated")

    def test_unused_or_unknown_package_not_flagged(self):
        result = self.scan({"package.json": '{"dependencies":{"lodash":"*","other":"*"}}', "index.js": "import 'other'"})
        self.assertEqual(result.findings, [])

    def test_python_candidate(self):
        result = self.scan({"requirements.txt": "numpy>=2\n", "main.py": "import numpy"})
        self.assertEqual([f.title for f in result.findings], ["Review dependency footprint: numpy"])


if __name__ == "__main__":
    unittest.main()
