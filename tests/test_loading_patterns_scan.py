import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_asset_weight_scan import Finding, SkillResult
from test_third_party_scan import Tools

schema = types.ModuleType("core.schema")
schema.Finding, schema.SkillResult = Finding, SkillResult
schema.make_id = lambda *parts: ":".join(map(str, parts))
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    spec = importlib.util.spec_from_file_location("loading", Path(__file__).resolve().parents[1] / "skills/loading_patterns_scan/run.py")
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class LoadingTests(unittest.TestCase):
    def scan(self, text, name="index.html"):
        ctx = types.SimpleNamespace(name="loading_patterns_scan", axis="green_it", settings={}, tools=Tools({name: text}))
        return scanner.run(ctx)

    def test_detects_blocking_eager_and_autoplay(self):
        result = self.scan('<script src="app.js"></script>\n<img src="hero.png">\n<video autoplay src="v.mp4"></video>')
        self.assertEqual([f.rule_id for f in result.findings],
                         ["GREEN-BLOCKING-SCRIPT", "GREEN-EAGER-MEDIA", "GREEN-AUTOPLAY-VIDEO"])

    def test_deferred_and_lazy_are_not_flagged(self):
        result = self.scan('<script src="app.js" defer></script><img src="a.png" loading="lazy">')
        self.assertEqual(result.findings, [])

    def test_disabled_transfer_settings(self):
        result = self.scan('gzip off;\nadd_header Cache-Control no-store;', "nginx.conf")
        self.assertEqual({f.rule_id for f in result.findings}, {"GREEN-NO-CACHE", "GREEN-NO-COMPRESSION"})


if __name__ == "__main__":
    unittest.main()
