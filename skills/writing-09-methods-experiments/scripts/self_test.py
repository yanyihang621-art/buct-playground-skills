#!/usr/bin/env python3
"""Self-test suite for writing-09-methods-experiments v7."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from doc_io import write_json_atomic, write_text_lf
from finalize import run_finalize
from prepare import run_prepare


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _run_case(base: Path, name: str, files: dict, case_obj: dict, draft_txt: str = "", ledger_obj=None,
              answer_obj=None, original_file=None, formats=None):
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

    draft_p = wk_d / "draft.md"
    if draft_txt:
        write_text_lf(draft_p, draft_txt)
    ledger_p = None
    if ledger_obj is not None:
        ledger_p = wk_d / "ledger.json"
        write_json_atomic(ledger_p, ledger_obj)
    ans_p = None
    if answer_obj is not None:
        ans_p = wk_d / "answer.json"
        write_json_atomic(ans_p, answer_obj)

    rc = run_finalize(
        in_d / "case.json", wk_d, out_d,
        draft_path=draft_p if draft_txt else None,
        ledger_path=ledger_p,
        answer_path=ans_p,
        original_file=Path(original_file) if original_file else None,
        formats=formats,
    )
    return {
        "rc": rc,
        "meta": meta,
        "skeleton": skel,
        "result": _read_json(out_d / "result.json"),
        "validation": _read_json(wk_d / "validation_report.json"),
        "qa": _read_json(out_d / "qa_report.json") if (out_d / "qa_report.json").is_file() else {},
        "matrix": _read_json(wk_d / "parameter_matrix.json"),
        "out": out_d,
        "work": wk_d,
        "in": in_d,
    }


def test_1_ml_repo_4tier_precedence(base: Path):
    files = {
        "src/train.py": (
            "import argparse\nimport torch\n"
            "p = argparse.ArgumentParser()\n"
            "p.add_argument('--learning-rate', type=float, default=1e-3)\n"
            "p.add_argument('--batch-size', type=int, default=16)\n"
        ),
        "configs/base.yaml": "learning_rate: 1e-4\nbatch_size: 32\nepochs: 30\n",
        "scripts/run.sh": "#!/bin/bash\npython3 src/train.py --learning-rate 5e-5 --seed 42\n",
        "logs/train.log": "effective learning_rate=5e-5, batch_size=32, epochs=30, seed=42\n",
        "results/metrics.csv": "group,split,budget,f1\nbaseline,test,30ep,0.812\nproposed,test,30ep,0.865\n",
    }
    draft = (
        "# Methods & Experiments\n\n"
        "## Method Steps\nData is normalized and passed into the transformer.\n\n"
        "## Experimental Setup\nWe trained in PyTorch with seed=42; the validation set was used for tuning while the test set was never used for tuning.\n\n"
        "## Parameters & Provenance\nWhile the code default is 1e-3 and config sets 1e-4, the CLI run uses effective learning_rate = 5e-5, batch_size = 32, and epochs = 30.\n\n"
        "## Datasets & Splits\nBenchmark splits: 80/10/10.\n\n"
        "## Baselines & Controls\nUnder 30 epochs, proposed reached f1 0.865 versus 0.812 for baseline (+0.053).\n\n"
        "## Reproducibility & Limitations\nCommand: `python3 src/train.py --learning-rate 5e-5 --seed 42`. Single seed (42) limits variance estimation.\n"
    )
    ledger = {
        "datasets": [{"name": "Benchmark", "version": "v2.0", "splits": "80/10/10"}],
        "derivations": [{"field": "f1_gain", "value": "0.053", "formula": "0.865 - 0.812"}],
        "author_questions": [{"field": "repeats", "question": "Confirm whether additional seeds were evaluated."}],
    }
    res = _run_case(base, "t1_ml", files, {"case_id": "t1_ml"}, draft_txt=draft, ledger_obj=ledger)
    assert res["skeleton"]["status"] == "partial"
    assert res["rc"] == 0, res["validation"]
    assert res["result"]["status"] in ("completed", "success"), res["result"]["status"]
    lr = next(p for p in res["matrix"]["parameters"] if p["name"] == "learning_rate")
    assert str(lr["value"]) == "5e-5" and lr["status"] == "overridden_resolved", lr
    return {"passed": True, "effective_lr": lr["value"]}


def test_2_same_tier_conflict_detection(base: Path):
    files = {
        "configs/main.yaml": "learning_rate: 1e-4\n",
        "configs/alt.yaml": "learning_rate: 3e-4\n",
        "logs/run_a.log": "batch_size=32\n",
        "logs/run_b.log": "batch_size=64\n",
    }
    draft = (
        "# Methods\n\n## Parameters\nTwo configs report conflicting learning_rate values: 1e-4 in main.yaml and 3e-4 in alt.yaml. "
        "Runs used run_a batch_size = 32 and run_b batch_size = 64.\n"
    )
    res = _run_case(base, "t2_conf", files, {"case_id": "t2_conf"}, draft_txt=draft)
    assert any(c["parameter"] == "learning_rate" for c in res["matrix"]["conflicts"])
    assert not any("batch_size" in c["parameter"] for c in res["matrix"]["conflicts"])
    assert res["rc"] == 0, res["validation"]
    return {"passed": True, "conflicts": len(res["matrix"]["conflicts"])}


def test_3_wetlab_protocol_no_ml_seeds(base: Path):
    files = {
        "protocol.md": (
            "# Wet-Lab Synthesis Protocol\n\n"
            "1. Mix 2.5 g CuO precursor in 50 mL ethanol at 353.15 K for 2 h.\n"
            "2. Calcinate in muffle furnace at 500 °C (3 independent batches).\n"
            "3. Control batch omitted annealing; yield was 78.4% vs 91.2% annealed.\n"
        )
    }
    draft = (
        "# Methods & Experiments\n\n"
        "## Method Steps\nPrecursor CuO (2.5 g) was dispersed in 50 mL ethanol and stirred at 80 °C (353.15 K) for 120 min, followed by calcination at 500 °C.\n\n"
        "## Experimental Setup\nThree independent synthesis batches were prepared and measured on the same diffractometer.\n\n"
        "## Parameters & Provenance\nMass = 2.5 g; solvent volume = 50 mL; reaction temperature = 80 °C; duration = 2 h.\n\n"
        "## Datasets & Splits\nNot applicable (wet-lab chemical synthesis batches rather than ML data splits).\n\n"
        "## Baselines & Controls\nUnannealed control yielded 78.4% compared with 91.2% for annealed samples.\n\n"
        "## Reproducibility & Limitations\nCalcination ramp rate is not reported in the batch sheet and requires author confirmation.\n"
    )
    res = _run_case(base, "t3_wetlab", files, {"case_id": "t3_wetlab"}, draft_txt=draft)
    assert res["rc"] == 0, res["validation"]
    assert res["result"]["status"] in ("completed", "success")
    return {"passed": True}


def test_4_revision_manuscript_diff(base: Path):
    orig = "# Methods\n\nWe used batch_size = 64.\n"
    files = {"draft_orig.md": orig, "config.yaml": "batch_size: 32\n"}
    revised = "# Methods\n\nWe used batch_size = 32.\n"
    res = _run_case(base, "t4_rev", files, {"case_id": "t4_rev", "instructions": "Revise draft_orig.md"},
                    draft_txt=revised, original_file=base / "t4_rev" / "in" / "draft_orig.md")
    assert res["rc"] == 0, res["validation"]
    assert (res["out"] / "manuscript.diff").is_file()
    diff_txt = (res["out"] / "manuscript.diff").read_text(encoding="utf-8")
    assert "-We used batch_size = 64." in diff_txt and "+We used batch_size = 32." in diff_txt
    return {"passed": True}


def test_5_twocol_pdf_and_quote_relocation(base: Path):
    try:
        import fitz  # type: ignore
    except ImportError:
        return {"passed": True, "skipped": True}
    pdf_path = base / "t5_twocol.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 70), "3 Experiments", fontsize=13)
    page.insert_text((50, 100), "Left column reports 1M iterations MSE = 0.277.", fontsize=10)
    page.insert_text((320, 100), "Right column reports baseline MSE = 0.298.", fontsize=10)
    doc.save(pdf_path)
    doc.close()

    draft = "# Experiments\n\nAt 1M iterations our model achieves MSE 0.277 versus 0.298 baseline.\n"
    ledger = {
        "claim_evidence": [{
            "claim": "1M iterations MSE = 0.277",
            "doc_id": "doc_01",
            "anchor": "wrong_anc",
            "quote": "Left column reports 1M iterations MSE = 0.277.",
        }]
    }
    res = _run_case(base, "t5_pdf", {"paper.pdf": pdf_path.read_bytes()}, {"case_id": "t5_pdf"},
                    draft_txt=draft, ledger_obj=ledger)
    assert res["rc"] == 0, res["validation"]
    return {"passed": True}


def test_6_adversarial_fault_injections(base: Path):
    files = {
        "config.yaml": "learning_rate: 1e-4\n",
        "protocol.md": (
            "Dataset MySet version v2.1 splits: 80/10/10.\n"
            "The test set was never used for hyperparameter tuning.\n"
            "Limitation: the model does not handle occluded targets.\n"
        ),
        "metrics.csv": "group,split,acc\nbaseline,test,75.0\nproposed,test,88.0\n",
    }
    good_draft = (
        "# Methods\n\nWe used learning_rate = 1e-4 on MySet (version v2.1, splits: 80/10/10). "
        "The test set was never used for tuning. "
        "Baseline achieved acc 75.0 while proposed achieved acc 88.0. "
        "The model does not handle occluded targets.\n"
    )
    good_ledger = {
        "datasets": [{"name": "MySet", "version": "v2.1", "splits": "80/10/10"}],
        "derivations": [{"field": "gain", "value": "13.0", "formula": "88.0 - 75.0"}],
        "claim_evidence": [{"claim": "v2.1", "doc_id": "doc_03", "anchor": "L1", "quote": "Dataset MySet version v2.1 splits: 80/10/10."}],
    }
    ok = _run_case(base, "t6_ok", files, {"case_id": "t6_ok"}, draft_txt=good_draft, ledger_obj=good_ledger)
    assert ok["rc"] == 0, ok["validation"]

    faults = [
        ("param_contradict", good_draft.replace("1e-4", "5e-2"), good_ledger, "parameter_prose_contradiction"),
        ("deriv_mismatch", good_draft, {**good_ledger, "derivations": [{"field": "gain", "value": "20.0", "formula": "88.0 - 75.0"}]}, "derivation_arithmetic_mismatch"),
        ("bad_quote", good_draft, {**good_ledger, "claim_evidence": [{"claim": "x", "doc_id": "doc_03", "anchor": "L1", "quote": "Completely fabricated sentence absent from source."}]}, "unverified_quote"),
        ("wrong_ds_ver", good_draft.replace("v2.1", "v1.0"), good_ledger, "dataset_version_contradiction"),
        ("wrong_split", good_draft.replace("80/10/10", "70/20/10"), good_ledger, "dataset_split_contradiction"),
        ("leakage_flip", good_draft.replace("The test set was never used for tuning.", "The test set was used for hyperparameter tuning."), good_ledger, "test_set_tuning_polarity_disagrees"),
        ("swapped_arms", good_draft.replace("Baseline achieved acc 75.0 while proposed achieved acc 88.0.", "Baseline achieved acc 88.0. Proposed achieved acc 75.0."), good_ledger, "swapped_arm_metric"),
        ("neg_reversed", good_draft.replace("The model does not handle occluded targets.", "The model handles occluded targets."), good_ledger, "source_statement_negation_reversed"),
    ]
    for tag, d_txt, l_obj, expected_reason in faults:
        r = _run_case(base, f"t6_{tag}", files, {"case_id": f"t6_{tag}"}, draft_txt=d_txt, ledger_obj=l_obj)
        reasons = {m.get("reason") for m in r["validation"]["must_fix"]}
        assert r["rc"] == 1 and expected_reason in reasons, f"{tag}: expected {expected_reason}, got {reasons}"
    return {"passed": True, "faults_caught": len(faults)}


def test_7_closed_and_open_contracts(base: Path):
    files = {"config.yaml": "epochs: 10\n"}
    draft = "# Methods\n\nTrained for epochs = 10.\n"
    closed_case = {
        "case_id": "t7_closed",
        "output_contract": {
            "type": "object",
            "additionalProperties": False,
            "required": ["case_id", "status", "methods_and_experiments", "custom_summary", "parameters"],
            "properties": {
                "case_id": {"type": "string"},
                "status": {"type": "string", "enum": ["success", "partial", "unable"]},
                "methods_and_experiments": {"type": "string"},
                "custom_summary": {"type": "string"},
                "parameters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["param", "value", "file"],
                        "properties": {
                            "param": {"type": "string"},
                            "value": {},
                            "file": {"type": "string"},
                        },
                    },
                },
            },
        },
    }
    res = _run_case(
        base, "t7", files, closed_case, draft_txt=draft,
        answer_obj={"fields": {"custom_summary": "10 epochs verified."}, "status": "success"},
    )
    assert res["rc"] == 0, res["validation"]
    assert set(res["result"].keys()) == {"case_id", "status", "methods_and_experiments", "custom_summary", "parameters"}
    assert set(res["result"]["parameters"][0].keys()) == {"param", "value", "file"}
    assert res["result"]["status"] == "success"
    assert (res["out"] / "methods_report.json").is_file()
    return {"passed": True}


def test_8_docx_export(base: Path):
    try:
        import docx  # type: ignore
    except ImportError:
        return {"passed": True, "skipped": True}
    files = {"config.yaml": "epochs: 5\n"}
    draft = "# Methods\n\n| Param | Value |\n|---|---|\n| epochs | 5 |\n"
    res = _run_case(base, "t8_docx", files, {"case_id": "t8_docx"}, draft_txt=draft, formats=["docx"])
    assert (res["out"] / "methods_and_experiments.docx").is_file()
    return {"passed": True}


def test_9_empty_unable_graceful(base: Path):
    res = _run_case(base, "t9_empty", {}, {"case_id": "t9_empty"}, draft_txt="")
    assert res["rc"] == 1 and res["result"]["status"] == "unable"
    return {"passed": True}


def test_10_lu2026_mode1_and_mode3_seed_overclaim(base: Path):
    files = {
        "logs/run.log": "seed=42\nRuntimeError: CUDA out of memory in ablation_full.\nacc=90.0 ± 0.0\n",
    }
    # Bad: claims 5 random seeds when only seed=42 observed, and cites crashed ablation_full cleanly
    bad_draft = (
        "# Experiments\n\nWe trained across 5 random seeds and ablation_full achieved 90.0% accuracy cleanly.\n"
    )
    bad_ledger = {
        "planned_vs_executed": [{"experiment": "ablation_full", "executed": True, "exit_status": "crashed"}],
    }
    r_bad = _run_case(base, "t10_bad", files, {"case_id": "t10"}, draft_txt=bad_draft, ledger_obj=bad_ledger)
    reasons = {m.get("reason") for m in r_bad["validation"]["must_fix"]}
    assert "seed_count_overclaimed" in reasons, reasons
    assert "crashed_run_cited_as_clean" in reasons, reasons

    # Good: honest single seed disclosure + notes zero-variance / crash warnings without blocking
    good_draft = (
        "# Experiments\n\nOnly a single random seed (42) was run; ablation_full crashed due to CUDA out of memory. "
        "Reported accuracy was 90.0% ± 0.0, requiring author confirmation of variance.\n"
    )
    r_ok = _run_case(base, "t10_ok", files, {"case_id": "t10"}, draft_txt=good_draft, ledger_obj=bad_ledger)
    assert r_ok["rc"] == 0, r_ok["validation"]
    warn_reasons = {w.get("reason") for w in r_ok["qa"].get("warnings", [])}
    assert "mode1_suspicious_zero_variance" in warn_reasons
    assert "mode1_run_error_signal" in warn_reasons
    return {"passed": True}


def test_11_lu2026_mode6_unexecuted_and_antileakage(base: Path):
    files = {
        "protocol.md": "# Study Design\nexp_cross_site is planned for phase 2 (not yet executed).\n",
    }
    case = {
        "case_id": "t11",
        "planned_vs_executed": [{"experiment": "exp_cross_site", "executed": False, "skip_reason": "awaiting ethics approval"}],
    }
    # Bad: writes unexecuted exp_cross_site in past tense as executed
    r_bad = _run_case(
        base, "t11_bad", files, case,
        draft_txt="# Methods\n\nIn our experiments, exp_cross_site was executed and outperformed baseline by 4%.\n",
    )
    assert r_bad["rc"] == 1 and any(m.get("reason") == "unexecuted_experiment_claimed_as_run" for m in r_bad["validation"]["must_fix"])

    # Good: planned voice passes cleanly even when Mixup triggers advisory Anti-Leakage warning
    r_good = _run_case(
        base, "t11_good", files, case,
        draft_txt="# Methods\n\nThe exp_cross_site validation is planned pending ethics approval. Consider Mixup.\n",
    )
    assert r_good["rc"] == 0, r_good["validation"]
    assert any(w.get("reason") == "mode6_undocumented_procedure_hint" for w in r_good["qa"].get("warnings", []))
    return {"passed": True}


def test_12_negative_results_and_alignment_verdicts(base: Path):
    files = {"metrics.csv": "group,split,acc\nbaseline,test,0.80\naux_loss,test,0.79\n"}
    case = {
        "case_id": "t12",
        "negative_results": [{"arm": "aux_loss", "finding": "no significant improvement over baseline (p = 0.41)"}],
    }
    # Contradicting negative result must block
    r_neg_bad = _run_case(
        base, "t12_neg_bad", files, case,
        draft_txt="# Experiments\n\nAdding aux_loss significantly improved accuracy over baseline.\n",
    )
    assert r_neg_bad["rc"] == 1 and any(m.get("reason") == "negative_result_contradicted" for m in r_neg_bad["validation"]["must_fix"])

    # OVERSTATED verdict in experiment_alignment must block
    r_ov = _run_case(
        base, "t12_ov", files, case,
        draft_txt="# Experiments\n\nHowever, aux_loss showed no significant difference (p = 0.41).\n",
        ledger_obj={"experiment_alignment": [{"experiment_id": "exp_1", "claim_text": "beats all", "alignment_verdict": "OVERSTATED"}]},
    )
    assert r_ov["rc"] == 1 and any(m.get("reason") == "experiment_alignment_failed" for m in r_ov["validation"]["must_fix"])

    # Disclosing negative result + PROVENANCE_INSUFFICIENT verdict stays non-blocking success
    r_ok = _run_case(
        base, "t12_ok", files, case,
        draft_txt="# Experiments\n\nThe aux_loss arm yielded no significant improvement (p = 0.41) compared with baseline (0.80 vs 0.79).\n",
        ledger_obj={"experiment_alignment": [{"experiment_id": "exp_1", "claim_text": "aux_loss null", "alignment_verdict": "PROVENANCE_INSUFFICIENT"}]},
    )
    assert r_ok["rc"] == 0, r_ok["validation"]
    assert r_ok["result"]["status"] in ("completed", "success")
    return {"passed": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args()

    tmp_ctx = None
    if args.out_dir:
        base = Path(args.out_dir)
        base.mkdir(parents=True, exist_ok=True)
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="w09_self_test_")
        base = Path(tmp_ctx.name)

    tests = [
        ("test_1_ml_repo_4tier_precedence", test_1_ml_repo_4tier_precedence),
        ("test_2_same_tier_conflict_detection", test_2_same_tier_conflict_detection),
        ("test_3_wetlab_protocol_no_ml_seeds", test_3_wetlab_protocol_no_ml_seeds),
        ("test_4_revision_manuscript_diff", test_4_revision_manuscript_diff),
        ("test_5_twocol_pdf_and_quote_relocation", test_5_twocol_pdf_and_quote_relocation),
        ("test_6_adversarial_fault_injections", test_6_adversarial_fault_injections),
        ("test_7_closed_and_open_contracts", test_7_closed_and_open_contracts),
        ("test_8_docx_export", test_8_docx_export),
        ("test_9_empty_unable_graceful", test_9_empty_unable_graceful),
        ("test_10_lu2026_mode1_and_mode3_seed_overclaim", test_10_lu2026_mode1_and_mode3_seed_overclaim),
        ("test_11_lu2026_mode6_unexecuted_and_antileakage", test_11_lu2026_mode6_unexecuted_and_antileakage),
        ("test_12_negative_results_and_alignment_verdicts", test_12_negative_results_and_alignment_verdicts),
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
