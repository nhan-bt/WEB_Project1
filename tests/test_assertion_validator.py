"""Kiểm thử Generalized Result Validator (assertion_validator.py). Thuần đọc JSON, không mạng."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from assertion_validator import (  # noqa: E402
    FAIL,
    INCONCLUSIVE,
    PASS,
    SKIPPED,
    AssertionValidator,
    InputError,
    main,
    validate_files,
)


def case(cid, steps, *, ctype="negative", ntid="NT_X", challenge="C", rules=("R1",)):
    return {"test_case_id": cid, "type": ctype, "negative_transition_id": ntid, "juice_shop_challenge": challenge,
            "security_rule_ids": list(rules), "steps": steps}


def sent(step_no, code, body):
    return {"step_no": step_no, "execution_status": "SENT",
            "response": {"status_code": code, "status_class": f"{code // 100}xx", "body": body}}


def result(cid, steps, status="COMPLETED", **extra):
    return {"test_case_id": cid, "execution_status": status, "steps": steps, "errors": extra.get("errors", [])}


def run_one(c, r):
    v = AssertionValidator({"test_cases": [c]}, {"results": [r] if r else []})
    return v.validate_case(c, r)


REJECT = {"outcome": "REJECT", "http_status": [401, 403]}
SANITIZE = {"outcome": "ACCEPT_BUT_SANITIZED", "http_status": [201],
            "assert_response": {"path": "$.data.role", "op": "==", "value": "customer"}}


class TestRejectOutcome:
    def test_accepted_when_should_reject_is_fail_and_fault(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT,
                        "request": {"method": "GET"}}])
        r = result("T", [sent(1, 200, {"data": {"Products": [{"BasketItem": {"quantity": 2}}]}})])
        out = run_one(c, r)
        assert out["verdict"] == FAIL and out["fault_detected"] is True
        assert out["confidence"] == "MEDIUM"  # chấp nhận (control thiếu) nhưng chưa có postcondition xác minh tác động

    def test_rejected_is_pass_no_fault(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT, "request": {}}])
        out = run_one(c, result("T", [sent(1, 401, {"error": "Unauthorized"})]))
        assert out["verdict"] == PASS and out["fault_detected"] is False

    def test_other_rejection_code_still_pass(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT, "request": {}}])
        out = run_one(c, result("T", [sent(1, 400, {})]))
        assert out["verdict"] == PASS


class TestSanitizeOutcome:
    def test_privileged_role_persisted_is_fail(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": SANITIZE, "request": {}}])
        out = run_one(c, result("T", [sent(1, 201, {"data": {"role": "admin"}})]))
        assert out["verdict"] == FAIL and out["fault_detected"] is True
        assert out["category"] == "MASS_ASSIGNMENT_VIOLATION" and out["confidence"] == "HIGH"
        body = [a for a in out["assertions"] if a["check"] == "response_body"][0]
        assert body["actual"] == "admin" and body["status"] == FAIL

    def test_role_forced_customer_is_pass(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": SANITIZE, "request": {}}])
        out = run_one(c, result("T", [sent(1, 201, {"data": {"role": "customer"}})]))
        assert out["verdict"] == PASS and out["fault_detected"] is False

    def test_missing_role_path_is_inconclusive(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": SANITIZE, "request": {}}])
        out = run_one(c, result("T", [sent(1, 201, {"data": {}})]))
        assert out["verdict"] == INCONCLUSIVE
        assert any(a["category"] == "MISSING_OBSERVED_DATA" for a in out["assertions"])


class TestSetupAndGates:
    def test_setup_step_without_expected_is_ignored_but_gated(self):
        steps = [{"step_no": 1, "kind": "transition", "request": {}},  # setup, no expected
                 {"step_no": 2, "kind": "negative_transition", "expected": REJECT, "request": {}}]
        c = case("T", steps)
        out = run_one(c, result("T", [sent(1, 200, {"data": {"id": 9}}), sent(2, 200, {})]))
        assert out["verdict"] == FAIL  # check step proves the violation

    def test_setup_failure_makes_inconclusive(self):
        steps = [{"step_no": 1, "kind": "transition", "request": {}},
                 {"step_no": 2, "kind": "negative_transition", "expected": REJECT, "request": {}}]
        c = case("T", steps)
        r = {"test_case_id": "T", "execution_status": "PARTIAL", "errors": [],
             "steps": [{"step_no": 1, "execution_status": "NOT_SENT"},
                       {"step_no": 2, "execution_status": "NOT_SENT"}]}
        out = run_one(c, r)
        assert out["verdict"] == INCONCLUSIVE

    def test_fail_wins_over_gate(self):
        steps = [{"step_no": 1, "kind": "transition", "request": {}},
                 {"step_no": 2, "kind": "negative_transition", "expected": REJECT, "request": {}}]
        c = case("T", steps)
        r = {"test_case_id": "T", "execution_status": "EXECUTION_ERROR", "errors": [{"message": "boom"}],
             "steps": [{"step_no": 1, "execution_status": "ERROR"}, sent(2, 200, {})]}
        out = run_one(c, r)
        assert out["verdict"] == FAIL and out["fault_detected"] is True

    def test_skipped_case(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT, "request": {}}])
        r = {"test_case_id": "T", "execution_status": "SKIPPED", "steps": [], "skip_reason": {"message": "readiness"}}
        assert run_one(c, r)["verdict"] == SKIPPED

    def test_missing_result(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT, "request": {}}])
        out = AssertionValidator({"test_cases": [c]}, {"results": []}).validate_case(c, None)
        assert out["verdict"] == INCONCLUSIVE and out["fault_detected"] is False

    def test_check_step_not_sent_is_inconclusive(self):
        c = case("T", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT, "request": {}}])
        r = {"test_case_id": "T", "execution_status": "PARTIAL", "errors": [],
             "steps": [{"step_no": 1, "execution_status": "NOT_SENT"}]}
        out = run_one(c, r)
        assert out["verdict"] == INCONCLUSIVE


class TestInputsAndDoc:
    def test_bad_inputs(self):
        with pytest.raises(InputError):
            AssertionValidator({}, {"results": []})
        with pytest.raises(InputError):
            AssertionValidator({"test_cases": []}, {})

    def test_positive_case_never_fault(self):
        c = case("T", [{"step_no": 1, "kind": "transition", "expected": {"outcome": "ACCEPT", "http_status": [200]},
                        "request": {}}], ctype="positive")
        out = run_one(c, result("T", [sent(1, 500, {})]))
        assert out["verdict"] == INCONCLUSIVE and out["fault_detected"] is False

    def test_document_summary(self):
        cs = {"test_cases": [case("A", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT, "request": {}}]),
                             case("B", [{"step_no": 1, "kind": "negative_transition", "expected": REJECT, "request": {}}],
                                  challenge="C2")]}
        rs = {"results": [result("A", [sent(1, 200, {})]), result("B", [sent(1, 403, {})])]}
        v = AssertionValidator(cs, rs)
        doc = v.document(v.validate_all(), {"test_cases": "h1", "test_execution_results": "h2"})
        assert doc["summary"]["by_verdict"] == {"FAIL": 1, "PASS": 1}
        assert doc["summary"]["faults_detected"] == 1
        assert doc["summary"]["faults"][0]["challenge"] == "C"


class TestEndToEndOnCapturedFiles:
    """Hồi quy trên file thật đã chạy executor trên Juice Shop (juiceshop/)."""

    def test_captured_juiceshop_results(self):
        doc = validate_files(ROOT / "juiceshop" / "test_cases.json", ROOT / "juiceshop" / "test_execution_results.json")
        assert doc["summary"]["faults_detected"] == 8  # 3 challenge có tên + 2 BOLA item-id + checkout rỗng + 2 vòng đời (500)
        named = {f["challenge"] for f in doc["summary"]["faults"] if f["challenge"]}
        assert named == {"View Basket", "Payback Time", "Admin Registration"}

    def test_cli(self, tmp_path, capsys):
        out = tmp_path / "v.json"
        rc = main(["--test-cases", str(ROOT / "juiceshop" / "test_cases.json"),
                   "--execution-results", str(ROOT / "juiceshop" / "test_execution_results.json"),
                   "--output", str(out), "--fail-on-fault"])
        assert rc == 1  # có FAIL
        doc = json.loads(out.read_text(encoding="utf-8"))
        assert doc["summary"]["faults_detected"] == 8
        assert "faults_detected=8" in capsys.readouterr().out
