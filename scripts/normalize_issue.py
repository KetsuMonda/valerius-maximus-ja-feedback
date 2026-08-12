from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "1.0"
NO_RESPONSE = {"", "_No response_", "回答なし"}
HEADING_RE = re.compile(r"^###\s+(.+?)\s*$")
SECTION_RE = re.compile(r"^[1-9]\.(?:pr|\d+[A-Za-z]?)(?:\.(?:pr|\d+[A-Za-z]?))*$")

LABEL_TO_KEY = {
    "対象版（edition_version）": "edition_version",
    "分類（category）": "category",
    "巻（book）": "book",
    "節番号（section_id）": "section_id",
    "該当する短い文章（quoted_text）": "quoted_text",
    "問題点（problem）": "problem",
    "修正案（suggested_revision）": "suggested_revision",
    "根拠の種類（evidence_type）": "evidence_type",
    "根拠・参照資料（evidence）": "evidence",
    "端末（device）": "device",
    "OS（operating_system）": "operating_system",
    "閲覧アプリと版（reading_app）": "reading_app",
    "発生した問題（problem）": "problem",
    "再現手順（reproduction_steps）": "reproduction_steps",
    "画像・補足（attachment_note）": "attachment_note",
    "確認事項（confirmation）": "confirmation",
}

CATEGORY_MAP = {
    "翻訳": "translation",
    "誤字・脱字": "typo",
    "固有名詞": "proper_name",
    "注釈": "annotation",
    "ラテン語本文": "latin_source",
    "章節・索引": "structure_index",
    "その他": "other",
}

BOOK_MAP = {
    **{f"第{number}巻": str(number) for number in range(1, 10)},
    "前付・後付": "matter",
    "用語集・索引": "reference",
    "不明": "unknown",
}

EVIDENCE_MAP = {
    "根拠資料なし": "none",
    "ラテン語の文法・語義": "latin_grammar",
    "歴史資料・研究文献": "historical_source",
    "別の校訂版・対訳": "parallel_edition_translation",
    "書誌情報・URL": "bibliography_url",
    "その他": "other",
}

MAX_LENGTHS = {
    "edition_version": 80,
    "category": 80,
    "book": 40,
    "section_id": 80,
    "quoted_text": 600,
    "problem": 4000,
    "suggested_revision": 4000,
    "evidence_type": 100,
    "evidence": 5000,
    "device": 300,
    "operating_system": 300,
    "reading_app": 300,
    "reproduction_steps": 4000,
    "attachment_note": 3000,
    "confirmation": 1200,
}


def clean(value: str) -> str:
    value = value.replace("\x00", "")
    value = re.sub(r"<!--.*?-->", "", value, flags=re.DOTALL)
    return value.strip()


def parse_form_body(body: str) -> tuple[dict[str, str], list[str]]:
    fields: dict[str, str] = {}
    unknown_headings: list[str] = []
    current_heading: str | None = None
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_heading, current_lines
        if current_heading is None:
            return
        value = clean("\n".join(current_lines))
        key = LABEL_TO_KEY.get(current_heading)
        if key:
            fields[key] = "" if value in NO_RESPONSE else value
        else:
            unknown_headings.append(current_heading)
        current_heading = None
        current_lines = []

    for line in body.splitlines():
        match = HEADING_RE.match(line)
        if match:
            flush()
            current_heading = match.group(1)
            continue
        if current_heading is not None:
            current_lines.append(line)
    flush()
    return fields, unknown_headings


