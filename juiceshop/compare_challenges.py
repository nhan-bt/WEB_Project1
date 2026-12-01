"""Đối chiếu kết quả công cụ với ground truth của Juice Shop và đo recall / precision.

Ground truth có hai nguồn, script báo cả hai:
* ``--ground-truth juiceshop/ground_truth.json``: nhãn tay mức THUỘC TÍNH (cái công cụ thực sự kiểm). Nguồn chính để
  tính recall/precision.
* ``--challenges-url http://127.0.0.1:3000`` hoặc ``--challenges-file snapshot.json``: cờ ``solved`` của
  ``GET /api/Challenges`` (độc lập với công cụ, nhưng đo việc HOÀN TẤT chuỗi khai thác — không hẳn trùng thuộc tính).

Chỉ GỌI MẠNG khi dùng ``--challenges-url`` (đọc, không khai thác). Phần tính toán thuần đọc JSON.

Chạy (sau khi đã chạy executor + assertion_validator)::

    python juiceshop/compare_challenges.py --validation juiceshop/test_validation_results.json \
        --ground-truth juiceshop/ground_truth.json --challenges-url http://127.0.0.1:3000
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any


def _read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_bytes().decode("utf-8"))


def fetch_challenges(url: str, timeout: float = 10.0) -> list[dict[str, Any]]:
    with urllib.request.urlopen(url.rstrip("/") + "/api/Challenges", timeout=timeout) as resp:  # noqa: S310 - URL local do người dùng cung cấp
        return json.loads(resp.read().decode("utf-8")).get("data", [])


def detections(validation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """challenge -> gộp mọi test case gắn challenge đó. fault_detected = CÓ ÍT NHẤT MỘT ca FAIL.

    Một challenge có thể có nhiều ca (nhiều vector: ví dụ Manipulate Basket có vector POST bị chặn = ca đối chứng PASS,
    và vector PUT/DELETE theo item id = lỗi FAIL). Challenge bị coi là phát hiện nếu bất kỳ vector nào là lỗi.
    """
    out: dict[str, dict[str, Any]] = {}
    for r in validation.get("results", []):
        name = r.get("juice_shop_challenge")
        if not name:
            continue
        entry = out.setdefault(name, {"fault_detected": False, "test_case_ids": [], "verdicts": []})
        entry["fault_detected"] = entry["fault_detected"] or bool(r.get("fault_detected"))
        entry["test_case_ids"].append(r.get("test_case_id"))
        entry["verdicts"].append(r.get("verdict"))
    return out


def _metrics(rows: list[dict[str, Any]], truth_key: str) -> dict[str, Any]:
    """Confusion + recall/precision/F1 trên các hàng có nhãn ground truth (truth_key)."""
    tp = fp = fn = tn = 0
    labelled = [r for r in rows if r.get(truth_key) is not None]
    for r in labelled:
        pred, truth = r["fault_detected"], r[truth_key]
        tp += pred and truth
        fp += pred and not truth
        fn += (not pred) and truth
        tn += (not pred) and (not truth)
    recall = tp / (tp + fn) if (tp + fn) else None
    precision = tp / (tp + fp) if (tp + fp) else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall else (0.0 if (tp + fp + fn) else None)
    return {"n": len(labelled), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "recall": recall, "precision": precision, "f1": f1}


def build_report(validation: dict[str, Any], ground_truth: dict[str, Any] | None,
                 challenges: list[dict[str, Any]] | None) -> dict[str, Any]:
    det = detections(validation)
    gt_labels = (ground_truth or {}).get("labels", {})
    solved = {c.get("name"): bool(c.get("solved")) for c in (challenges or [])}
    rows = []
    for name in sorted(det):
        d = det[name]
        label = gt_labels.get(name)
        rows.append({
            "challenge": name, "test_case_ids": d["test_case_ids"], "verdicts": d["verdicts"],
            "fault_detected": d["fault_detected"],
            "ground_truth_vulnerable": (label or {}).get("vulnerable") if label is not None else None,
            "solved_flag": solved.get(name),  # None nếu không có nguồn challenges
        })
    report: dict[str, Any] = {"targeted_challenges": len(rows), "rows": rows}
    if gt_labels:
        report["metrics_vs_ground_truth"] = _metrics(rows, "ground_truth_vulnerable")
    if solved:
        report["metrics_vs_solved_flag"] = _metrics(rows, "solved_flag")
    return report


def _fmt(x: Any) -> str:
    return "—" if x is None else (f"{x:.2f}" if isinstance(x, float) else ("yes" if x is True else "no" if x is False else str(x)))


def print_report(report: dict[str, Any]) -> None:
    print(f"Challenge nhắm tới: {report['targeted_challenges']}\n")
    hdr = f"{'challenge':24} {'verdicts':20} {'fault?':7} {'gtruth':7} {'solved':7}"
    print(hdr); print("-" * len(hdr))
    for r in report["rows"]:
        verdicts = ",".join(dict.fromkeys(r["verdicts"]))  # gộp trùng, giữ thứ tự
        print(f"{r['challenge']:24} {verdicts:20} {_fmt(r['fault_detected']):7} "
              f"{_fmt(r['ground_truth_vulnerable']):7} {_fmt(r['solved_flag']):7}")
    for key, title in (("metrics_vs_ground_truth", "So với ground truth gán nhãn (mức thuộc tính)"),
                       ("metrics_vs_solved_flag", "So với cờ solved của /api/Challenges (mức chuỗi khai thác)")):
        m = report.get(key)
        if not m:
            continue
        print(f"\n{title}  (n={m['n']})")
        print(f"  TP={m['tp']} FP={m['fp']} FN={m['fn']} TN={m['tn']}")
        print(f"  recall={_fmt(m['recall'])}  precision={_fmt(m['precision'])}  F1={_fmt(m['f1'])}")
    if report.get("metrics_vs_solved_flag") and report.get("metrics_vs_ground_truth"):
        print("\nLưu ý: lệch giữa hai cột là do cờ 'solved' đòi hoàn tất toàn bộ chuỗi khai thác (xem ground_truth.json/caveats).")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Đối chiếu kết quả công cụ với ground truth Juice Shop")
    p.add_argument("--validation", default="juiceshop/test_validation_results.json")
    p.add_argument("--ground-truth", default="juiceshop/ground_truth.json")
    p.add_argument("--challenges-url", default=None, help="vd http://127.0.0.1:3000 (gọi GET /api/Challenges)")
    p.add_argument("--challenges-file", default=None, help="snapshot JSON của /api/Challenges (thay cho --challenges-url)")
    p.add_argument("--output", default=None, help="ghi báo cáo JSON (tùy chọn)")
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
