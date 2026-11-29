#!/usr/bin/env python3
"""Verify Methods & Experiments deliverables: separate genuine blocking contradictions from advisory warnings."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Dict, List

from evidence import IndexStore, check_numbers, normalize_text, verify as verify_quote
from param_matrix import _norm_param_name
from parameter_claims import (
    LINK,
    ParameterNames,
    TOKEN,
    UNIT_AFTER,
    decimal,
    manuscript_clauses,
    plain,
    same_number,
    value_present,
    verify_derivations,
)
from pdf_utils import write_json_atomic

TOPICS = {
    "steps": r"procedur|protocol|method|workflow|process|方法|步骤|工艺|操作|实施|流程|制备",
    "setup": r"experimental|setup|apparatus|equipment|environment|design|setting|实验|设置|装置|环境|仪器|设计",
    "parameters": r"parameter|hyperparameter|setting|condition|dose|measurement|参数|设置|条件|剂量|测量",
    "datasets": r"dataset|splits?|cohort|samples?|population|specimen|participants?|materials|数据|划分|样品|样本|材料|受试|队列|试件",
    "baselines": r"baseline|control|compar(?:ison|ator)|ablation|对照|消融|基线|比较|对比",
    "limits": r"reproduc|limitation|scope|uncertaint|boundar|repeatab|限制|局限|复现|适用|边界|不确定",
}
PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME)\b|\[(?:insert|placeholder)\b", re.I)
GENERIC_LIMITS = [
    r"there is still room for improvement",
    r"we leave .* for future work",
    r"experiments can be further expanded in the future",
    r"仍存在一定改进空间",
    r"未来将进一步探索",
    r"有待后续深入研究",
]
HEAD_RE = re.compile(r"^\s*#{1,6}\s+(.+)$")
TEST_GROUP = r"(?:\btest(?:ing)?\s+(?:set|split|fold|data|cohort|samples?)\b|测试(?:数据|集|组|样本))"
TUNING = r"(?:\b(?:tun(?:e|ing|ed)|model selection|threshold selection|hyperparameter selection)\b|(?:调参|调优|选择(?:模型|阈值|超参数)))"
NEGATION = r"\b(?:not|never|without|excluded|no)\b|未(?:曾|被)?|不(?:得|曾|被|参与|用于|使用|作)|禁止|排除"
TEST_FOR_TUNING = re.compile(
    TEST_GROUP + r"[^.;。；\n]{0,50}?(?:used|employed|用于|参与|用来|without)\s*[^.;。；\n]{0,32}?" + TUNING
    + r"|(?:used?|using|employed?|使用|利用|用)\s*(?:the\s+|独立的?)?" + TEST_GROUP
    + r"\s*(?:to|for|以|来|进行|做|用于)\s*(?:hyperparameter\s+)?" + TUNING
    + r"|" + TUNING + r"\s+(?:on|using|with)\s+(?:the\s+)?" + TEST_GROUP,
    re.I,
)
OVERRIDE_CUE_RE = re.compile(r"\b(?:default|overrid(?:e|es|den)|cli|flag|argparse|baseline|prior)\b|默认|覆盖", re.I)


def _sections(text: str):
    title, body = "", []
    res = []
    for line in plain(text).splitlines():
        m = HEAD_RE.match(line)
        if m:
            res.append((title, "\n".join(body)))
            title, body = m[1], []
        else:
            body.append(line)
    res.append((title, "\n".join(body)))
    return res


def _check_parameters(chapter: str, matrix: Dict[str, Any], warnings: list) -> tuple[list, dict]:
    """Check explicit parameter=value assignments in prose against reconciled matrix."""
    errors = []
    params = matrix.get("parameters", [])
    conflicts = {c.get("parameter"): c.get("values", {}) for c in matrix.get("conflicts", [])}
    clauses = list(manuscript_clauses(chapter))
    names = ParameterNames([str(row.get("name", "")) for row in params] + list(conflicts))

    matched = missing = 0
    for row in params:
        name = str(row.get("name", "")).strip()
        value = row.get("value")
        status = row.get("status", "consistent")
        source_unit = str(row.get("unit") or "")
        if not name or value is None:
            continue
        all_obs = row.get("all_observations") or []
        conflict_vals = list(conflicts.get(name, {}).values())
        allowed_effective = conflict_vals if status == "conflict" and conflict_vals else [value]
        all_observed_vals = [o["value"] for o in all_obs if o.get("value") is not None] or allowed_effective

        numeric = all(decimal(v) is not None for v in allowed_effective)
        fractional = bool(re.search(r"dropout|accuracy|fraction|proportion|macro_f1|recall|precision|specificity", name, re.I))
        pairs = []
        mentioned = False

        for idx, line, heading in clauses:
            for label in names.matches(name, line, heading):
                mentioned = True
                tail = line[label.end():].lstrip()
                link = LINK.match(tail)
                rhs = tail[link.end():].lstrip("'\"")
                # Skip when prose discusses an overridden default explicitly
                pool = all_observed_vals if (status == "overridden_resolved" and OVERRIDE_CUE_RE.search(line)) else allowed_effective
                if numeric:
                    token = TOKEN.match(rhs)
                    if token:
                        unit = UNIT_AFTER.match(rhs[token.end():])
                        actual_unit = unit[1] if unit else ""
                        good = any(same_number(v, token[0], source_unit, actual_unit, fractional) for v in pool)
                        pairs.append((idx, token[0] + actual_unit, good))
                elif any(value_present(v, rhs[:len(str(v)) + 5]) for v in pool):
                    pairs.append((idx, rhs[:40], True))
                elif re.match(r"^[=:|]", tail) and (word := re.match(r"[\w./+-]+", rhs)):
                    pairs.append((idx, word[0], False))

        if any(g for _, _, g in pairs):
            matched += 1
        else:
            missing += 1
            if not pairs:
                warnings.append({
                    "check": "parameter_prose_consistency",
                    "reason": "check_paraphrase_or_attachment" if mentioned else "table_only_parameter",
                    "parameter": name,
                    "source": row.get("source"),
                    "locator": row.get("locator"),
                })

        for idx, observed, good in pairs:
            if not good:
                errors.append({
                    "check": "parameter_prose_contradiction",
                    "reason": "parameter_prose_contradiction",
                    "parameter": name,
                    "expected": allowed_effective[0] if len(allowed_effective) == 1 else allowed_effective,
                    "observed": observed,
                    "line": idx,
                    "source": row.get("source"),
                    "locator": row.get("locator"),
                })

    total = matched + missing
    metrics = {
        "matched_parameter_count": matched,
        "comparable_parameter_count": total,
        "parameter_prose_consistency": round(matched / total, 4) if total else None,
    }
    return errors, metrics


def _check_datasets(chapter: str, datasets: list) -> list:
    errors = []
    names = [str(d.get("name")) for d in datasets if isinstance(d, dict) and d.get("name")]
    for ds in datasets:
        if not isinstance(ds, dict) or not ds.get("name"):
            continue
        name = str(ds["name"])
        exp_ver = str(ds.get("version") or "").strip()
        exp_splits = re.findall(r"\d+(?:\.\d+)?", str(ds.get("splits") or ""))
        for num, line in enumerate(plain(chapter).splitlines(), 1):
            if name.casefold() not in line.casefold():
                continue
            if sum(n.casefold() in line.casefold() for n in names) > 1:
                continue
            ver_m = re.search(re.escape(name) + r"\s*[(,（]?\s*(?:version|版本)\s*[:=]?\s*(v?\d[\w.-]*)", line, re.I)
            if exp_ver and ver_m:
                obs_v = ver_m[1].rstrip(".").casefold().removeprefix("v")
                if obs_v != exp_ver.casefold().removeprefix("v"):
                    errors.append({
                        "check": "dataset_consistency",
                        "reason": "dataset_version_contradiction",
                        "dataset": name,
                        "expected": exp_ver,
                        "observed": ver_m[1],
                        "line": num,
                    })
            ratio_m = re.search(
                r"(?:splits?|划分(?:比例)?)[\s=:为]*((?:\d+(?:\.\d+)?%?\s*[/：:]\s*){1,3}\d+(?:\.\d+)?%?)",
                line, re.I,
            )
            if ratio_m and exp_splits and re.fullmatch(r"\s*(?:\d+(?:\.\d+)?%?\s*[/：:]\s*){1,3}\d+(?:\.\d+)?%?\s*", str(ds.get("splits") or "")):
                obs = re.findall(r"\d+(?:\.\d+)?", ratio_m[1])
                a, b = [float(x) for x in exp_splits], [float(x) for x in obs]
                if len(a) != len(b) or not sum(a) or not sum(b) or any(abs(x / sum(a) - y / sum(b)) > 1e-6 for x, y in zip(a, b)):
                    errors.append({
                        "check": "dataset_consistency",
                        "reason": "dataset_split_contradiction",
                        "dataset": name,
                        "expected": ds["splits"],
                        "observed": ratio_m[1],
                        "line": num,
                    })
    return errors


def _tuning_claims(text: str):
    out = []
    for i, line in enumerate(plain(text).splitlines(), 1):
        for part in re.split(r"[。；;]|\.\s+(?=[A-Z])", line):
            for match in TEST_FOR_TUNING.finditer(part):
                ctx = part[max(0, match.start() - 18):match.end()]
                ctx = re.split(r",\s*(?:but|whereas)\b|，但", ctx, flags=re.I)[-1]
                out.append((not bool(re.search(NEGATION, ctx, re.I)), i, match[0]))
    return out


def _changed_negation(prose: str, source_statements: list[str]) -> list[dict]:
    neg = re.compile(r"\b(?:no|not|never|without)\b|并未|没有|不曾|未曾|未|不", re.I)

    def sig(sentence: str):
        s = re.sub(r"^\s*[A-Za-z\u3400-\u9fff _-]{1,28}[:：]\s+", "", sentence)
        low = neg.sub("", s.casefold())
        toks = re.findall(r"[a-z]+|[0-9.]+|[\u3400-\u9fff]", low)
        norm = [w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in toks]
        return tuple(w for w in norm if w not in {"a", "an", "the", "do", "does", "did", "."})

    props: dict[tuple, set[bool]] = {}
    for src in source_statements:
        for stmt in re.split(r"[。!！?？;；]|\.\s|[\r\n]", plain(src)):
            k = sig(stmt)
            if len(k) >= 4:
                props.setdefault(k, set()).add(bool(neg.search(stmt)))
    errs = []
    for i, line in enumerate(plain(prose).splitlines(), 1):
        for stmt in re.split(r"[。!！?？;；]|\.\s", line):
            k = sig(stmt)
            known = props.get(k, set())
            if len(known) == 1 and bool(neg.search(stmt)) not in known:
                errs.append({
                    "check": "negation_fidelity",
                    "reason": "source_statement_negation_reversed",
                    "line": i,
                    "excerpt": stmt[:200],
                })
    return errs


def _check_swapped_arms(chapter: str, run_obs: list[dict]) -> list[dict]:
    """Detect if prose attributes group A's distinctive metric value exclusively to group B."""
    if not run_obs:
        return []
    by_metric: dict[str, list[dict]] = {}
    for r in run_obs:
        if r.get("group") and r.get("metric") and r.get("value"):
            by_metric.setdefault((r["metric"].lower(), r.get("split", "").lower(), r.get("budget", "").lower()), []).append(r)

    errors = []
    for (metric, _, _), rows in by_metric.items():
        if len(rows) < 2:
            continue
        group_vals = {r["group"]: r["value"].rstrip("%") for r in rows}
        if len(set(group_vals.values())) < 2:
            continue
        for ln_no, line in enumerate(plain(chapter).splitlines(), 1):
            for clause in re.split(r"\.(?!\d)|[;。；]|,\s*(?:while|whereas|and)\b", line, flags=re.I):
                present_groups = [g for g in group_vals if re.search(r"(?<![A-Za-z0-9_])" + re.escape(g) + r"(?![A-Za-z0-9_])", clause, re.I)]
                if len(present_groups) != 1:
                    continue
                g = present_groups[0]
                own_val = group_vals[g]
                other_vals = {ov for og, ov in group_vals.items() if og != g and ov != own_val}
                if not re.search(re.escape(own_val), clause):
                    for ov in other_vals:
                        if re.search(r"(?<![0-9.])" + re.escape(ov) + r"(?![0-9.])", clause) and metric.split("_")[-1] in clause.lower():
                            errors.append({
                                "check": "run_comparison_fidelity",
                                "reason": "swapped_arm_metric",
                                "group": g,
                                "expected_value": own_val,
                                "observed_other_value": ov,
                                "metric": metric,
                                "line": ln_no,
                            })
                            break
    return errors


