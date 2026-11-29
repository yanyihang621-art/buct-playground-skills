"""Publish the bilingual text and case-requested artifacts; keep the parser index in work."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path, PurePosixPath
import re

from apply_translation import _render_bilingual_html, _render_bilingual_markdown, _render_zh_only, sentence_offsets
from output_contract import contract_specs
from pdf_utils import write_text_lf

FILENAMES = {
    "bilingual_md": "bilingual.md", "glossary_json": "glossary.json", "qa_report_json": "qa_report.json",
    "bilingual_doc_json": "bilingual_doc.json", "bilingual_html": "bilingual.html", "zh_only_md": "zh_only.md",
    "document_json": "document.json", "segments_json": "segments.json",
}


def artifact_plan(case, task_text):
    specs = contract_specs(case.get("output_contract"))
    declared = {key: case[key] for key in ("output_files", "required_artifacts", "deliverables", "artifacts",
                "instruction", "instructions", "prompt", "task") if key in case}
    request_text = json.dumps(declared, ensure_ascii=False) + "\n" + task_text
    contract_text = json.dumps(specs, ensure_ascii=False)
    filenames = {key: f"translation/{FILENAMES[key]}" for key in ("bilingual_md", "glossary_json", "qa_report_json")}
    for key, filename in FILENAMES.items():
        if key in specs or key in contract_text or filename in request_text + contract_text:
            filenames[key] = f"translation/{filename}"
    if re.search(r"(?:生成|输出|交付|提供|export|deliver|output|render|provide).{0,60}\bHTML\b", request_text, re.I):
        filenames["bilingual_html"] = "translation/bilingual.html"
    if re.search(r"纯中文稿|仅译文(?:稿|文件)|(?:target|Chinese)[ -]only (?:file|version|text)", request_text, re.I):
        filenames["zh_only_md"] = "translation/zh_only.md"

    for path in re.findall(r"/app/output/[^\s`\"'<>，；。)]+", task_text):
        key = next((k for k, name in FILENAMES.items() if PurePosixPath(path).name == name), None)
        if key:
            filenames[key] = safe_relative_path(path)
    # A field may explicitly name the file, e.g. bilingual_html: {const: "views/report.html"}.
    # Only local paths belonging to this output are eligible.
    for key in tuple(filenames):
        spec = specs.get(key)
        if isinstance(spec, dict) and isinstance(spec.get("const"), str):
            filenames[key] = safe_relative_path(spec["const"])
    for val in (case.get("output_files"), case.get("required_artifacts"), case.get("deliverables")):
        paths = val if isinstance(val, list) else [val]
        for entry in paths:
            path = entry.get("path") if isinstance(entry, dict) else entry
            if not isinstance(path, str):
                continue
            key = next((k for k, name in FILENAMES.items() if PurePosixPath(path).name == name), None)
            if key:
                filenames[key] = safe_relative_path(path)
    if "result.json" in filenames.values() or len(set(filenames.values())) != len(filenames):
        raise ValueError("Requested artifact paths overlap. Give each result a separate output path.")
    return filenames


def safe_relative_path(value):
    value = value.replace("\\", "/").removeprefix("/app/output/")
    path = PurePosixPath(value)
    if not path.name or path.is_absolute() or ".." in path.parts or ":" in value:
        raise ValueError(f"Artifact must be a file under the case output directory: {value!r}")
    return path.as_posix()


def save_json(path, value):
    write_text_lf(path, json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")


def aligned_rows(bilingual):
    rows = []
    for seg in bilingual["segments"]:
        row = {key: seg[key] for key in ("segment_id", "role", "source_text", "target_text",
               "status", "source_locator", "source_spans", "section_path") if key in seg and seg[key] != []}
        if len(seg.get("sentence_alignment", [])) > 1:
            ranges = sentence_offsets(seg)
            if ranges:
                row["sentence_ranges"] = ranges
        if seg.get("rationale") and seg["status"] in ("translated", "uncertain"):
            row["rationale"] = seg["rationale"]
        rows.append(row)
    return rows


def summarize_findings(findings):
    """Each locator stays actionable without repeating the same diagnostic for every segment."""
    groups = {}
    for finding in findings:
        key = (finding.get("check", finding.get("code", "review")), finding.get("message", ""))
        group = groups.setdefault(key, {"check": key[0], "message": key[1], "count": 0, "ids": []})
        group["count"] += 1
        where = finding.get("sentence_id") or finding.get("segment_id") or finding.get("item")
        if where:
            group["ids"].append(where)
    return list(groups.values())


def public_qa(qa):
    blocking = qa.get("must_fix", qa["violations"])
    return {"passed": qa["passed"], "checks": qa["checks"], "metrics": qa["metrics"],
            "must_fix_count": len(blocking), "warnings_count": len(qa.get("warnings", [])),
            "must_fix": summarize_findings(blocking), "warnings": summarize_findings(qa.get("warnings", []))}


def public_uncertainties(bilingual):
    per_segment = {"missing_translation", "copied_source"}
    issues = [u for u in bilingual["uncertainties"] if u.get("code") not in per_segment]
    for code, cnt in Counter(u["code"] for u in bilingual["uncertainties"] if u.get("code") in per_segment).items():
        ids = [u["segment_id"] for u in bilingual["uncertainties"] if u.get("code") == code]
        issues.append({"code": code, "count": cnt, "segment_ids": ids,
                       "message": "See these source-aligned segments for the outstanding translations."})
    return issues


def write_artifacts(output, paths, bilingual, document, segments, glossary, qa, issues):
    payloads = {"glossary_json": glossary, "qa_report_json": qa, "bilingual_doc_json": bilingual,
                "document_json": document, "segments_json": segments}
    render = {"bilingual_md": _render_bilingual_markdown, "bilingual_html": _render_bilingual_html,
              "zh_only_md": _render_zh_only}
    for key, relative in paths.items():
        path = Path(output) / relative
        if not path.resolve().is_relative_to(Path(output).resolve()):
            raise ValueError(f"Artifact resolves outside the case output directory: {relative}")
        if key in render:
            write_text_lf(path, render[key]({**bilingual, "uncertainties": issues}))
        else:
            save_json(path, payloads[key])
