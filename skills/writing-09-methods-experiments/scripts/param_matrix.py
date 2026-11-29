#!/usr/bin/env python3
"""Reconcile parameters across 4 precedence tiers, build run metrics table, and run Lu 2026 failure-mode/provenance pre-scans."""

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

_CRASH_RE = re.compile(
    r"(?:\b(?:traceback\s*\(most recent call last\)|runtimeerror|valueerror|cuda out of memory|"
    r"oom|segmentation fault|nan\b|loss\s*[=:]\s*nan|exit(?:ed)?\s*(?:with\s*)?(?:code|status)\s*[:=]?\s*[1-9]\d*|"
    r"crashed|aborted|killed)\b)",
    re.I,
)
_ZERO_VAR_RE = re.compile(r"(?:±|\+/-|\b(?:std|sd|sem|variance)\s*[=:])\s*0+(?:\.0+)?%?(?![0-9.])", re.I)
_SEED_LIST_RE = re.compile(r"\b(?:random_)?seeds?\s*[=:]\s*\[?([0-9,\s]+)\]?", re.I)
_REPEAT_COUNT_RE = re.compile(r"\b(?:n_seeds|num_seeds|n_repeats|repeats)\s*[=:]\s*(\d+)", re.I)
_NEG_RES_RE = re.compile(
    r"\b(?:not significant|no significant|p\s*[=>]\s*0\.(?:0[5-9]|[1-9]\d*)|"
    r"null result|did not improve|failed to outperform|underperformed|no improvement)\b|"
    r"无显著差异|未显著提升|阴性结果|负结果",
    re.I,
)
_UNEXECUTED_RE = re.compile(
    r"\b(?:not run|not executed|skipped|to be tested|planned only|future experiment|omitted due to)\b|"
    r"未执行|尚未运行|拟开展|计划进行",
    re.I,
)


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
            conflicts.append({
                "parameter": full_name,
                "reason": "same_tier_conflict",
                "values": {f"{o['source']}:{o['locator']}": o["value"] for o in top_obs},
            })
            effective = top_obs[0]
            status = "conflict"
        elif len(all_distinct) > 1:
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


def render_run_metrics_md(runs: List[Dict[str, Any]], max_rows: int | None = None) -> str:
    lines = [
        "# Run & Baseline Observations",
        "",
        "| Run ID | Group / Arm | Split | Budget | Metric | Value | Source |",
        "|---|---|---|---|---|---|---|",
    ]
    subset = runs[:max_rows] if max_rows else runs
    for r in subset:
        lines.append(
            f"| `{r['id']}` | {r.get('group') or '—'} | {r.get('split') or '—'} | {r.get('budget') or '—'} | `{r['metric']}` | `{r['value']}{r.get('unit', '')}` | `{r['source']}:{r['locator']}` |"
        )
    if not runs:
        lines.append("| *(no tabular/log metrics auto-parsed; inspect reader/*.md)* | — | — | — | — | — | — |")
    elif max_rows and len(runs) > max_rows:
        lines.append(f"| *(+{len(runs) - max_rows} more rows in `run_metrics.md`)* | — | — | — | — | — | — |")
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

    return {
        "software_environment": f"imports={libs[:8]}" if libs else has_any("software", r"python\s*\d|pytorch|tensorflow|cuda|instrument|firmware|软件|版本"),
        "hardware_or_instrument": has_any("hardware", r"\b(?:gpu|a100|v100|rtx|cpu|ram|spectrometer|hplc|nmr)\b|硬件|仪器"),
        "random_seeds": has_any("seeds", r"\bseed\b|随机种子"),
        "repeats_and_unit": has_any("repeats", r"\b(?:repeats?|replicates?|n\s*=\s*\d+|folds?)\b|重复|平行"),
        "reproduction_command": has_any("command", r"\b(?:python3?|torchrun|bash|sh)\s+\S+|命令行|复现命令"),
        "dataset_and_splits": has_any("data_access", r"\b(?:train|val|validation|test|split|dataset|cohort)\b|数据集|划分"),
    }


def render_repro_gap_md(checks: Dict[str, str], ingested: Dict[str, Any]) -> str:
    lines = ["# Reproducibility & Gap Pre-Scan", "", "| Dimension | Index Status |", "|---|---|"]
    for k, v in checks.items():
        lines.append(f"| `{k}` | {v} |")
    if ingested.get("issues"):
        lines.extend(["", "## Ingestion Notes"])
        for iss in ingested["issues"]:
            lines.append(f"- `{iss['source']}` [{iss['code']}]: {iss['message']}")
    return "\n".join(lines).rstrip() + "\n"


