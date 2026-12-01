"""Đối chiếu kết quả công cụ với ground truth Juice Shop và đo độ chính xác (giai đoạn 3).

Tách BẠCH hai thước đo, không trộn:
* **Property-level** (nguồn chính): nhãn tay mức thuộc tính trong ``ground_truth.json`` (status ∈ VULNERABLE /
  NOT_VULNERABLE / UNKNOWN), độc lập với verdict của công cụ. UNKNOWN và các challenge mà công cụ INCONCLUSIVE
  được báo RIÊNG, không âm thầm bỏ khỏi mẫu số. Confusion TP/TN/FP/FN chỉ trên tập VULNERABLE∪NOT_VULNERABLE mà công
  cụ kết luận được (FAIL/PASS).
* **Challenge completion**: cờ ``solved`` của ``GET /api/Challenges`` (đo việc hoàn tất chuỗi khai thác). Chỉ để tham
  chiếu, KHÔNG dùng làm oracle và KHÔNG suy luận solved=false ⇒ không có lỗ hổng.

Chỉ gọi mạng khi dùng ``--challenges-url`` (đọc, không khai thác)."""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

FAIL, PASS, INC = "FAIL", "PASS", "INCONCLUSIVE"


def _read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_bytes().decode("utf-8"))


def fetch_challenges(url: str, timeout: float = 10.0) -> list[dict[str, Any]]:
    with urllib.request.urlopen(url.rstrip("/") + "/api/Challenges", timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8")).get("data", [])


def detections(validation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """challenge -> gộp mọi test case gắn challenge đó (fault = có ≥1 FAIL; tool_verdict tổng hợp)."""
    out: dict[str, dict[str, Any]] = {}
    for r in validation.get("results", []):
        name = r.get("juice_shop_challenge")
        if not name:
            continue
        e = out.setdefault(name, {"fault_detected": False, "test_case_ids": [], "verdicts": []})
        e["fault_detected"] = e["fault_detected"] or bool(r.get("fault_detected"))
        e["test_case_ids"].append(r.get("test_case_id"))
        e["verdicts"].append(r.get("verdict"))
    for e in out.values():
        e["tool_verdict"] = FAIL if FAIL in e["verdicts"] else (
            INC if (INC in e["verdicts"] or not any(v == PASS for v in e["verdicts"])) else PASS)
    return out


def _gt_status(label: Any) -> str | None:
    if not isinstance(label, dict):
        return None
    if "status" in label:
        return label["status"]
    if "vulnerable" in label:  # tương thích schema cũ
        return "VULNERABLE" if label["vulnerable"] else "NOT_VULNERABLE"
    return None


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Confusion chỉ trên các challenge có nhãn VULNERABLE/NOT_VULNERABLE VÀ công cụ kết luận được (FAIL/PASS)."""
    tp = fp = fn = tn = 0
    scored, unknown, inconclusive = [], [], []
    for r in rows:
        gt, tv = r["ground_truth_status"], r["tool_verdict"]
        if gt == "UNKNOWN" or gt is None:
            unknown.append(r["challenge"])
            continue
        if tv == INC:
            inconclusive.append(r["challenge"])
            continue
        scored.append(r["challenge"])
        fault = tv == FAIL
        vuln = gt == "VULNERABLE"
        tp += fault and vuln
        fp += fault and not vuln
        fn += (not fault) and vuln
        tn += (not fault) and not vuln
    recall = tp / (tp + fn) if (tp + fn) else None
    precision = tp / (tp + fp) if (tp + fp) else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall else (0.0 if (tp + fp + fn) else None)
    return {"scored_denominator": len(scored), "scored_challenges": scored,
            "tp": tp, "tn": tn, "fp": fp, "fn": fn, "recall": recall, "precision": precision, "f1": f1,
            "excluded_unknown": unknown, "excluded_tool_inconclusive": inconclusive}


def build_report(validation: dict[str, Any], ground_truth: dict[str, Any] | None,
                 challenges: list[dict[str, Any]] | None) -> dict[str, Any]:
    det = detections(validation)
    gt_labels = (ground_truth or {}).get("labels", {})
    solved = {c.get("name"): bool(c.get("solved")) for c in (challenges or [])}
    rows = []
    for name in sorted(det):
        d = det[name]
        rows.append({"challenge": name, "test_case_ids": d["test_case_ids"], "verdicts": d["verdicts"],
                     "tool_verdict": d["tool_verdict"], "fault_detected": d["fault_detected"],
                     "ground_truth_status": _gt_status(gt_labels.get(name)),
                     "solved_flag": solved.get(name)})
    report: dict[str, Any] = {
        "targeted_challenges": len(rows),
        "independent_findings_note": "Lỗi ngoài danh mục challenge (juice_shop_challenge=null) được báo trong "
                                     "test_validation_results.json/summary.faults, KHÔNG nằm trong confusion theo challenge.",
        "rows": rows}
    if gt_labels:
        report["property_level"] = _metrics(rows)
    if solved:
        report["challenge_completion"] = {
            "solved_true": sorted(n for n, s in solved.items() if s and n in det),
            "solved_false": sorted(n for n, s in solved.items() if not s and n in det),
            "note": "Tham chiếu; không dùng làm oracle. solved=false KHÔNG đồng nghĩa không có lỗ hổng."}
    return report


def _fmt(x: Any) -> str:
    return "—" if x is None else (f"{x:.2f}" if isinstance(x, float) else str(x))


def print_report(report: dict[str, Any]) -> None:
    print(f"Challenge nhắm tới: {report['targeted_challenges']}\n")
    hdr = f"{'challenge':22} {'tool':12} {'fault?':7} {'ground_truth':14} {'solved':7}"
    print(hdr); print("-" * len(hdr))
    for r in report["rows"]:
        print(f"{r['challenge']:22} {r['tool_verdict']:12} {('yes' if r['fault_detected'] else 'no'):7} "
              f"{str(r['ground_truth_status']):14} {_fmt(r['solved_flag']):7}")
    m = report.get("property_level")
    if m:
        print(f"\n== PROPERTY-LEVEL (mẫu số kết luận được = {m['scored_denominator']}) ==")
        print(f"  TP={m['tp']} TN={m['tn']} FP={m['fp']} FN={m['fn']}")
        print(f"  recall={_fmt(m['recall'])}  precision={_fmt(m['precision'])}  F1={_fmt(m['f1'])}")
        print(f"  loại trừ UNKNOWN: {m['excluded_unknown'] or '—'}")
        print(f"  loại trừ công-cụ-INCONCLUSIVE: {m['excluded_tool_inconclusive'] or '—'}")
    cc = report.get("challenge_completion")
    if cc:
        print(f"\n== CHALLENGE COMPLETION (/api/Challenges, chỉ tham chiếu) ==")
        print(f"  solved=true : {cc['solved_true'] or '—'}")
        print(f"  solved=false: {cc['solved_false'] or '—'}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Đối chiếu kết quả công cụ với ground truth Juice Shop")
    p.add_argument("--validation", default="juiceshop/test_validation_results.json")
    p.add_argument("--ground-truth", default="juiceshop/ground_truth.json")
    p.add_argument("--challenges-url", default=None, help="vd http://127.0.0.1:3000 (gọi GET /api/Challenges)")
    p.add_argument("--challenges-file", default=None, help="snapshot JSON của /api/Challenges")
    p.add_argument("--output", default=None)
    args = p.parse_args(argv)
    try:
        validation = _read_json(args.validation)
        ground_truth = _read_json(args.ground_truth) if args.ground_truth and Path(args.ground_truth).exists() else None
        challenges = None
        if args.challenges_file:
            raw = _read_json(args.challenges_file)
            challenges = raw.get("data", raw) if isinstance(raw, dict) else raw
        elif args.challenges_url:
            challenges = fetch_challenges(args.challenges_url)
    except (OSError, json.JSONDecodeError, urllib.error.URLError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    report = build_report(validation, ground_truth, challenges)
    print_report(report)
    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
