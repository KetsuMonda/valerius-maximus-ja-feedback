from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "normalize_issue.py"
SAMPLE_PATH = ROOT / "examples" / "issue-event-translation.json"

spec = importlib.util.spec_from_file_location("normalize_issue", MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Cannot import {MODULE_PATH}")
normalize_issue = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = normalize_issue
spec.loader.exec_module(normalize_issue)


class NormalizeIssueTests(unittest.TestCase):
    def test_translation_sample(self) -> None:
        event = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
        result = normalize_issue.normalize(event)
        self.assertTrue(result["validation"]["valid"])
        self.assertEqual(result["target"]["section_id"], "2.6.8")
        self.assertEqual(result["target"]["book"], "2")
        self.assertEqual(result["report"]["category"], "translation")
        self.assertTrue(result["source"]["untrusted_public_input"])

    def test_book_section_mismatch(self) -> None:
        event = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
        event["issue"]["body"] = event["issue"]["body"].replace("第2巻", "第3巻")
        result = normalize_issue.normalize(event)
        self.assertFalse(result["validation"]["valid"])
        self.assertIn("book and section_id do not agree", result["validation"]["errors"])

    def test_unrecognized_issue_type(self) -> None:
        event = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
        event["issue"]["labels"] = []
        result = normalize_issue.normalize(event)
        self.assertFalse(result["validation"]["valid"])


if __name__ == "__main__":
    unittest.main()
