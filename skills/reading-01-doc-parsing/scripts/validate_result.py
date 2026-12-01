#!/usr/bin/env python3
"""Initialize early result.json checkpoints and validate parsed PDF deliveries.

Standard library only. Supports:
  - init: inventory PDFs in --input with SHA-256 and write a non-overwriting early partial result.json.
  - check: validate strict JSON, case_id, original output_contract fields (--harness-contract),
           artifact path containment/existence, and physical PDF page bounds against document.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from typing import Any


PATH_KEYS = {
    "path", "file", "file_path", "artifact_path", "document_path",
    "output_path", "report_path", "parsed_path", "markdown_path", "main_artifact", "preview",
}
PAGE_KEYS = {"pdf_page", "page", "page_number"}


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 of a file using 1 MiB streaming reads."""
    file_digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            file_digest.update(chunk)
    return file_digest.hexdigest()


def read_strict_json(path: Path) -> Any:
    """Load JSON while rejecting duplicate keys and non-finite numeric constants."""
    def ensure_unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        mapping: dict[str, Any] = {}
        for key, value in pairs:
            if key in mapping:
                raise ValueError(f"Duplicate JSON key: {key}")
            mapping[key] = value
        return mapping

    def reject_nonfinite(literal: str) -> Any:
        raise ValueError(f"Non-finite JSON constant: {literal}")

    def parse_finite_float(literal: str) -> float:
        numeric_val = float(literal)
        if not math.isfinite(numeric_val):
            raise ValueError(f"Non-finite JSON number: {literal}")
        return numeric_val

    with path.open("r", encoding="utf-8-sig") as stream:
        return json.load(
            stream,
            object_pairs_hook=ensure_unique_keys,
            parse_constant=reject_nonfinite,
            parse_float=parse_finite_float,
        )