def label_names(issue: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    for label in issue.get("labels", []):
        if isinstance(label, dict) and label.get("name"):
            result.add(str(label["name"]))
        elif isinstance(label, str):
            result.add(label)
    return result


def bounded(fields: dict[str, str], errors: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in fields.items():
        limit = MAX_LENGTHS.get(key, 4000)
        if len(value) > limit:
            errors.append(f"{key} exceeds {limit} characters")
            value = value[:limit]
        result[key] = value
    return result


def normalize(event: dict[str, Any]) -> dict[str, Any]:
    issue = event.get("issue") or {}
    labels = label_names(issue)
    if "type:display-feedback" in labels:
        form_type = "display"
    elif "type:text-feedback" in labels:
        form_type = "text"
    else:
        form_type = "unknown"

    fields, unknown_headings = parse_form_body(str(issue.get("body") or ""))
    errors: list[str] = []
    warnings: list[str] = []
    fields = bounded(fields, errors)

    edition = fields.get("edition_version", "")
    if edition == "版識別子が分からない":
        edition = "unknown"
    category = (
        "epub_display"
        if form_type == "display"
        else CATEGORY_MAP.get(fields.get("category", ""), "unknown")
    )
    book = BOOK_MAP.get(fields.get("book", ""), "unknown")
    section_id = fields.get("section_id", "").strip().rstrip(".")
    if section_id == "不明":
        section_id = "unknown"

    required = ["edition_version", "book", "section_id", "problem", "confirmation"]
    if form_type == "text":
        required.extend(["category", "quoted_text", "evidence_type"])
    elif form_type == "display":
        required.extend(["device", "reading_app", "reproduction_steps"])
    else:
        errors.append("issue does not use a recognized feedback form")
    for key in required:
        if not fields.get(key):
            errors.append(f"missing required field: {key}")

    if section_id != "unknown" and not SECTION_RE.fullmatch(section_id):
        errors.append("section_id is neither a canonical section ID nor unknown")
    if book in {str(number) for number in range(1, 10)} and section_id != "unknown":
        if not section_id.startswith(book + "."):
            errors.append("book and section_id do not agree")
    if unknown_headings:
        warnings.append("unrecognized form headings: " + ", ".join(unknown_headings))

    normalized = {
        "schema_version": SCHEMA_VERSION,
        "feedback_id": f"github-issue-{issue.get('number', 'unknown')}",
        "source": {
            "repository": (event.get("repository") or {}).get("full_name", ""),
            "issue_number": issue.get("number"),
            "issue_url": issue.get("html_url", ""),
            "submitted_at": issue.get("created_at", ""),
            "updated_at": issue.get("updated_at", ""),
            "untrusted_public_input": True,
        },
        "form_type": form_type,
        "target": {
            "edition_version": edition or "unknown",
            "book": book,
            "section_id": section_id or "unknown",
            "quoted_text": fields.get("quoted_text", ""),
        },
        "report": {
            "category": category,
            "problem": fields.get("problem", ""),
            "suggested_revision": fields.get("suggested_revision", ""),
            "evidence_type": EVIDENCE_MAP.get(
                fields.get("evidence_type", ""),
                "not_applicable" if form_type == "display" else "unknown",
            ),
            "evidence": fields.get("evidence", ""),
        },
        "environment": {
            "device": fields.get("device", ""),
            "operating_system": fields.get("operating_system", ""),
            "reading_app": fields.get("reading_app", ""),
            "reproduction_steps": fields.get("reproduction_steps", ""),
            "attachment_note": fields.get("attachment_note", ""),
        },
        "validation": {
            "valid": not errors,
            "errors": errors,
            "warnings": warnings,
        },
    }
    return normalized


def main() -> None:
    parser = argparse.ArgumentParser(description="Normalize a GitHub feedback Issue event.")
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()

    event = json.loads(args.event.read_text(encoding="utf-8"))
    result = normalize(event)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    github_output = args.github_output
    if github_output is None and os.environ.get("GITHUB_OUTPUT"):
        github_output = Path(os.environ["GITHUB_OUTPUT"])
    if github_output:
        with github_output.open("a", encoding="utf-8") as handle:
            handle.write(f"valid={'true' if result['validation']['valid'] else 'false'}\n")
            handle.write(f"form_type={result['form_type']}\n")
            handle.write(f"feedback_id={result['feedback_id']}\n")

    print(args.output)
    if not result["validation"]["valid"]:
        for error in result["validation"]["errors"]:
            print(f"validation error: {error}")


if __name__ == "__main__":
    main()