def _verify_claim_evidence(claims: list, index_store: IndexStore) -> tuple[list, list]:
    errors = []
    verified = []
    for i, entry in enumerate(claims or []):
        if not isinstance(entry, dict):
            continue
        quote = str(entry.get("quote") or entry.get("quote_snippet") or "").strip()
        anchor = str(entry.get("anchor") or entry.get("locator") or "").strip()
        doc_id = str(entry.get("doc_id") or entry.get("paper_id") or "").strip()
        if not doc_id and entry.get("source"):
            src = str(entry["source"])
            matched_item = next((it for it in index_store.entries if it.get("path") == src), None)
            if matched_item:
                doc_id = matched_item["paper_id"]
        if not quote:
            continue
        res = verify_quote(quote, anchor, doc_id or "doc_01", index_store)
        if res["match"] in ("unverified", "too_short"):
            errors.append({
                "check": "claim_evidence",
                "reason": "unverified_quote",
                "row": i,
                "quote": quote[:120],
                "anchor": anchor,
            })
        else:
            verified.append({**entry, "verification": res})
    return errors, verified


def verify_methods(
    chapter_md: str,
    ingested: Dict[str, Any],
    matrix: Dict[str, Any],
    ledger: Dict[str, Any],
    index_store: IndexStore,
    *,
    task_mode: str = "full_methods_exp",
) -> Dict[str, Any]:
    must_fix: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    if not chapter_md.strip():
        must_fix.append({"check": "completeness", "reason": "empty_manuscript"})
    if PLACEHOLDER_RE.search(chapter_md):
        must_fix.append({"check": "completeness", "reason": "unresolved_placeholder"})

    # 1. Parameter prose contradictions
    p_errs, p_metrics = _check_parameters(chapter_md, matrix, warnings)
    must_fix.extend(p_errs)

    # 2. Derivation arithmetic check
    deriv_errs = verify_derivations(ledger.get("derivations") or [], index_store=index_store)
    for de in deriv_errs:
        must_fix.append({"check": "derivations", **de})

    # 3. Claim evidence verification via IndexStore (with anchor relocation)
    ev_errs, verified_claims = _verify_claim_evidence(ledger.get("claim_evidence") or [], index_store)
    must_fix.extend(ev_errs)

    # 4. Dataset version / split contradictions
    datasets = list(ledger.get("datasets") or [])
    for item in ingested.get("sections_raw", {}).get("datasets", []):
        if isinstance(item.get("value"), dict):
            datasets.append(item["value"])
    must_fix.extend(_check_datasets(chapter_md, datasets))

    # 5. Test set tuning leakage & negation flips
    setup_obs = ingested.get("setup_obs", {})
    setup_stmts = [str(x["value"]) for k in ("train_protocol", "val_protocol", "test_protocol") for x in setup_obs.get(k, [])]
    prose_passages = [p["text"] for p in ingested.get("passages", []) if p.get("kind") in ("protocol_or_draft", "docx", "block", "line", "structured")]
    source_roles = {elig for s in (setup_stmts + prose_passages) for elig, _, _ in _tuning_claims(s)}
    if len(source_roles) == 1:
        for elig, ln, quote in _tuning_claims(chapter_md):
            if elig not in source_roles:
                must_fix.append({
                    "check": "train_val_test_separation",
                    "reason": "test_set_tuning_polarity_disagrees",
                    "line": ln,
                    "excerpt": quote,
                })
    lim_stmts = [str(item["value"]) for item in ingested.get("sections_raw", {}).get("limitations", []) if isinstance(item.get("value"), str)]
    must_fix.extend(_changed_negation(chapter_md, lim_stmts + setup_stmts + prose_passages))

    # 6. Swapped experimental group metrics
    must_fix.extend(_check_swapped_arms(chapter_md, ingested.get("run_observations", [])))

    # Advisory warnings only (NEVER cause partial!)
    secs = _sections(chapter_md)
    prose = "\n".join(b for _, b in secs)
    for pat in GENERIC_LIMITS:
        if re.search(pat, prose, re.I):
            warnings.append({"check": "limitations_specificity", "reason": "generic_limitation_cliche", "pattern": pat})

    for conflict in matrix.get("conflicts", []):
        pname = conflict.get("parameter", "")
        if pname and pname.split(".")[-1].replace("_", " ").casefold() not in prose.casefold() and pname.casefold() not in prose.casefold():
            warnings.append({"check": "conflict_disclosure", "reason": "undisclosed_source_conflict", "parameter": pname})

    if task_mode == "full_methods_exp":
        for topic, pat in TOPICS.items():
            in_sec = any(re.search(pat, title, re.I) and body.strip() for title, body in secs)
            in_prose = bool(re.search(pat, prose, re.I))
            if not (in_sec or in_prose):
                warnings.append({"check": "six_element_coverage", "reason": "six_element_coverage_hint", "topic": topic})

    # Optional advisory check of prose numbers vs indexed sources + derivations
    ev_texts = [p["text"] for p in ingested.get("passages", [])]
    ev_texts.extend(str(d.get("value", "")) for d in (ledger.get("derivations") or []) if isinstance(d, dict))
    ungrounded_nums = check_numbers(chapter_md, ev_texts)
    if ungrounded_nums:
        warnings.append({
            "check": "number_grounding_hint",
            "reason": "unverified_prose_quantity",
            "numbers": ungrounded_nums[:12],
        })

    checks = {
        "completeness": not any(m["check"] == "completeness" for m in must_fix),
        "parameter_prose_consistency": not any(m["check"] == "parameter_prose_contradiction" for m in must_fix),
        "derivations": not any(m["check"] == "derivations" for m in must_fix),
        "claim_evidence": not any(m["check"] == "claim_evidence" for m in must_fix),
        "dataset_consistency": not any(m["check"] == "dataset_consistency" for m in must_fix),
        "train_val_test_separation": not any(m["check"] == "train_val_test_separation" for m in must_fix),
        "negation_fidelity": not any(m["check"] == "negation_fidelity" for m in must_fix),
        "run_comparison_fidelity": not any(m["check"] == "run_comparison_fidelity" for m in must_fix),
    }

    return {
        "schema_version": "writing-09-qa/v2",
        "passed": len(must_fix) == 0,
        "checks": checks,
        "must_fix": must_fix,
        "warnings": warnings,
        "verified_claims_count": len(verified_claims),
        "metrics": {
            **p_metrics,
            "parameter_count": matrix.get("parameter_count", 0),
            "conflict_count": len(matrix.get("conflicts", [])),
            "run_metric_count": len(ingested.get("run_observations", [])),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Writing 09 draft against indexed evidence.")
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--draft", required=True, type=Path)
    parser.add_argument("--ledger", type=Path, default=None)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    ingested = json.loads((args.work / "ingested.json").read_text(encoding="utf-8-sig"))
    matrix = json.loads((args.work / "parameter_matrix.json").read_text(encoding="utf-8-sig"))
    index_entries = json.loads((args.work / "index.json").read_text(encoding="utf-8-sig"))
    ledger = json.loads(args.ledger.read_text(encoding="utf-8-sig")) if args.ledger and args.ledger.is_file() else {}
    rep = verify_methods(args.draft.read_text(encoding="utf-8-sig"), ingested, matrix, ledger, IndexStore(index_entries))
    write_json_atomic(args.out, rep)
    print(json.dumps({"passed": rep["passed"], "must_fix": len(rep["must_fix"]), "warnings": len(rep["warnings"])}))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
