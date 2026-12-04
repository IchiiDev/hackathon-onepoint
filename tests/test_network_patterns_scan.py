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
    spec = importlib.util.spec_from_file_location("network", Path(__file__).resolve().parents[1] / "skills/network_patterns_scan/run.py")
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class NetworkTests(unittest.TestCase):
    def scan(self, text, name="app.js"):
        ctx = types.SimpleNamespace(name="network_patterns_scan", axis="green_it", settings={}, tools=Tools({name: text}))
        return scanner.run(ctx)

    def test_javascript_loop_and_polling(self):
        result = self.scan("for (const x of xs) {\nfetch(x);\n}\nsetInterval(refresh, 1000);")
        self.assertEqual({f.rule_id for f in result.findings}, {"GREEN-REQUEST-IN-LOOP", "GREEN-FAST-POLL"})

    def test_python_query_loop(self):
        result = self.scan("for row in rows:\n    cursor.execute('select 1')\n", "app.py")
        self.assertEqual([f.rule_id for f in result.findings], ["GREEN-N-PLUS-ONE"])

    def test_repeated_endpoint(self):
        result = self.scan("fetch('/api/x');\nfetch('/api/x');")
        self.assertEqual([f.rule_id for f in result.findings], ["GREEN-REPEATED-ENDPOINT"])

    def test_slow_poll_not_flagged(self):
        self.assertEqual(self.scan("setInterval(refresh, 30000);").findings, [])


if __name__ == "__main__":
    unittest.main()