def write_json_atomic(path: Path, data: Any) -> None:
    """Atomically persist UTF-8 formatted JSON via a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp_path), str(path))


def extract_schema(contract: Any) -> dict[str, Any]:
    """Normalize supported output_contract representations into an object schema dict."""
    if isinstance(contract, dict) and isinstance(contract.get("schema"), dict):
        return extract_schema(contract["schema"])
    if isinstance(contract, dict) and isinstance(contract.get("properties"), dict):
        return contract
    fields_spec = contract.get("fields", contract) if isinstance(contract, dict) else contract
    properties: dict[str, Any] = {}
    required_fields: list[str] = []
    if isinstance(fields_spec, list):
        for field_item in fields_spec:
            if isinstance(field_item, str):
                properties[field_item] = {}
                required_fields.append(field_item)
            elif isinstance(field_item, dict) and isinstance(field_item.get("name"), str):
                field_name = field_item["name"]
                properties[field_name] = {k: v for k, v in field_item.items() if k not in {"name", "required"}}
                if field_item.get("required", True):
                    required_fields.append(field_name)
    elif isinstance(fields_spec, dict):
        if isinstance(fields_spec.get("required"), list):
            required_fields = list(fields_spec["required"])
            properties = {field_name: {} for field_name in required_fields}
        else:
            properties = dict(fields_spec)
            required_fields = list(fields_spec.keys())
    return {
        "type": "object",
        "properties": properties,
        "required": required_fields,
        "additionalProperties": contract.get("additionalProperties", True) if isinstance(contract, dict) else True,
    }


def placeholder_for_prop(key: str, prop: Any) -> Any:
    """Choose a schema-compliant conservative initial placeholder for a field."""
    if key == "status":
        allowed_values = prop.get("enum") if isinstance(prop, dict) else None
        if isinstance(allowed_values, list) and allowed_values:
            return next((status_val for status_val in ("partial", "in_progress", "pending") if status_val in allowed_values), None)
        return "partial"
    if not isinstance(prop, dict):
        return None
    declared_type = prop.get("type")
    type_list = declared_type if isinstance(declared_type, list) else ([declared_type] if isinstance(declared_type, str) else [])
    if "null" in type_list:
        return None
    if "array" in type_list:
        return []
    if "object" in type_list:
        return {}
    if "string" in type_list:
        if isinstance(prop.get("enum"), list) and prop["enum"]:
            return None
        return ""
    return None


def cmd_init(args: argparse.Namespace) -> int:
    """Inventory source PDFs and emit a non-overwriting initial partial result.json."""
    case_data = read_strict_json(args.case)
    if not isinstance(case_data, dict):
        raise ValueError("case.json must contain a JSON object")
    case_id = case_data.get("case_id", case_data.get("id"))
    input_dir = args.input.expanduser().resolve()
    output_dir = args.output.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    discovered_pdfs = []
    if input_dir.is_dir():
        for pdf_file in sorted(input_dir.rglob("*")):
            if pdf_file.suffix.lower() == ".pdf" and pdf_file.is_file() and not pdf_file.is_symlink():
                discovered_pdfs.append({
                    "path": str(pdf_file),
                    "relative_path": pdf_file.relative_to(input_dir).as_posix(),
                    "size_bytes": pdf_file.stat().st_size,
                    "sha256": sha256_file(pdf_file),
                })

    schema = extract_schema(case_data.get("output_contract"))
    initial_result: dict[str, Any] = {}
    if case_id is not None:
        initial_result["case_id"] = case_id
    for prop_name, prop_spec in schema.get("properties", {}).items():
        if prop_name != "case_id":
            initial_result[prop_name] = placeholder_for_prop(prop_name, prop_spec)
    for req_field in schema.get("required", []):
        if req_field not in initial_result:
            initial_result[req_field] = "partial" if req_field == "status" else None
    if schema.get("additionalProperties") is not False:
        initial_result.setdefault("status", "partial")
        initial_result.setdefault("sources", [{"file_name": Path(item["path"]).name, "sha256": item["sha256"]} for item in discovered_pdfs])
        initial_result.setdefault("uncertainty", ["Initial checkpoint created before PDF parsing and visual review."])

    result_path = output_dir / "result.json"
    if result_path.exists():
        checkpoint_state = "preserved_existing"
    else:
        write_json_atomic(path=result_path, data=initial_result)
        checkpoint_state = "created_partial"

    summary = {
        "case_id": case_id,
        "pdf_count": len(discovered_pdfs),
        "pdfs": discovered_pdfs,
        "contract_fields": list(schema.get("properties", {}).keys()),
        "result_checkpoint": checkpoint_state,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def walk_check(value: Any, output_dir: Path, valid_pages: set[int] | None, errors: list[str], checked_paths: list[str], checked_pages: list[int], prefix: str = "$") -> None:
    """Recursively verify output artifact containment/existence and 1-based physical page bounds."""
    if isinstance(value, dict):
        for field_key, field_val in value.items():
            json_path = f"{prefix}.{field_key}"
            if field_key in PATH_KEYS and isinstance(field_val, str) and field_val.strip():
                # Only output artifact paths are required to stay within output_dir; input/source references are skipped.
                if not any(seg in json_path.lower() for seg in ("source", "input", "original")):
                    candidate_path = Path(field_val.strip())
                    resolved_path = candidate_path.resolve() if candidate_path.is_absolute() else (output_dir / candidate_path).resolve()
                    checked_paths.append(field_val.strip())
                    try:
                        resolved_path.relative_to(output_dir)
                    except ValueError:
                        errors.append(f"{json_path}: artifact path escapes output directory: {field_val}")
                        continue
                    if not resolved_path.exists():
                        errors.append(f"{json_path}: referenced artifact does not exist: {field_val}")
            elif field_key in PAGE_KEYS and field_val is not None:
                if type(field_val) is not int:
                    errors.append(f"{json_path}: PDF physical page must be an integer")
                    continue
                checked_pages.append(field_val)
                if field_val < 1:
                    errors.append(f"{json_path}: PDF physical page must be >= 1, got {field_val}")
                elif valid_pages is not None and field_val not in valid_pages:
                    errors.append(f"{json_path}: PDF page {field_val} is outside parsed document pages {sorted(valid_pages)[:10]}")
            else:
                walk_check(
                    value=field_val,
                    output_dir=output_dir,
                    valid_pages=valid_pages,
                    errors=errors,
                    checked_paths=checked_paths,
                    checked_pages=checked_pages,
                    prefix=json_path,
                )
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            walk_check(
                value=item,
                output_dir=output_dir,
                valid_pages=valid_pages,
                errors=errors,
                checked_paths=checked_paths,
                checked_pages=checked_pages,
                prefix=f"{prefix}[{idx}]",
            )


def cmd_check(args: argparse.Namespace) -> int:
    """Validate result.json against case contract, file containment, and document page bounds."""
    case_data = read_strict_json(args.case)
    result_data = read_strict_json(args.result)
    if not isinstance(case_data, dict) or not isinstance(result_data, dict):
        raise ValueError("case.json and result.json must be JSON objects")

    output_dir = args.output_dir.expanduser().resolve()
    errors: list[str] = []
    warnings: list[str] = []

    expected_id = case_data.get("case_id", case_data.get("id"))
    actual_id = result_data.get("case_id")
    if expected_id is not None and (type(actual_id) is not type(expected_id) or actual_id != expected_id):
        errors.append(f"case_id mismatch: expected {expected_id!r}, got {actual_id!r}")

    schema = extract_schema(case_data.get("output_contract"))
    required_fields = list(schema.get("required", []))
    if args.harness_contract:
        # Harness evaluation checks every declared top-level contract property in addition to required[].
        required_fields = list(dict.fromkeys(required_fields + list(schema.get("properties", {}).keys())))
    missing_fields = [field_name for field_name in required_fields if field_name not in result_data]
    if missing_fields:
        errors.append(f"Missing required contract fields: {missing_fields}")

    if schema.get("additionalProperties") is False:
        allowed_keys = set(schema.get("properties", {}).keys()) | {"case_id"}
        extra_keys = sorted(set(result_data.keys()) - allowed_keys)
        if extra_keys:
            errors.append(f"Unexpected fields forbidden by closed contract: {extra_keys}")

    valid_pages: set[int] | None = None
    if args.document:
        parsed_doc = read_strict_json(args.document)
        if not isinstance(parsed_doc, dict) or not isinstance(parsed_doc.get("pages"), list) or not parsed_doc["pages"]:
            raise ValueError("--document must contain a nonempty parsed page list")
        page_numbers = [page_entry.get("page") for page_entry in parsed_doc["pages"] if isinstance(page_entry, dict)]
        if len(page_numbers) != len(parsed_doc["pages"]) or any(type(p) is not int or p < 1 for p in page_numbers) or len(set(page_numbers)) != len(page_numbers):
            raise ValueError("parsed page IDs must be distinct positive integers")
        valid_pages = set(page_numbers)
        if args.source_pdf and parsed_doc.get("source", {}).get("sha256") != sha256_file(args.source_pdf):
            errors.append("source PDF SHA-256 differs from the parsed document index")
    elif args.source_pdf:
        raise ValueError("--source-pdf needs --document")

    checked_paths: list[str] = []
    checked_pages: list[int] = []
    walk_check(
        value=result_data,
        output_dir=output_dir,
        valid_pages=valid_pages,
        errors=errors,
        checked_paths=checked_paths,
        checked_pages=checked_pages,
    )

    if not checked_pages and valid_pages is not None:
        warnings.append("No integer pdf_page/page fields found in result.json; verify evidence page anchors manually.")

    report = {
        "schema_version": "1.0",
        "valid": len(errors) == 0,
        "status": "passed" if not errors else "failed",
        "case_id": actual_id,
        "required_fields": required_fields,
        "missing_fields": missing_fields,
        "checked_artifact_count": len(checked_paths),
        "checked_page_count": len(checked_pages),
        "errors": errors,
        "warnings": warnings,
    }
    if args.report:
        report_path = args.report.expanduser().resolve()
        input_paths = {p.resolve() for p in (args.case, args.result, args.document, args.source_pdf) if p is not None}
        if report_path in input_paths:
            raise ValueError("--report must not overwrite an input")
        write_json_atomic(path=report_path, data=report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["valid"] else 1


def main(argv: list[str] | None = None) -> int:
    arg_parser = argparse.ArgumentParser(description=__doc__)
    subparsers = arg_parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Inventory PDFs and write non-overwriting early partial result.json")
    init_parser.add_argument("--case", required=True, type=Path)
    init_parser.add_argument("--input", required=True, type=Path)
    init_parser.add_argument("--output", required=True, type=Path)
    init_parser.set_defaults(func=cmd_init)

    check_parser = subparsers.add_parser("check", help="Validate result.json contract, artifacts, and PDF page bounds")
    check_parser.add_argument("--case", required=True, type=Path)
    check_parser.add_argument("--result", required=True, type=Path)
    check_parser.add_argument("--output-dir", required=True, type=Path)
    check_parser.add_argument("--document", type=Path, help="Optional parsed document.json to verify physical page bounds")
    check_parser.add_argument("--source-pdf", type=Path, help="Verify document.json belongs to this original PDF")
    check_parser.add_argument("--report", type=Path, help="Optional path to save JSON validation report")
    check_parser.add_argument("--harness-contract", action="store_true", help="Require every declared top-level contract field")
    check_parser.set_defaults(func=cmd_check)

    parsed_args = arg_parser.parse_args(argv)
    try:
        return parsed_args.func(parsed_args)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"validate_result error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
