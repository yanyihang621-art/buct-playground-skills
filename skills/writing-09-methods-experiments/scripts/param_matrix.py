#!/usr/bin/env python3
"""Reconcile parameters across 4 precedence tiers, build run metrics table, and scan reproducibility gaps."""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List

TIER_RANK = {"code_default": 1, "config": 2, "cli_override": 3, "run_log": 4}
PARAM_ALIASES = {
    "lr": "learning_rate",
    "learning_rate": "learning_rate",
    "学习率": "learning_rate",
    "bs": "batch_size",
    "batch_size": "batch_size",
    "批量大小": "batch_size",
    "批大小": "batch_size",
    "seed": "seed",
    "random_seed": "seed",
    "随机种子": "seed",
    "epochs": "epochs",
    "max_epochs": "max_epochs",
    "训练轮数": "epochs",
    "warmup_steps": "warmup_steps",
    "dropout": "dropout",
    "weight_decay": "weight_decay",
}


def _norm_param_name(name: str) -> str:
    low = name.strip().lower().replace("-", "_")
    return PARAM_ALIASES.get(low, name.strip())


def _norm_val(val: Any) -> str:
    s = str(val).strip()
    try:
        d = Decimal(s)
        if d.is_finite():
            return format(d.normalize(), "f") if "e" in str(d.normalize()).lower() else str(d.normalize())
    except InvalidOperation:
        pass
    return s.casefold()


