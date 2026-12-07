"""Kiểm thử script đối chiếu ground truth (juiceshop/compare_challenges.py). Không gọi mạng."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("compare_challenges", ROOT / "juiceshop" / "compare_challenges.py")
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


VALIDATION = {"results": [
    {"test_case_id": "N-VIEW", "juice_shop_challenge": "View Basket", "verdict": "FAIL", "fault_detected": True},
    {"test_case_id": "N-ADMIN", "juice_shop_challenge": "Admin Registration", "verdict": "FAIL", "fault_detected": True},
    {"test_case_id": "N-PAY", "juice_shop_challenge": "Payback Time", "verdict": "FAIL", "fault_detected": True},
    {"test_case_id": "N-MANIP", "juice_shop_challenge": "Manipulate Basket", "verdict": "PASS", "fault_detected": False},
    {"test_case_id": "N-CTRL", "juice_shop_challenge": "Enforced Control", "verdict": "PASS", "fault_detected": False},
    {"test_case_id": "N-NODATA", "juice_shop_challenge": "Unobservable", "verdict": "INCONCLUSIVE", "fault_detected": False},
    {"test_case_id": "N-NOCHAL", "juice_shop_challenge": None, "verdict": "FAIL", "fault_detected": True},
]}
GROUND_TRUTH = {"labels": {
    "View Basket": {"status": "VULNERABLE"}, "Admin Registration": {"status": "VULNERABLE"},
    "Payback Time": {"status": "VULNERABLE"}, "Manipulate Basket": {"status": "UNKNOWN"},
    "Enforced Control": {"status": "NOT_VULNERABLE"}, "Unobservable": {"status": "VULNERABLE"}}}
CHALLENGES = [
    {"name": "View Basket", "solved": True}, {"name": "Admin Registration", "solved": True},
    {"name": "Payback Time", "solved": True}, {"name": "Manipulate Basket", "solved": False},
    {"name": "Enforced Control", "solved": False}, {"name": "Score Board", "solved": True}]


def test_detections_aggregates_and_ignores_null_challenge():
    det = cc.detections(VALIDATION)
    assert "Unobservable" in det and None not in det  # ca không gắn challenge bị bỏ khỏi đối chiếu theo challenge
    assert det["View Basket"]["tool_verdict"] == "FAIL"
    assert det["Manipulate Basket"]["tool_verdict"] == "PASS"
    assert det["Unobservable"]["tool_verdict"] == "INCONCLUSIVE"


def test_property_level_excludes_unknown_and_inconclusive():
    m = cc.build_report(VALIDATION, GROUND_TRUTH, None)["property_level"]
    # TP: View/Admin/Payback (VULNERABLE+FAIL); TN: Enforced Control (NOT_VULNERABLE+PASS)
    assert (m["tp"], m["tn"], m["fp"], m["fn"]) == (3, 1, 0, 0)
    assert m["recall"] == 1.0 and m["precision"] == 1.0 and m["f1"] == 1.0
    assert m["scored_denominator"] == 4
    assert m["excluded_unknown"] == ["Manipulate Basket"]           # UNKNOWN không vào mẫu số
    assert m["excluded_tool_inconclusive"] == ["Unobservable"]      # công cụ không kết luận -> báo riêng


def test_false_negative_counted():
    val = {"results": [{"juice_shop_challenge": "X", "verdict": "PASS", "fault_detected": False, "test_case_id": "t"}]}
    gt = {"labels": {"X": {"status": "VULNERABLE"}}}
    m = cc.build_report(val, gt, None)["property_level"]
    assert (m["tp"], m["fn"]) == (0, 1) and m["recall"] == 0.0 and m["precision"] is None


def test_challenge_completion_separate_from_property():
    report = cc.build_report(VALIDATION, GROUND_TRUTH, CHALLENGES)
    cc_block = report["challenge_completion"]
    assert "View Basket" in cc_block["solved_true"] and "Manipulate Basket" in cc_block["solved_false"]
    assert "Score Board" not in cc_block["solved_true"]  # không nằm trong tập nhắm tới
    # property-level không bị cờ solved làm sai lệch (Payback solved=true vẫn TP, không tính 2 lần)
    assert report["property_level"]["tp"] == 3


def test_legacy_vulnerable_bool_still_read():
    gt = {"labels": {"View Basket": {"vulnerable": True}}}
    val = {"results": [{"juice_shop_challenge": "View Basket", "verdict": "FAIL", "fault_detected": True, "test_case_id": "t"}]}
    m = cc.build_report(val, gt, None)["property_level"]
    assert m["tp"] == 1


def test_cli(tmp_path, capsys):
    (tmp_path / "val.json").write_text(json.dumps(VALIDATION), encoding="utf-8")
    (tmp_path / "gt.json").write_text(json.dumps(GROUND_TRUTH), encoding="utf-8")
    (tmp_path / "ch.json").write_text(json.dumps({"data": CHALLENGES}), encoding="utf-8")
    out = tmp_path / "report.json"
    rc = cc.main(["--validation", str(tmp_path / "val.json"), "--ground-truth", str(tmp_path / "gt.json"),
                  "--challenges-file", str(tmp_path / "ch.json"), "--output", str(out)])
    assert rc == 0 and out.exists()
    printed = capsys.readouterr().out
    assert "recall=1.00" in printed and "precision=1.00" in printed and "UNKNOWN" in printed
