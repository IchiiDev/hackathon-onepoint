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
    spec = importlib.util.spec_from_file_location(
        "input_surface_mapper",
        Path(__file__).resolve().parents[1] / "skills/input_surface_mapper/run.py",
    )
    mapper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mapper)


class Tools:
    def __init__(self, content):
        self.content = content

    def iter_files(self, **kwargs):
        return iter(map(Path, self.content))

    def read_lines(self, path):
        lines = self.content[str(path)]
        return lines.splitlines() if isinstance(lines, str) else lines

    def redact(self, text):
        return text


class InputSurfaceTests(unittest.TestCase):
    def test_detects_route_with_source_line(self):
        ctx = types.SimpleNamespace(
            name="input_surface_mapper", axis="security", settings={},
            tools=Tools({"api.py": "from flask import Flask\n@app.post('/users')\ndef create_user():\n    pass\n"}),
        )
        result = mapper.run(ctx)
        self.assertEqual([(f.file, f.line_start) for f in result.findings], [("api.py", 2)])
        self.assertEqual(result.findings[0].basis, "measured")

    def test_llm_finding_line_is_clamped_to_source(self):
        ctx = types.SimpleNamespace(
            name="input_surface_mapper", axis="security",
            settings={"use_llm_enrichment": True}, tools=Tools({"service.py": ["process(data)"]}),
            render_prompt=lambda *args, **kwargs: "prompt",
            llm=lambda prompt, schema: types.SimpleNamespace(
                data=schema(items=[{"line": 50, "name": "process", "summary": "handler"}]),
                model="test",
            ),
        )
        result = mapper.run(ctx)
        self.assertEqual((result.findings[0].line_start, result.findings[0].evidence),
                         (1, "process(data)"))


if __name__ == "__main__":
    unittest.main()