def reconcile_parameters(observations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Reconcile parameter observations across code_default < config < cli_override < run_log."""
    grouped: Dict[tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for obs in observations:
        canon = _norm_param_name(obs["name"])
        scope = obs.get("scope") or ""
        grouped[(scope, canon)].append(obs)

    rows: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    overrides: List[Dict[str, Any]] = []

    for (scope, canon), obs_list in sorted(grouped.items()):
        full_name = f"{scope}.{canon}" if scope else canon
        # Deduplicate exact (tier, source, locator, value)
        unique_obs = []
        seen = set()
        for o in obs_list:
            sig = (o.get("tier"), o["source"], o["locator"], str(o["value"]))
            if sig not in seen:
                seen.add(sig)
                unique_obs.append(o)

        by_tier: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for o in unique_obs:
            by_tier[TIER_RANK.get(o.get("tier", "config"), 2)].append(o)

        highest_rank = max(by_tier)
        top_obs = by_tier[highest_rank]
        top_distinct = {_norm_val(o["value"]): o for o in top_obs}
        all_distinct = {_norm_val(o["value"]): o for o in unique_obs}

        if len(top_distinct) > 1:
            # Genuine unresolved conflict at the SAME precedence tier!
            conflicts.append({
                "parameter": full_name,
                "reason": "same_tier_conflict",
                "values": {f"{o['source']}:{o['locator']}": o["value"] for o in top_obs},
            })
            effective = top_obs[0]
            status = "conflict"
        elif len(all_distinct) > 1 and highest_rank == 2 and 4 in by_tier:
            # Unreachable branch, covered below when highest_rank == 4
            effective = top_obs[0]
            status = "resolved"
        elif len(all_distinct) > 1:
            # Check if lower-tier values were cleanly overridden by a higher tier
            lower_vals = {_norm_val(o["value"]) for r, lst in by_tier.items() if r < highest_rank for o in lst}
            top_val_key = next(iter(top_distinct))
            if lower_vals - {top_val_key}:
                overrides.append({
                    "parameter": full_name,
                    "effective_value": top_obs[0]["value"],
                    "effective_tier": top_obs[0]["tier"],
                    "effective_source": f"{top_obs[0]['source']}:{top_obs[0]['locator']}",
                    "overridden": [
                        {"value": o["value"], "tier": o["tier"], "source": f"{o['source']}:{o['locator']}"}
                        for r, lst in sorted(by_tier.items()) if r < highest_rank for o in lst
                        if _norm_val(o["value"]) != top_val_key
                    ],
                })
            effective = top_obs[0]
            status = "overridden_resolved"
        else:
            effective = top_obs[0]
            status = "consistent"

        rows.append({
            "name": full_name,
            "base_name": canon,
            "scope": scope,
            "value": effective["value"],
            "unit": next((o["unit"] for o in unique_obs if o.get("unit")), ""),
            "target_component": next((o["target_component"] for o in unique_obs if o.get("target_component")), ""),
            "effective_tier": effective.get("tier", "config"),
            "source": effective["source"],
            "locator": effective["locator"],
            "status": status,
            "all_observations": unique_obs,
        })

    return {
        "schema_version": "writing-09-parameter-matrix/v2",
        "parameter_count": len(rows),
        "parameters": rows,
        "overrides": overrides,
        "conflicts": conflicts,
    }


def render_parameter_matrix_md(matrix: Dict[str, Any], is_zh: bool = False) -> str:
    lines = [
        "# 参数与来源矩阵 (Parameter Provenance Matrix)" if is_zh else "# Parameter Provenance Matrix",
        "",
        "| Parameter | Effective Value | Unit | Effective Tier | Source | Status |",
        "|---|---|---|---|---|---|",
    ]
    for p in matrix.get("parameters", []):
        lines.append(
            f"| `{p['name']}` | `{p['value']}` | {p.get('unit') or '—'} | {p['effective_tier']} | `{p['source']}:{p['locator']}` | {p['status']} |"
        )
    if not matrix.get("parameters"):
        lines.append("| *(none indexed)* | — | — | — | — | — |")
    if matrix.get("overrides"):
        lines.extend(["", "## Precedence Overrides (Lower Tier -> Effective Run/CLI Value)"])
        for ov in matrix["overrides"]:
            old_str = ", ".join(f"{x['value']} ({x['tier']} @ {x['source']})" for x in ov["overridden"])
            lines.append(f"- **`{ov['parameter']}`**: effective `{ov['effective_value']}` ({ov['effective_tier']} @ `{ov['effective_source']}`) overrides {old_str}")
    if matrix.get("conflicts"):
        lines.extend(["", "## Same-Tier Unresolved Conflicts (Disclose & Confirm)"])
        for c in matrix["conflicts"]:
            vals = "; ".join(f"`{k}` -> `{v}`" for k, v in c["values"].items())
            lines.append(f"- **`{c['parameter']}`**: {vals}")
    return "\n".join(lines).rstrip() + "\n"


def render_run_metrics_md(runs: List[Dict[str, Any]]) -> str:
    lines = [
        "# Run & Baseline Observations",
        "",
        "| Run ID | Group / Arm | Split | Budget | Metric | Value | Source |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        lines.append(
            f"| `{r['id']}` | {r.get('group') or '—'} | {r.get('split') or '—'} | {r.get('budget') or '—'} | `{r['metric']}` | `{r['value']}{r.get('unit', '')}` | `{r['source']}:{r['locator']}` |"
        )
    if not runs:
        lines.append("| *(no tabular/log metrics auto-parsed; inspect reader/*.md)* | — | — | — | — | — | — |")
    return "\n".join(lines).rstrip() + "\n"


def scan_repro_gaps(ingested: Dict[str, Any], matrix: Dict[str, Any]) -> Dict[str, Any]:
    """Scan indexed materials for key reproducibility dimensions without false-failing wet-lab/design tasks."""
    setup = ingested.get("setup_obs", {})
    all_text = "\n".join(p["text"] for p in ingested.get("passages", []))
    libs = ingested.get("detected_libraries", [])

    def has_any(setup_key: str, regex: str) -> str:
        if setup.get(setup_key):
            e = setup[setup_key][0]
            return f"found (`{e['source']}:{e['locator']}`)"
        if re.search(regex, all_text, re.I):
            return "mentioned_in_text (verify locator in reader)"
        return "not_found_in_indexed_materials"

    checks = {
        "software_environment": f"imports={libs[:8]}" if libs else has_any("software", r"python\s*\d|pytorch|tensorflow|cuda|instrument|firmware|软件|版本"),
        "hardware_or_instrument": has_any("hardware", r"\b(?:gpu|a100|v100|rtx|cpu|ram|spectrometer|hplc|nmr)\b|硬件|仪器"),
        "random_seeds": has_any("seeds", r"\bseed\b|随机种子"),
        "repeats_and_unit": has_any("repeats", r"\b(?:repeats?|replicates?|n\s*=\s*\d+|folds?)\b|重复|平行"),
        "reproduction_command": has_any("command", r"\b(?:python3?|torchrun|bash|sh)\s+\S+|命令行|复现命令"),
        "dataset_and_splits": has_any("data_access", r"\b(?:train|val|validation|test|split|dataset|cohort)\b|数据集|划分"),
    }
    return checks


def render_repro_gap_md(checks: Dict[str, str], ingested: Dict[str, Any]) -> str:
    lines = ["# Reproducibility & Gap Pre-Scan", "", "| Dimension | Index Status |", "|---|---|"]
    for k, v in checks.items():
        lines.append(f"| `{k}` | {v} |")
    if ingested.get("issues"):
        lines.extend(["", "## Ingestion Notes"])
        for iss in ingested["issues"]:
            lines.append(f"- `{iss['source']}` [{iss['code']}]: {iss['message']}")
    return "\n".join(lines).rstrip() + "\n"
