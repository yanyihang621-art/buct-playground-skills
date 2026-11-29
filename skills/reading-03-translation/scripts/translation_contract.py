"""Resolve result fields against output_contract using full JSON Schema validation."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from output_contract import (
    _shape_errors,
    contract_specs,
    field_conforms,
    is_closed_contract,
    pick_status_value,
    required_contract_fields,
)


def resolve_contract(result: dict, contract: Any, products: dict, supplied: dict) -> list[dict]:
    """Resolve required and supplied fields; allow contract_values to satisfy custom-shaped fields."""
    specs = contract_specs(contract)
    required = required_contract_fields(contract)
    issues: list[dict] = []
    # Only protect core runtime envelope keys; allow Agent contract_values to override custom schemas
    protected = {"case_id", "status", "parse_status", "case_status", "verification", "metrics", "artifacts", "qa_report"}
    generated = {"segments", "bilingual_segments", "translations", "translation", "translated_text",
                 "translation_text", "evidence", "source_map", "evidence_map", "tables_bilingual"}
    for field, spec in specs.items():
        candidate = result.get(field, products.get(field))
        keep_generated = field in generated and candidate and field_conforms(spec, candidate, contract)
        if field in supplied and field not in protected and not keep_generated:
            result[field] = supplied[field]
        elif field == "glossary" and (spec == "array" or (isinstance(spec, dict) and spec.get("type") == "array")):
            result[field] = products["terminology"]
        elif field == "status" and not field_conforms(spec, result[field], contract):
            intent = {"completed": "success", "refused": "unable", "unverifiable": "unable"}.get(result[field], "partial")
            result[field] = pick_status_value(contract, intent)
        elif field not in result and field in products:
            val = products[field]
            if field_conforms(spec, val, contract):
                result[field] = val

        if field not in result:
            if field not in required:
                continue
            result[field] = None
            issues.append({
                "code": "unresolved_contract_field",
                "field": field,
                "message": "Supply an evidence-based value in translations JSON contract_values or document the missing source.",
            })
        else:
            errors = _shape_errors(result[field], spec, field, root=contract)
            if errors:
                issues.append({"code": "contract_shape_mismatch", "field": field, "details": errors})
    return issues


def published_fields(result: dict, contract: Any) -> dict:
    """In a closed schema the internal QA and work index live beside the submitted view."""
    if is_closed_contract(contract):
        props = contract["properties"]
        return {k: v for k, v in result.items() if k in props}
    return result
