"""Focused contract tests while the pipeline core is still being built."""

import importlib.util
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


class Finding:
    def __init__(self, **fields):
        self.__dict__.update(fields)


class SkillResult:
    def __init__(self, findings=None, status="ok", notes="", stats=None):
        self.findings = findings or []
        self.status = status
        self.notes = notes
        self.stats = stats or {}


schema = types.ModuleType("core.schema")
schema.Finding = Finding
schema.SkillResult = SkillResult
schema.make_id = lambda name, rule, path, line: f"{name}:{rule}:{path}:{line}"
core = types.ModuleType("core")
with patch.dict(sys.modules, {"core": core, "core.schema": schema}):
    spec = importlib.util.spec_from_file_location(
        "asset_weight_scan", Path(__file__).resolve().parents[1] / "skills/asset_weight_scan/run.py"
    )
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)


class Tools:
    def __init__(self, paths):
        self.paths = paths

    def iter_files(self, **kwargs):
        return iter(self.paths)

    def redact(self, text):
        return text


class AssetWeightScanTests(unittest.TestCase):
    def test_webp_variants(self):
        header = b"RIFF" + b"\x00" * 4 + b"WEBP"
        extended = header + b"VP8X" + b"\x00" * 8 + b"\x1f\x00\x00\x0f\x00\x00"
        lossy = header + b"VP8 " + b"\x00" * 7 + b"\x9d\x01\x2a" + struct.pack("<HH", 32, 16)
        lossless = header + b"VP8L" + b"\x00" * 4 + b"\x2f" + (31 | (15 << 14)).to_bytes(4, "little")
        for data in (extended, lossy, lossless):
            self.assertEqual(scanner._webp_dimensions(data), (32, 16))
        self.assertIsNone(scanner._webp_dimensions(header + b"BAD!" + b"\x00" * 20))

    def test_png_dimensions_and_thresholds(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hero.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + struct.pack(">II", 5000, 3000) + b"x" * 100)
            ctx = types.SimpleNamespace(repo=directory, name="asset_weight_scan", axis="green_it",
                settings={"thresholds_bytes": {"minor": 50, "major": 100, "critical": 1000},
                          "legacy_format_min_bytes": 50}, tools=Tools([Path("hero.png")]))
            with patch.object(scanner, "_tracked_paths", return_value={"hero.png"}):
                result = scanner.run(ctx)
            self.assertEqual(result.status, "ok")
            self.assertEqual({f.rule_id for f in result.findings},
                {"GREEN-ASSET-SIZE", "GREEN-TRACKED-ASSET", "GREEN-IMAGE-DIMENSIONS", "GREEN-LEGACY-IMAGE"})
            self.assertTrue(all(f.line_start == f.line_end == 0 and f.basis == "measured" for f in result.findings))
            self.assertEqual(result.stats["dimensions_read"], 1)

    def test_small_asset_and_symlink_are_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tiny.webp").write_bytes(b"RIFF")
            (root / "link.png").symlink_to(root / "tiny.webp")
            ctx = types.SimpleNamespace(repo=root, name="asset_weight_scan", axis="green_it",
                settings={}, tools=Tools([Path("tiny.webp"), Path("link.png")]))
            with patch.object(scanner, "_tracked_paths", return_value=None):
                result = scanner.run(ctx)
            self.assertEqual(result.findings, [])
            self.assertEqual(result.stats["assets_scanned"], 1)

    def test_invalid_thresholds_fail_cleanly(self):
        ctx = types.SimpleNamespace(settings={"thresholds_bytes": {"minor": 100, "major": 10}})
        self.assertEqual(scanner.run(ctx).status, "failed")


if __name__ == "__main__":
    unittest.main()
