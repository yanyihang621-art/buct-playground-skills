#!/usr/bin/env python3
"""Self-test suite for writing-02-polishing v6."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from finalize import run_finalize
from prepare import run_prepare
from terminology_audit import extract_manuscript_glossary
from text_utils import (
    extract_citation_tokens,
    extract_numeric_tokens,
    write_json_atomic,
    write_text_lf,
)
from verify_polish import language_diagnostics


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _run_case(base: Path, name: str, files: dict, case_obj: dict, edits_obj=None, draft_txt=None, answer_obj=None, formats=None):
    in_d = base / name / "in"
    wk_d = base / name / "work"
    out_d = base / name / "out"
    in_d.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = in_d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            write_text_lf(p, content)
    write_json_atomic(in_d / "case.json", case_obj)
    meta = run_prepare(in_d, in_d / "case.json", wk_d, out_d)
    skel = _read_json(out_d / "result.json")

    edits_p = None
    if edits_obj is not None:
        edits_p = wk_d / "edits.json"
        write_json_atomic(edits_p, edits_obj)
    draft_p = None
    if draft_txt is not None:
        draft_p = wk_d / "polished_draft.md"
        write_text_lf(draft_p, draft_txt)
    ans_p = None
    if answer_obj is not None:
        ans_p = wk_d / "answer.json"
        write_json_atomic(ans_p, answer_obj)

    rc = run_finalize(
        in_d / "case.json", wk_d, out_d,
        edits_path=edits_p, draft_path=draft_p, answer_path=ans_p, formats=formats,
    )
    res = _read_json(out_d / "result.json")
    val = _read_json(wk_d / "validation_report.json")
    return {"rc": rc, "meta": meta, "skeleton": skel, "result": res, "validation": val, "out": out_d, "work": wk_d}


def test_1_sparse_edits_and_early_skeleton(base: Path):
    draft = (
        "# Abstract\n\n"
        "| Metric | Value |\n"
        "|---|---|\n"
        "| F1 | 92.4% |\n\n"
        "The paired measurements was repeatable at 8 Hz (Table 1).\n"
        "The baseline model retained stable accuracy across five folds [3].\n"
    )
    case = {
        "case_id": "t1_sparse",
        "register": "abstract",
        "output_contract": {"type": "object", "required": ["case_id", "status", "polished_manuscript"]},
    }
    res1 = _run_case(base, "t1_prep", {"draft.md": draft}, case, edits_obj={"sentences": []})
    assert res1["skeleton"]["case_id"] == "t1_sparse"
    assert res1["skeleton"]["status"] == "partial"

    guarded = _read_json(res1["work"] / "guarded_sentences.json")
    target_sid = next(s["sent_id"] for s in guarded["sentences"] if "was repeatable" in s["source_text"])
    edits = {
        "sentences": [{
            "sent_id": target_sid,
            "polished_text": "The paired measurements were repeatable at 8 Hz (Table 1).",
            "edit_type": "grammar:agreement",
            "rationale": "Plural subject 'measurements' takes 'were'.",
        }]
    }
    res = _run_case(base, "t1", {"draft.md": draft}, case, edits_obj=edits)
    assert res["rc"] == 0, res["validation"]
    assert res["result"]["status"] in ("completed", "success")
    assert "were repeatable at 8 Hz (Table 1)." in res["result"]["polished_manuscript"]
    assert "|---|---|" in res["result"]["polished_manuscript"]
    return {"passed": True, "edited_count": res["validation"]["edited_count"]}


def test_2_zero_false_positive_benign_polishing(base: Path):
    draft = (
        "# Results\n\n"
        "The Support Vector Machine (SVM) achieved 88.5% accuracy (Table 1) [3].\n"
        "Also support vector machines (SVM) converged rapidly.\n"
        "More and more studies can make better predictions due to the fact that pre-training helps.\n"
        "本研究不仅提升了准确率，而且保持了低方差（图 1）。\n"
        "The results shows that higher temperature may increase yield.\n"
    )
    case = {"case_id": "t2_benign", "register": "journal_article"}
    prep = _run_case(base, "t2_prep", {"draft.md": draft}, case, edits_obj={"sentences": []})
    guarded = _read_json(prep["work"] / "guarded_sentences.json")
    sids = {s["sent_id"]: s["source_text"] for s in guarded["sentences"] if s["role"] == "prose"}
    edits_list = []
    for sid, txt in sids.items():
        if "achieved 88.5%" in txt:
            edits_list.append({
                "sent_id": sid,
                "polished_text": "As shown in Table 1, the Support Vector Machine (SVM) achieved 88.5% accuracy [3].",
                "edit_type": "style:flow",
                "rationale": "Front the table reference cleanly while retaining exact metric and citation.",
            })
        elif "More and more" in txt:
            edits_list.append({
                "sent_id": sid,
                "polished_text": "An increasing number of studies improve predictions because pretraining helps.",
                "edit_type": "register:concision",
                "rationale": "Replace conversational 'More and more', 'can make better', and wordy 'due to the fact that'.",
            })
        elif "不仅提升" in txt:
            edits_list.append({
                "sent_id": sid,
                "polished_text": "本研究不仅显著提高了准确率，而且维持了较低方差（图 1）。",
                "edit_type": "style:academic_zh",
                "rationale": "Use formal Chinese academic phrasing while keeping Figure 1 reference and negation-free structure.",
            })
        elif "results shows" in txt:
            edits_list.append({
                "sent_id": sid,
                "polished_text": "The results indicate that higher temperature may increase yield.",
                "edit_type": "grammar:agreement",
                "rationale": "Fix plural verb agreement and refine 'shows' to 'indicate'.",
                "uncertain": True,
            })
    res = _run_case(
        base, "t2", {"draft.md": draft}, case,
        edits_obj={"sentences": edits_list, "uncertainties": [{"code": "author_review", "message": "Confirm temperature range."}]},
    )
    assert res["rc"] == 0, res["validation"]
    assert res["validation"]["must_fix"] == [], res["validation"]["must_fix"]
    assert res["result"]["status"] in ("completed", "success"), res["result"]["status"]
    gls = _read_json(res["work"] / "glossary.json")
    assert not any(c.get("code") == "acronym_expansion_conflict" for c in gls.get("conflicts", [])), gls["conflicts"]
    return {"passed": True, "must_fix": 0, "warnings": res["validation"]["warnings_count"]}


def test_3_adversarial_fault_injections(base: Path):
    draft = (
        "Group A and Group B achieved 82.1% and 91.4% accuracy, respectively.\n"
        "Sleep deprivation was associated with higher cortisol in 40 patients [1].\n"
        "The catalyst may improve selectivity.\n"
        "The baseline did not converge under 10 mM NaCl.\n"
        "Use hyper-parameter tuning with random forest.\n"
    )
    case = {"case_id": "t3_adv", "custom_glossary": {"random forest": "Random Forest"}}
    prep = _run_case(base, "t3_prep", {"draft.md": draft}, case, edits_obj={"sentences": []})
    guarded = _read_json(prep["work"] / "guarded_sentences.json")
    prose = [s for s in guarded["sentences"] if s["role"] == "prose"]

    cases = [
        ("mutated_number", prose[0]["sent_id"], "Group A and Group B achieved 82.5% and 91.4% accuracy, respectively.", "clarity", "Refine wording.", "protected_items_changed"),
        ("dropped_citation", prose[1]["sent_id"], "Sleep deprivation was associated with higher cortisol in 40 patients.", "concision", "Tighten sentence.", "protected_items_changed"),
        ("swapped_respectively", prose[0]["sent_id"], "Group B and Group A achieved 82.1% and 91.4% accuracy, respectively.", "clarity", "Reorder group names.", "paired_entities_swapped_at_unchanged_values"),
        ("corr_to_causal", prose[1]["sent_id"], "Sleep deprivation caused higher cortisol in 40 patients [1].", "clarity", "Simplify verb.", "claim_strength_or_relation_changed"),
        ("tentative_to_abs", prose[2]["sent_id"], "The catalyst proves higher selectivity.", "register", "Strengthen claim.", "claim_strength_or_relation_changed"),
        ("polarity_flip", prose[3]["sent_id"], "The baseline converged under 10 mM NaCl.", "clarity", "Remove negative.", "polarity_reversed_or_dropped"),
        ("locked_glossary", prose[4]["sent_id"], "Use hyperparameter tuning with random forest.", "terminology", "Fix hyphen.", "noncanonical_variant"),
        ("generic_reason", prose[4]["sent_id"], "Use hyperparameter tuning with Random Forest.", "polish", "polish", "changed_sentence_needs_specific_type_and_rationale"),
    ]
    caught = {}
    for tag, sid, pol, etype, rat, expected_reason in cases:
        r = _run_case(base, f"t3_{tag}", {"draft.md": draft}, case, edits_obj={
            "sentences": [{"sent_id": sid, "polished_text": pol, "edit_type": etype, "rationale": rat}]
        })
        reasons = {m.get("reason") for m in r["validation"]["must_fix"]}
        assert r["rc"] == 1 and expected_reason in reasons, f"{tag}: expected {expected_reason}, got {reasons}"
        caught[tag] = expected_reason
    return {"passed": True, "caught_count": len(caught)}


def test_4_direct_polished_draft_mode(base: Path):
    draft = "# Intro\n\nThe experiments shows clear improvements.\n\nWe used 100 epochs.\n"
    polished = "# Intro\n\nThe experiments show clear improvements.\n\nWe used 100 epochs.\n"
    res = _run_case(base, "t4_draft", {"draft.md": draft}, {"case_id": "t4"}, draft_txt=polished)
    assert res["rc"] == 0, res["validation"]
    assert "The experiments show clear improvements." in res["result"]["polished_text"]
    assert res["validation"]["edited_count"] == 1
    return {"passed": True}


def test_5_bilingual_and_translation_fact_check(base: Path):
    draft = "The reaction reached 95.2% yield at 350 K [1].\n"
    case = {"case_id": "t5_bi", "bilingual_required": True}
    prep = _run_case(base, "t5_prep", {"draft.md": draft}, case, edits_obj={"sentences": []})
    sid = _read_json(prep["work"] / "guarded_sentences.json")["sentences"][0]["sent_id"]

    ok = _run_case(base, "t5_ok", {"draft.md": draft}, case, edits_obj={
        "sentences": [{
            "sent_id": sid,
            "polished_text": "The reaction achieved a 95.2% yield at 350 K [1].",
            "edit_type": "register:verb",
            "rationale": "Prefer 'achieved' for yield reporting.",
            "translation": "该反应在 350 K 下获得了 95.2% 的产率 [1]。",
        }]
    })
    assert ok["rc"] == 0, ok["validation"]

    bad = _run_case(base, "t5_bad", {"draft.md": draft}, case, edits_obj={
        "sentences": [{
            "sent_id": sid,
            "polished_text": "The reaction achieved a 95.2% yield at 350 K [1].",
            "edit_type": "register:verb",
            "rationale": "Prefer 'achieved' for yield reporting.",
            "translation": "该反应在 450 K 下获得了 95.2% 的产率 [1]。",
        }]
    })
    assert bad["rc"] == 1 and any(m.get("code") == "translation_numeric_values" for m in bad["validation"]["must_fix"])
    return {"passed": True}


def test_6_closed_contract_and_artifact_names(base: Path):
    draft = "The model achieved 90% accuracy.\n"
    case = {
        "case_id": "t6_closed",
        "output_contract": {
            "type": "object",
            "additionalProperties": False,
            "required": ["case_id", "status", "revised_manuscript", "revision_log"],
            "properties": {
                "case_id": {"type": "string"},
                "status": {"type": "string", "enum": ["success", "partial", "unable"]},
                "revised_manuscript": {"type": "string"},
                "revision_log": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["sent_id", "before", "after", "reason"],
                        "properties": {
                            "sent_id": {"type": "string"},
                            "before": {"type": "string"},
                            "after": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                    },
                },
            },
        },
    }
    prep = _run_case(base, "t6_prep", {"draft.md": draft}, case, edits_obj={"sentences": []})
    sid = _read_json(prep["work"] / "guarded_sentences.json")["sentences"][0]["sent_id"]
    res = _run_case(base, "t6", {"draft.md": draft}, case, edits_obj={
        "sentences": [{
            "sent_id": sid,
            "polished_text": "The model achieved an accuracy of 90%.",
            "edit_type": "style:clarity",
            "rationale": "Clarify metric phrasing while keeping 90% intact.",
        }],
        "artifact_names": {"polished_manuscript": "custom_revised.md"},
    })
    assert res["rc"] == 0, res["validation"]
    assert set(res["result"].keys()) == {"case_id", "status", "revised_manuscript", "revision_log"}
    assert len(res["result"]["revision_log"]) == 1
    assert set(res["result"]["revision_log"][0].keys()) == {"sent_id", "before", "after", "reason"}
    assert res["result"]["status"] == "success"
    assert (res["out"] / "custom_revised.md").is_file()
    assert (res["out"] / "polish_audit.json").is_file()
    return {"passed": True}


def test_7_docx_patching_and_pdf_fallback(base: Path):
    try:
        from docx import Document
    except ImportError:
        return {"passed": True, "skipped": "python-docx not installed"}
    doc_path = base / "t7_src.docx"
    d = Document()
    d.add_heading("Methods", level=1)
    d.add_paragraph("The samples was dried at 60 °C for 2 h.")
    d.save(doc_path)
    docx_bytes = doc_path.read_bytes()

    case = {"case_id": "t7_docx"}
    prep = _run_case(base, "t7_prep", {"manuscript.docx": docx_bytes}, case, edits_obj={"sentences": []})
    guarded = _read_json(prep["work"] / "guarded_sentences.json")
    sid = next(s["sent_id"] for s in guarded["sentences"] if "was dried" in s["source_text"])
    res = _run_case(base, "t7", {"manuscript.docx": docx_bytes}, case, edits_obj={
        "sentences": [{
            "sent_id": sid,
            "polished_text": "The samples were dried at 60 °C for 2 h.",
            "edit_type": "grammar:agreement",
            "rationale": "Plural subject 'samples' requires 'were'.",
        }]
    })
    assert res["rc"] == 0, res["validation"]
    assert (res["out"] / "polished_manuscript.docx").is_file()
    return {"passed": True, "docx_size": (res["out"] / "polished_manuscript.docx").stat().st_size}


def test_8_two_column_pdf_and_empty_input(base: Path):
    empty = _run_case(base, "t8_empty", {}, {"case_id": "t8_empty"}, edits_obj={"sentences": []})
    assert empty["rc"] == 1 and empty["result"]["status"] == "unable"

    try:
        import fitz  # type: ignore
    except ImportError:
        return {"passed": True, "skipped_pdf": True}

    pdf_path = base / "t8_twocol.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 70), "1 Introduction", fontsize=14)
    page.insert_text((50, 100), "Left column first paragraph with 12.5% gain.", fontsize=10)
    page.insert_text((50, 120), "Left column continues here cleanly.", fontsize=10)
    page.insert_text((320, 100), "Right column second paragraph with 95% confidence.", fontsize=10)
    page.insert_text((320, 120), "Right column concludes the section.", fontsize=10)
    doc.save(pdf_path)
    doc.close()

    res = _run_case(base, "t8_pdf", {"paper.pdf": pdf_path.read_bytes()}, {"case_id": "t8_pdf"}, edits_obj={"sentences": []})
    txt = (res["work"] / "manuscript.txt").read_text(encoding="utf-8")
    assert txt.index("Left column") < txt.index("Right column"), f"Column order scrambled:\n{txt}"
    assert res["rc"] == 0
    return {"passed": True}


def test_9_bidirectional_claim_ladder_and_modal_drop(base: Path):
    draft = (
        "Baseline score predicts retention across cohorts.\n"
        "Vitamin D supplementation may support bone density.\n"
        "Exercise affects metabolic rate.\n"
    )
    prep = _run_case(base, "t9_prep", {"draft.md": draft}, {"case_id": "t9_ladder"}, edits_obj={"sentences": []})
    prose = [s for s in _read_json(prep["work"] / "guarded_sentences.json")["sentences"] if s["role"] == "prose"]

    # Weakening: predicts -> is associated with (must block)
    r_down = _run_case(base, "t9_down", {"draft.md": draft}, {"case_id": "t9_ladder"}, edits_obj={
        "sentences": [{
            "sent_id": prose[0]["sent_id"],
            "polished_text": "Baseline score is associated with retention across cohorts.",
            "edit_type": "style:wording",
            "rationale": "Rephrase prediction verb.",
        }]
    })
    assert r_down["rc"] == 1 and any(m.get("reason") == "claim_strength_or_relation_changed" and m.get("ladder_direction") == "downgraded" for m in r_down["validation"]["must_fix"])

    # Dropping modal hedge: may support -> supports (must block)
    r_mod = _run_case(base, "t9_mod", {"draft.md": draft}, {"case_id": "t9_ladder"}, edits_obj={
        "sentences": [{
            "sent_id": prose[1]["sent_id"],
            "polished_text": "Vitamin D supplementation supports bone density.",
            "edit_type": "style:concision",
            "rationale": "Trim modal verb.",
        }]
    })
    assert r_mod["rc"] == 1 and any(m.get("ladder_direction") == "modal_hedge_dropped" for m in r_mod["validation"]["must_fix"])

    # Same-rung benign swap: affects -> influences (must pass cleanly)
    r_same = _run_case(base, "t9_same", {"draft.md": draft}, {"case_id": "t9_ladder"}, edits_obj={
        "sentences": [{
            "sent_id": prose[2]["sent_id"],
            "polished_text": "Regular exercise influences metabolic rate.",
            "edit_type": "style:precision",
            "rationale": "Keep identical rung-5 verb while tightening subject.",
        }]
    })
    assert r_same["rc"] == 0, r_same["validation"]
    return {"passed": True}


def test_10_protected_hedges_and_quality_exemptions(base: Path):
    draft = (
        "It is important to note that our preliminary analysis in this sample reflects work conducted between 2020 and 2024.\n"
        "From a former evaluator perspective, the committee reviewed 12 sites.\n"
        "We applied a robust estimator to study the ecological landscape via a paradigm shift in students learning.\n"
        "The students practiced daily, and students retained high recall.\n"
    )
    prep = _run_case(base, "t10_prep", {"draft.md": draft}, {"case_id": "t10_hedges"}, edits_obj={"sentences": []})
    prose = [s for s in _read_json(prep["work"] / "guarded_sentences.json")["sentences"] if s["role"] == "prose"]

    # Compressing throat-clearer while preserving epistemic + temporal hedges MUST pass
    r_good = _run_case(base, "t10_good", {"draft.md": draft}, {"case_id": "t10_hedges"}, edits_obj={
        "sentences": [{
            "sent_id": prose[0]["sent_id"],
            "polished_text": "Our preliminary analysis in this sample reflects work conducted between 2020 and 2024.",
            "edit_type": "register:concision",
            "rationale": "Remove throat-clearing opener while keeping preliminary, scope, and 2020-2024 hedges verbatim.",
        }]
    })
    assert r_good["rc"] == 0, r_good["validation"]

    # Dropping epistemic/temporal/reflexivity hedges MUST block
    r_bad_ep = _run_case(base, "t10_bad_ep", {"draft.md": draft}, {"case_id": "t10_hedges"}, edits_obj={
        "sentences": [{
            "sent_id": prose[0]["sent_id"],
            "polished_text": "Our analysis reflects work conducted recently.",
            "edit_type": "register:concision",
            "rationale": "Shorten sentence for word cap.",
        }]
    })
    assert r_bad_ep["rc"] == 1 and any(m.get("reason") == "protected_hedge_dropped" for m in r_bad_ep["validation"]["must_fix"])

    r_bad_ref = _run_case(base, "t10_bad_ref", {"draft.md": draft}, {"case_id": "t10_hedges"}, edits_obj={
        "sentences": [{
            "sent_id": prose[1]["sent_id"],
            "polished_text": "The committee reviewed 12 sites.",
            "edit_type": "register:concision",
            "rationale": "Omit author positionality clause.",
        }]
    })
    assert r_bad_ref["rc"] == 1 and any(m.get("reason") == "protected_hedge_dropped" and m.get("category") == "reflexivity" for m in r_bad_ref["validation"]["must_fix"])

    # Discipline exemptions: 'robust estimator', 'ecological landscape', 'paradigm shift' must NOT warn as vague
    diags = language_diagnostics("A robust estimator captures the ecological landscape through a paradigm shift.")
    assert not any(d["code"] == "vague_or_inflated_term" for d in diags), diags

    # Synonym cycling check: rotating 'students' -> 'learners' + 'participants' + 'subjects' warns advisorial
    r_cyc = _run_case(base, "t10_cyc", {"draft.md": draft}, {"case_id": "t10_hedges"}, edits_obj={
        "sentences": [
            {
                "sent_id": prose[2]["sent_id"],
                "polished_text": "We applied a robust estimator to study the ecological landscape via a paradigm shift in participants and learners.",
                "edit_type": "style:variation",
                "rationale": "Vary subject terminology.",
            },
            {
                "sent_id": prose[3]["sent_id"],
                "polished_text": "The subjects practiced daily, and learners retained high recall.",
                "edit_type": "style:variation",
                "rationale": "Vary repeated term.",
            },
        ]
    })
    assert r_cyc["rc"] == 0  # strictly advisory
    return {"passed": True}


def test_11_fold_before_split_and_redos_guard(base: Path):
    src = "Range ０.58–０.92, slope β = −0.45, Avogadro 6.02e23, 共612名样本, Model-A7, v2.7.10a, Smith (2020)."
    same = "Range 0.58-0.92, slope β = -0.45, Avogadro 6.02e23, 共612名样本, Model-A7, v2.7.10a, Smith (2020)."
    assert extract_numeric_tokens(src) == extract_numeric_tokens(same), (extract_numeric_tokens(src), extract_numeric_tokens(same))
    assert "-0.45" in extract_numeric_tokens(same)
    assert "0.58" in extract_numeric_tokens(same) and "0.92" in extract_numeric_tokens(same)
    assert "6.02e23" in extract_numeric_tokens(same)
    assert "612" in extract_numeric_tokens(same)
    assert "7" not in extract_numeric_tokens(same)  # Model-A7 excluded
    assert extract_citation_tokens(same)["Smith (2020)"] == 1

    # ReDoS timing test
    t0 = time.perf_counter()
    _ = extract_citation_tokens(" ".join(["Alpha"] * 600) + " without a year.")
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.1, f"Citation extraction too slow: {elapsed:.3f}s"

    # Narrative author change Smith -> Jones MUST block in verify_polish
    draft = "Smith (2020) reported 0.58-0.92 recovery at β = -0.45.\n"
    prep = _run_case(base, "t11_prep", {"draft.md": draft}, {"case_id": "t11"}, edits_obj={"sentences": []})
    sid = _read_json(prep["work"] / "guarded_sentences.json")["sentences"][0]["sent_id"]
    bad = _run_case(base, "t11_bad", {"draft.md": draft}, {"case_id": "t11"}, edits_obj={
        "sentences": [{
            "sent_id": sid,
            "polished_text": "Jones (2020) reported 0.58-0.92 recovery at β = -0.45.",
            "edit_type": "style:clarity",
            "rationale": "Change author name mistakenly.",
        }]
    })
    assert bad["rc"] == 1 and any(m.get("reason") == "protected_items_changed" for m in bad["validation"]["must_fix"])
    return {"passed": True, "redos_s": round(elapsed, 5)}


def test_12_scoped_acronyms_and_exemptions(base: Path):
    ms = (
        "# Abstract\n"
        "Random forest (RF) was tested with H2O and CO2 controls (SD = 1.2, CI = 95%). Table IV summarizes stage IIIB.\n\n"
        "# 中文摘要\n"
        "本研究采用支持向量机（Support Vector Machine, SVM）分析结果。\n\n"
        "# Introduction\n"
        "However RF failed here before definition.\n"
        "Later we define Random Forest (RF) cleanly.\n"
        "An undefined XYZ metric appeared here too.\n"
    )
    gls = extract_manuscript_glossary(ms)
    findings = gls.get("acronym_findings", [])
    acrs_flagged = {f["acronym"] for f in findings}
    assert "RF" in acrs_flagged  # used before body definition despite abstract definition
    assert "XYZ" in acrs_flagged
    assert "SVM" not in acrs_flagged  # bilingual Chinese+English def recognized
    for ex in ("H2O", "CO2", "SD", "CI", "IV", "IIIB"):
        assert ex not in acrs_flagged, f"{ex} should be exempt, got {findings}"
    return {"passed": True, "findings": len(findings)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args()

    tmp_ctx = None
    if args.out_dir:
        base = Path(args.out_dir)
        base.mkdir(parents=True, exist_ok=True)
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="w02_self_test_")
        base = Path(tmp_ctx.name)

    tests = [
        ("test_1_sparse_edits_and_early_skeleton", test_1_sparse_edits_and_early_skeleton),
        ("test_2_zero_false_positive_benign_polishing", test_2_zero_false_positive_benign_polishing),
        ("test_3_adversarial_fault_injections", test_3_adversarial_fault_injections),
        ("test_4_direct_polished_draft_mode", test_4_direct_polished_draft_mode),
        ("test_5_bilingual_and_translation_fact_check", test_5_bilingual_and_translation_fact_check),
        ("test_6_closed_contract_and_artifact_names", test_6_closed_contract_and_artifact_names),
        ("test_7_docx_patching_and_pdf_fallback", test_7_docx_patching_and_pdf_fallback),
        ("test_8_two_column_pdf_and_empty_input", test_8_two_column_pdf_and_empty_input),
        ("test_9_bidirectional_claim_ladder_and_modal_drop", test_9_bidirectional_claim_ladder_and_modal_drop),
        ("test_10_protected_hedges_and_quality_exemptions", test_10_protected_hedges_and_quality_exemptions),
        ("test_11_fold_before_split_and_redos_guard", test_11_fold_before_split_and_redos_guard),
        ("test_12_scoped_acronyms_and_exemptions", test_12_scoped_acronyms_and_exemptions),
    ]
    report = {"all_passed": True, "tests": {}}
    for name, fn in tests:
        try:
            report["tests"][name] = fn(base)
        except Exception as exc:
            report["all_passed"] = False
            report["tests"][name] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

    write_json_atomic(base / "self_test_report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if tmp_ctx is not None:
        tmp_ctx.cleanup()
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
