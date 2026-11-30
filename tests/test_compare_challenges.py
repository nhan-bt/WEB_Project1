"""Kiểm thử script đối chiếu ground truth (juiceshop/compare_challenges.py). Không gọi mạng."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("compare_challenges", ROOT / "juiceshop" / "compare_challenges.py")
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


VALIDATION = {"results": [
    {"test_case_id": "JS-VIEW-BASKET-01", "juice_shop_challenge": "View Basket", "verdict": "FAIL", "fault_detected": True},
    {"test_case_id": "JS-MANIPULATE-BASKET-01", "juice_shop_challenge": "Manipulate Basket", "verdict": "PASS", "fault_detected": False},
    {"test_case_id": "JS-PAYBACK-TIME-01", "juice_shop_challenge": "Payback Time", "verdict": "FAIL", "fault_detected": True},
    {"test_case_id": "JS-ADMIN-REGISTRATION-01", "juice_shop_challenge": "Admin Registration", "verdict": "FAIL", "fault_detected": True},
]}
GROUND_TRUTH = {"labels": {
    "View Basket": {"vulnerable": True}, "Manipulate Basket": {"vulnerable": False},
    "Payback Time": {"vulnerable": True}, "Admin Registration": {"vulnerable": True}}}
CHALLENGES = [
    {"name": "View Basket", "solved": True}, {"name": "Manipulate Basket", "solved": False},
    {"name": "Payback Time", "solved": False}, {"name": "Admin Registration", "solved": True},
    {"name": "Score Board", "solved": True}]


def test_detections_maps_by_challenge():
    det = cc.detections(VALIDATION)
    assert set(det) == {"View Basket", "Manipulate Basket", "Payback Time", "Admin Registration"}
    assert det["View Basket"]["fault_detected"] is True
    assert det["Manipulate Basket"]["fault_detected"] is False


def test_perfect_vs_ground_truth():
    report = cc.build_report(VALIDATION, GROUND_TRUTH, None)
    m = report["metrics_vs_ground_truth"]
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (3, 0, 0, 1)
    assert m["recall"] == 1.0 and m["precision"] == 1.0 and m["f1"] == 1.0
    assert "metrics_vs_solved_flag" not in report


def test_solved_flag_precision_drop_from_incomplete_chain():
    report = cc.build_report(VALIDATION, GROUND_TRUTH, CHALLENGES)
    m = report["metrics_vs_solved_flag"]
    # Payback Time: flagged nhưng chưa 'solved' (chưa checkout) -> 1 FP
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (2, 1, 0, 1)
    assert m["recall"] == 1.0 and round(m["precision"], 2) == 0.67


def test_rows_carry_both_truth_columns():
    rows = {r["challenge"]: r for r in cc.build_report(VALIDATION, GROUND_TRUTH, CHALLENGES)["rows"]}
    pt = rows["Payback Time"]
    assert pt["fault_detected"] is True and pt["ground_truth_vulnerable"] is True and pt["solved_flag"] is False


def test_no_ground_truth_omits_metrics():
    report = cc.build_report(VALIDATION, None, None)
    assert "metrics_vs_ground_truth" not in report and "metrics_vs_solved_flag" not in report
    assert report["targeted_challenges"] == 4


def test_metrics_no_positive_prediction():
    val = {"results": [{"juice_shop_challenge": "X", "verdict": "PASS", "fault_detected": False, "test_case_id": "t"}]}
    gt = {"labels": {"X": {"vulnerable": True}}}
    m = cc.build_report(val, gt, None)["metrics_vs_ground_truth"]
    assert (m["tp"], m["fn"]) == (0, 1) and m["recall"] == 0.0 and m["precision"] is None


def test_cli_with_challenges_file(tmp_path, capsys):
    import json
    (tmp_path / "val.json").write_text(json.dumps(VALIDATION), encoding="utf-8")
    (tmp_path / "gt.json").write_text(json.dumps(GROUND_TRUTH), encoding="utf-8")
    (tmp_path / "ch.json").write_text(json.dumps({"data": CHALLENGES}), encoding="utf-8")
    out = tmp_path / "report.json"
    rc = cc.main(["--validation", str(tmp_path / "val.json"), "--ground-truth", str(tmp_path / "gt.json"),
                  "--challenges-file", str(tmp_path / "ch.json"), "--output", str(out)])
    assert rc == 0 and out.exists()
    printed = capsys.readouterr().out
    assert "recall=1.00" in printed and "precision=0.67" in printed
