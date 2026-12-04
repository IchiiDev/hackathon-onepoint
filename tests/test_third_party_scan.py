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
    spec = importlib.util.spec_from_file_location("third_party", Path(__file__).resolve().parents[1] / "skills/third_party_scan/run.py")
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class Tools:
    def __init__(self, content):
        self.content = content

    def iter_files(self, **kwargs):
        return iter(map(Path, self.content))

    def read_lines(self, path):
        return self.content[str(path)].splitlines()

    def redact(self, text):
        return text


class ThirdPartyTests(unittest.TestCase):
    def scan(self, content):
        ctx = types.SimpleNamespace(name="third_party_scan", axis="green_it", settings={}, tools=Tools(content))
        return scanner.run(ctx)

    def test_tracker_font_and_cdn(self):
        result = self.scan({"index.html": '<script src="https://www.googletagmanager.com/gtag/js"></script>\n'
            '<link href="//fonts.googleapis.com/css2?family=Inter">\n'
            '<script src="https://cdn.jsdelivr.net/npm/a"></script>'})
        self.assertEqual([f.title for f in result.findings],
                         ["External tracker reference", "External font reference", "External CDN reference"])

    def test_local_and_unrelated_url_ignored(self):
        result = self.scan({"app.js": 'const docs = "https://example.com";\nfetch("http://localhost:3000/api")'})
        self.assertEqual(result.findings, [])

    def test_location_and_basis(self):
        result = self.scan({"style.css": '@import url("https://fonts.googleapis.com/css2");'})
        self.assertEqual((result.findings[0].line_start, result.findings[0].basis), (1, "measured"))


if __name__ == "__main__":
    unittest.main()
