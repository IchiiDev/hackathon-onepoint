import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_asset_weight_scan import Finding, SkillResult


ROOT = Path(__file__).resolve().parents[1]
schema = types.ModuleType("core.schema")
schema.Finding, schema.SkillResult = Finding, SkillResult
schema.make_id = lambda *parts: ":".join(map(str, parts))
with patch.dict(sys.modules, {"core": types.ModuleType("core"), "core.schema": schema}):
    scanners = {}
    for name in (
        "markup_a11y_scan", "heading_structure_scan", "keyboard_scan",
        "contrast_scan", "aria_misuse_scan", "media_motion_scan", "native_a11y_scan",
    ):
        spec = importlib.util.spec_from_file_location(name, ROOT / "skills" / name / "run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        scanners[name] = module


class Tools:
    def __init__(self, content):
        self.content = content

    def iter_files(self, **kwargs):
        return iter(map(Path, self.content))

    def read_lines(self, path):
        return self.content[str(path)]

    def redact(self, text):
        return text.replace("SENSITIVE", "[redacted]")


def context(skill, content, settings=None):
    return types.SimpleNamespace(
        name=skill, axis="accessibility", settings=settings or {}, tools=Tools(content)
    )


class AccessibilityScannerTests(unittest.TestCase):
    def test_markup_scan_reports_real_missing_names_and_duplicate_ids(self):
        ctx = context("markup_a11y_scan", {
            "page.html": [
                "<html><head><title>Home</title></head><body>",
                '<img src="logo.png">',
                '<input id="email">',
                '<label for="email">Email</label>',
                '<a href="/next"></a>',
                '<div id="copy"></div><div id="copy"></div>',
                "</body></html>",
            ]
        })
        result = scanners["markup_a11y_scan"].run(ctx)
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            {(f.rule_id, f.line_start) for f in result.findings},
            {
                ("A11Y-DOC-LANG", 1), ("A11Y-IMG-ALT-MISSING", 2),
                ("A11Y-NAME-EMPTY", 5), ("A11Y-ID-DUPLICATE", 6),
            },
        )
        self.assertNotIn("A11Y-FORM-LABEL", {f.rule_id for f in result.findings})

    def test_markup_scan_checks_weak_alt_but_not_component_document_metadata(self):
        ctx = context("markup_a11y_scan", {"Card.jsx": ['<img src="banner.png" alt="image" />']})
        rules = {f.rule_id for f in scanners["markup_a11y_scan"].run(ctx).findings}
        self.assertEqual(rules, {"A11Y-IMG-ALT-WEAK"})

    def test_heading_scan_detects_skips_and_multiple_h1(self):
        ctx = context("heading_structure_scan", {
            "page.html": ["<h1>One</h1>", "<h1>Two</h1>", "<h3>Three</h3>"]
        })
        result = scanners["heading_structure_scan"].run(ctx)
        self.assertEqual(
            [(f.rule_id, f.line_start) for f in result.findings],
            [("A11Y-HEADING-MULTIPLE-H1", 2), ("A11Y-HEADING-SKIP", 3)],
        )

    def test_keyboard_scan_covers_pointer_handlers_tab_order_and_focus_styles(self):
        ctx = context("keyboard_scan", {
            "page.html": ['<div onclick="go()">Open</div>', '<button tabindex="2">Go</button>'],
            "app.css": [
                ".bad { outline: none; }",
                ".control { outline: none; }",
                ".control:focus-visible { outline: 2px solid; }",
            ],
        })
        result = scanners["keyboard_scan"].run(ctx)
        self.assertEqual(
            {f.rule_id for f in result.findings},
            {"A11Y-KEYBOARD-CLICK", "A11Y-KEYBOARD-TABINDEX", "A11Y-KEYBOARD-FOCUS"},
        )

    def test_contrast_scan_reports_only_pairs_under_configured_ratio(self):
        ctx = context("contrast_scan", {
            "app.css": [
                ".low { color: #777; background-color: #fff; }",
                ".good { color: #000; background-color: #fff; }",
            ]
        })
        result = scanners["contrast_scan"].run(ctx)
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.findings[0].line_start, 1)
        self.assertEqual(result.findings[0].basis, "estimated")

    def test_aria_scan_reports_invalid_redundant_and_hidden_focusable(self):
        ctx = context("aria_misuse_scan", {
            "page.html": [
                '<div role="not-a-role"></div>',
                '<button role="button">Save</button>',
                '<a href="/" aria-hidden="true">Link</a>',
            ]
        })
        rules = {f.rule_id for f in scanners["aria_misuse_scan"].run(ctx).findings}
        self.assertEqual(rules, {
            "A11Y-ARIA-ROLE", "A11Y-ARIA-REDUNDANT", "A11Y-ARIA-HIDDEN-FOCUS",
        })

    def test_media_motion_scan_checks_captions_zoom_autoplay_and_reduced_motion(self):
        ctx = context("media_motion_scan", {
            "page.html": [
                '<meta name="viewport" content="width=device-width,user-scalable=no">',
                '<video autoplay src="demo.mp4"></video>',
                '<video src="other.mp4"><track kind="captions" src="captions.vtt"></video>',
            ],
            "app.css": [".banner { animation: slide 1s; }"],
        })
        result = scanners["media_motion_scan"].run(ctx)
        self.assertEqual(
            {f.rule_id for f in result.findings},
            {"A11Y-VIEWPORT-ZOOM", "A11Y-MEDIA-AUTOPLAY", "A11Y-VIDEO-CAPTIONS", "A11Y-MOTION-REDUCED"},
        )

    def test_native_scan_is_line_grounded(self):
        ctx = context("native_a11y_scan", {
            "view.xml": ['<ImageView android:src="@drawable/logo" />']
        }, {"rules": [{
            "rule_id": "A11Y-NATIVE-IMAGE-LABEL",
            "title": "Native image may have no accessibility label",
            "regex": r"(?i)<ImageView\b(?![^\n]*contentDescription)",
        }]})
        result = scanners["native_a11y_scan"].run(ctx)
        self.assertEqual(
            [(f.rule_id, f.file, f.line_start) for f in result.findings],
            [("A11Y-NATIVE-IMAGE-LABEL", "view.xml", 1)],
        )


if __name__ == "__main__":
    unittest.main()
