"""Replay the normal prepare/finalize commands on matched source-backed scientific translations."""
import argparse
import json
import subprocess
import sys
from pathlib import Path


# Each faulty translation changes one fact, requirement, or delivery property.
SAMPLES = {
    "power": ("The threshold was 10^-3 mm.", "阈值为 0.001 mm。", "阈值为 0.01 mm。"),
    "reference_term": ("The model used an attention mechanism and ground truth for scoring.",
                       "模型使用注意机制并依据标准答案评分。", ""),
    "additive": ("The system not only detected light but also recorded heat.", "系统既能检测光，也能记录热。", ""),
    "merged": ("The instrument measured pressure. It also recorded temperature.",
               "该仪器同时测量了压力并记录了温度。", ""),
    "subject": ("Sensor A did not detect light, whereas sensor B detected it.",
                "传感器 B 检测到了光，而传感器 A 未检出。", "传感器 A 检测到了光，而传感器 B 未检出。"),
    "required_term": ("The optical sensor remained at 573 K.", "光学传感器始终处于 573 K。", "光探头始终处于 573 K。"),
    "temperature": ("The vessel remained at 573 K.", "容器保持在 573 K。", "容器保持在 373 K。"),
    "written_numbers": ("The first run used two samples.", "第1轮使用了2个样本。", "第1轮使用了3个样本。"),
    "unit_binding": ("The aperture was 12 mm at 24 K.", "在 24 K 下，孔径为 12 mm。", "在 12 K 下，孔径为 24 mm。"),
    "decimal": ("The width stayed at 1.50 mm.", "宽度保持在 1.5 mm。", "宽度保持在 1.5 cm。"),
    "negation": ("No drift was observed.", "未观察到漂移。", "观察到了漂移。"),
    "copied": ("Dark sand remained visible.", "深色沙仍然可见。", "Dark sand remained visible."),
    "gap": ("Edge reflections persisted.", "边缘反射持续存在。", None),
    "placeholder": ("Peak reflectance was 35%.", "反射率峰值为35%。", "反射率峰值为__NUM_999__。"),
    "citation_author": ("A related analysis was reported (Taylor, 1953).",
                        "已有相关分析（Taylor，1953）。", "已有相关分析（Miller，1953）。"),
    "citation_order": ("Two prior studies are cited (Taylor, 1953; Smith, 1957).",
                       "文中引用了两项既往研究（Taylor，1953；Smith，1957）。", "文中引用了两项既往研究（Smith，1957；Taylor，1953）。"),
    "citation_year": ("A review provides further details (Wong, 2011).",
                      "更多细节见综述（Wong，2011）。", "更多细节见综述（Wong，2012）。"),
    "bound": ("The error was no more than 2 mm.", "误差至多为 2 mm。", "误差超过 2 mm。"),
    "absolute_points": ("Accuracy reached 80% (4.6% absolute improvement).",
                        "准确率达到 80%（绝对提高 4.6 个百分点）。", "准确率达到 80%（相对提高 4.6%）。"),
    "relative_percent": ("The score rose by 4.6% relative to baseline.",
                         "得分相对于基线提升了 4.6%。", "得分相对于基线提升了 4.6 个百分点。"),
    "articles": ("A new model uses one output layer for eleven tasks.",
                 "一种新模型用一个输出层处理十一项任务。", "一种新模型用2个输出层处理十一项任务。"),
}


def replay(skill, root):
    inputs, work = root / "input", root / "work"
    inputs.mkdir(parents=True, exist_ok=True)
    case = {"case_id": "synthetic-semantic-contrasts", "custom_glossary": {"optical sensor": "光学传感器"},
            "paragraphs": [{"paragraph_id": key, "text": texts[0]} for key, texts in SAMPLES.items()]}
    (inputs / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")

    def call(command, out, *args):
        command_line = [sys.executable, "-X", "utf8", "-B", str(skill / "scripts" / command),
                        "--input", str(inputs), "--case", str(inputs / "case.json"), "--work", str(work), "--out", str(out), *args]
        proc = subprocess.run(command_line, encoding="utf-8", capture_output=True)
        if proc.returncode not in (0, 1) or not (out / "result.json").is_file():
            raise RuntimeError(proc.stdout[-900:] + proc.stderr[-1800:])
        return proc

    call("prepare.py", root / "checkpoint")
    rows = json.loads((work / "translation" / "segments.json").read_text(encoding="utf-8"))["segments"]
    ids = {s["source_locator"]["paragraph_id"]: s["segment_id"] for s in rows}
    if set(ids) != set(SAMPLES):
        raise ValueError("Source paragraph selection changed: " + str(list(ids)))
    results = {}
    for mode in ("reviewed", "faulty"):
        out = root / mode
        draft = []
        for key, (source, good, bad) in SAMPLES.items():
            target = good if mode == "reviewed" or bad == "" else bad
            if target is not None:
                draft.append({"segment_id": ids[key], "target_text": target})
        if mode == "faulty":
            draft.append({"segment_id": "unknown-source-999", "target_text": "此编号没有来源。"})
        draft_path = root / (mode + ".json")
        draft_path.write_text(json.dumps({"segments": draft}, ensure_ascii=False), encoding="utf-8")
        proc = call("finalize.py", out, "--translations-json", str(draft_path))
        report = json.loads((out / "translation" / "qa_report.json").read_text(encoding="utf-8"))
        if not isinstance(report.get("must_fix", report.get("violations")), list):
            report = json.loads((work / "translation" / "qa_report.json").read_text(encoding="utf-8"))
        blocking = report.get("must_fix", report.get("violations", []))
        flagged = {label: sorted({v["check"] for v in blocking if
                   v.get("segment_id") == sid or sid in (v.get("ids") or []) or sid in (v.get("empty_targets") or [])}) for label, sid in ids.items()}
        unknown = any(v.get("code") == "unknown_translation_id" or v.get("segment_id") == "unknown-source-999" or
                      "unknown-source-999" in (v.get("ids") or []) for v in blocking)
        results[mode] = {"passed": report["passed"], "return_code": proc.returncode, "flagged": flagged, "unknown_caught": unknown}
    good_false = [k for k,v in results["reviewed"]["flagged"].items() if v]
    bad_missed = [k for k,s in SAMPLES.items() if s[2] != "" and not results["faulty"]["flagged"][k]]
    summary = {"input_paragraphs": len(SAMPLES), "valid_false_blockers": good_false, "unflagged_faults": bad_missed,
               "faults_injected": sum(s[2] != "" for s in SAMPLES.values())+1,
               "all_passed": results["reviewed"]["passed"] and not good_false and not bad_missed and results["faulty"]["unknown_caught"],
               "runs": results}
    (root / "semantic_regression.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--skill", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--out-dir", required=True, type=Path)
    args = p.parse_args()
    summary = replay(args.skill.resolve(), args.out_dir.resolve())
    print(json.dumps({k: v for k,v in summary.items() if k != "runs"}))
    raise SystemExit(0 if summary["all_passed"] else 1)