def scan_failure_modes_and_provenance(
    ingested: Dict[str, Any],
    matrix: Dict[str, Any],
    case_data: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Pre-scan materials for Lu et al. (2026) failure modes (1/3/4/6) and provenance intake."""
    case = case_data or {}
    crashed_runs: List[Dict[str, Any]] = []
    suspicious_stats: List[Dict[str, Any]] = []
    negative_results: List[Dict[str, Any]] = []
    source_negative_hints: List[Dict[str, Any]] = []
    planned_vs_executed: List[Dict[str, Any]] = []
    source_unexecuted_hints: List[Dict[str, Any]] = []

    passages = ingested.get("passages", [])
    runs = ingested.get("run_observations", [])

    for p in passages:
        txt = p.get("text", "")
        src = p.get("path", "")
        loc = p.get("locator", "")
        kind = p.get("kind", "")
        if kind in ("run_log", "line", "command", "jsonl") and _CRASH_RE.search(txt):
            if not re.search(r"\b(?:0|zero|no|without)\s+errors?\b", txt, re.I):
                crashed_runs.append({"source": src, "locator": loc, "excerpt": txt[:180]})
        if _ZERO_VAR_RE.search(txt):
            suspicious_stats.append({"kind": "zero_variance", "source": src, "locator": loc, "excerpt": txt[:140]})
        if _NEG_RES_RE.search(txt):
            source_negative_hints.append({"source": src, "locator": loc, "excerpt": txt[:180]})
        if _UNEXECUTED_RE.search(txt):
            source_unexecuted_hints.append({"source": src, "locator": loc, "excerpt": txt[:180]})

    # Seed inventory (Mode 3)
    obs_seeds: set[str] = set()
    declared_counts: List[int] = []
    for o in ingested.get("param_observations", []):
        if _norm_param_name(o.get("name", "")) in ("seed", "seeds", "random_seed"):
            for tok in re.findall(r"\b\d+\b", str(o.get("value", ""))):
                obs_seeds.add(tok)
    for p in passages:
        for m in _SEED_LIST_RE.finditer(p.get("text", "")):
            for tok in re.findall(r"\b\d+\b", m.group(1)):
                obs_seeds.add(tok)
        for m in _REPEAT_COUNT_RE.finditer(p.get("text", "")):
            declared_counts.append(int(m.group(1)))

    # Arm / ablation / budget fairness (Mode 4)
    groups = sorted({str(r.get("group")) for r in runs if r.get("group")})
    budgets_by_group = defaultdict(set)
    for r in runs:
        if r.get("group") and r.get("budget"):
            budgets_by_group[str(r["group"])].add(str(r["budget"]))
    budget_mismatches = []
    distinct_budgets = sorted({b for s in budgets_by_group.values() for b in s})
    if len(distinct_budgets) > 1:
        budget_mismatches = [{"group": g, "budgets": sorted(bs)} for g, bs in budgets_by_group.items()]

    # Pull inline structured provenance if case.json supplies it
    for container in (case, case.get("inputs") if isinstance(case.get("inputs"), dict) else {}):
        if isinstance(container.get("planned_vs_executed"), list):
            for it in container["planned_vs_executed"]:
                if isinstance(it, dict):
                    planned_vs_executed.append(it)
        if isinstance(container.get("negative_results"), list):
            for it in container["negative_results"]:
                negative_results.append(it if isinstance(it, dict) else {"finding": str(it)})

    has_run_artifacts = bool(runs) or any(s.get("role") in ("run_log", "results_table") for s in ingested.get("sources", []))

    return {
        "schema_version": "writing-09-provenance-scan/v1",
        "is_protocol_only": not has_run_artifacts and bool(planned_vs_executed or source_unexecuted_hints),
        "mode_1_signals": {
            "crashed_runs": crashed_runs[:20],
            "suspicious_stats": suspicious_stats[:20],
        },
        "mode_3_seed_inventory": {
            "observed_seeds": sorted(obs_seeds, key=lambda x: (len(x), x)),
            "observed_seed_count": len(obs_seeds),
            "declared_repeat_counts": sorted(set(declared_counts)),
        },
        "mode_4_fairness": {
            "groups": groups,
            "has_ablation_arm": any("ablat" in g.lower() or "w/o" in g.lower() or "without" in g.lower() for g in groups),
            "budget_mismatches": budget_mismatches,
        },
        "planned_vs_executed": planned_vs_executed[:30],
        "negative_results": negative_results[:30],
        "source_unexecuted_hints": source_unexecuted_hints[:20],
        "source_negative_hints": source_negative_hints[:20],
    }


def render_provenance_scan_md(scan: Dict[str, Any], is_zh: bool = False) -> str:
    seeds = scan.get("mode_3_seed_inventory", {})
    m1 = scan.get("mode_1_signals", {})
    m4 = scan.get("mode_4_fairness", {})
    lines = [
        "## 5. Provenance & Lu (2026) Failure-Mode Pre-Scan",
        f"- **Observed seeds** (`Mode 3`): `{seeds.get('observed_seeds') or []}` (count={seeds.get('observed_seed_count', 0)})",
        f"- **Log error/crash signals** (`Mode 1`): {len(m1.get('crashed_runs', []))} | **Zero-variance stats**: {len(m1.get('suspicious_stats', []))}",
        f"- **Arms & Fairness** (`Mode 4`): groups=`{m4.get('groups', [])}` | budget_mismatches={len(m4.get('budget_mismatches', []))}",
        f"- **Planned/Skipped candidates** (`Mode 6`): {len(scan.get('planned_vs_executed', []))} | **Negative/null signals**: {len(scan.get('negative_results', []))}",
    ]
    for c in m1.get("crashed_runs", [])[:5]:
        lines.append(f"  - `[Mode 1 crash]` `{c['source']}:{c['locator']}` — {c['excerpt']}")
    for n in scan.get("negative_results", [])[:5]:
        lines.append(f"  - `[Negative result]` {n.get('arm') or n.get('source', '')}: {n.get('finding') or n.get('excerpt', '')}")
    for pve in scan.get("planned_vs_executed", [])[:5]:
        lines.append(f"  - `[Planned/Executed]` `{pve.get('experiment', pve.get('id', '?'))}` executed={pve.get('executed')}: {pve.get('skip_reason') or pve.get('excerpt', '')}")
    return "\n".join(lines).rstrip() + "\n"
