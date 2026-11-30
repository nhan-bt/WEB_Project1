"""Generalized Result Validator (Phần 7, cho target theo profile — ví dụ OWASP Juice Shop).

Vì sao TÁCH khỏi ``result_validator.py``: validator của BShop suy ra oracle từ shadow-state EFSM (tồn kho/giỏ/đơn,
INV-01..12) — gắn chặt với BShop. Test case theo profile (``juiceshop/test_cases.json``) mang **oracle tự mô tả**
trong ``steps[].expected`` (``outcome``, ``http_status``, ``assert_response``). Module này đọc chính các block đó.

Nguyên tắc (giống Phần 7 của BShop):
* Chỉ ĐỌC JSON. Không gửi HTTP, không chạm database, không import executor/backend.
* Thiếu dữ liệu quan sát ⇒ INCONCLUSIVE, không bao giờ tự PASS. HTTP không tự quyết định kết quả.
* Mỗi test case trong phạm vi này là một kiểm thử bảo mật âm (negative): ``outcome`` mong đợi là REJECT hoặc
  ACCEPT_BUT_SANITIZED. ``FAIL`` nghĩa là thuộc tính bảo mật bị vi phạm ⇒ **phát hiện lỗi** (``fault_detected``).

Chạy::

    python assertion_validator.py --test-cases juiceshop/test_cases.json \
        --execution-results juiceshop/test_execution_results.json --output juiceshop/test_validation_results.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from target_profile import jsonpath

VALIDATOR_NAME = "Generalized Result Validator"
SCHEMA_VERSION = "1.0"

PASS, FAIL, SKIPPED, INCONCLUSIVE = "PASS", "FAIL", "SKIPPED", "INCONCLUSIVE"

# Nhãn phân loại sơ bộ (truy vết, không phải mức độ nghiêm trọng)
ACCESS_CONTROL = "ACCESS_CONTROL_VIOLATION"
DOMAIN_CONSTRAINT = "DOMAIN_CONSTRAINT_VIOLATION"
MASS_ASSIGNMENT = "MASS_ASSIGNMENT_VIOLATION"
HTTP_STATUS_MISMATCH = "HTTP_STATUS_MISMATCH"
MISSING_DATA = "MISSING_OBSERVED_DATA"
EXECUTION_ISSUE = "EXECUTION_ISSUE"
UNSUPPORTED = "UNSUPPORTED_EXPECTATION"
SPEC_ISSUE = "SPEC_OR_TESTDATA_ISSUE"

_CATEGORY_BY_OUTCOME = {"REJECT": ACCESS_CONTROL, "ACCEPT_BUT_SANITIZED": MASS_ASSIGNMENT}
_OPS = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b, ">": lambda a, b: a > b,
        ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
        "in": lambda a, b: a in b, "not_in": lambda a, b: a not in b}


class ValidatorError(Exception):
    """Lỗi chung của validator."""


class InputError(ValidatorError):
    """File đầu vào không đọc được hoặc sai cấu trúc tổng thể."""


def _read_json(path: Path, label: str) -> tuple[Any, str]:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise InputError(f"không đọc được {label} ({path}): {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{label} không phải JSON hợp lệ: {exc}") from exc


def _status_class(code: Any) -> str | None:
    return f"{code // 100}xx" if isinstance(code, int) and 100 <= code < 600 else None


def _is_2xx(code: Any) -> bool:
    return isinstance(code, int) and 200 <= code < 300


class AssertionValidator:
    """Đối chiếu ``steps[].expected`` của test case với response đã ghi trong execution results."""

    def __init__(self, cases: dict[str, Any], results: dict[str, Any]) -> None:
        if not isinstance(cases, dict) or not isinstance(cases.get("test_cases"), list):
            raise InputError("test_cases.json: thiếu danh sách 'test_cases'")
        if not isinstance(results, dict) or not isinstance(results.get("results"), list):
            raise InputError("test_execution_results.json: thiếu danh sách 'results'")
        self.cases = cases
        self.results_by_id = {r.get("test_case_id"): r for r in results["results"] if r.get("test_case_id")}
        self.results = results

    # --- suite -----------------------------------------------------------
    def validate_all(self) -> list[dict[str, Any]]:
        out = []
        for case in self.cases["test_cases"]:
            out.append(self.validate_case(case, self.results_by_id.get(case.get("test_case_id"))))
        return out

    def validate_case(self, case: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
        cid = case.get("test_case_id")
        head = {"test_case_id": cid, "type": str(case.get("type", "")).upper() or None,
                "juice_shop_challenge": case.get("juice_shop_challenge"),
                "security_rule_ids": case.get("security_rule_ids", []),
                "negative_transition_id": case.get("negative_transition_id")}
        if result is None:
            return {**head, "verdict": INCONCLUSIVE, "fault_detected": False, "assertions": [],
                    "note": {"code": EXECUTION_ISSUE, "message": "không có kết quả thực thi cho test case này"}}
        exec_status = result.get("execution_status")
        if exec_status == "SKIPPED":
            return {**head, "verdict": SKIPPED, "fault_detected": False, "assertions": [],
                    "note": {"code": "SKIPPED", "message": (result.get("skip_reason") or {}).get("message", "")}}
        assertions, steps_by_no = [], {s.get("step_no"): s for s in result.get("steps", [])}
        for cstep in case.get("steps", []):
            exp = cstep.get("expected")
            if not isinstance(exp, dict) or "outcome" not in exp:
                continue  # bước setup, không phải điểm kiểm tra
            rstep = steps_by_no.get(cstep.get("step_no"))
            assertions.extend(self._eval_step(case, cstep, exp, rstep))
        # cổng thực thi: lỗi ở các bước khác (setup) làm điểm kiểm tra không kết luận được
        gate = self._execution_gate(case, result, steps_by_no)
        verdict = self._verdict([a["status"] for a in assertions], gate)
        fault = verdict == FAIL and str(case.get("type", "")).upper() == "NEGATIVE"
        doc = {**head, "verdict": verdict, "fault_detected": fault, "assertions": assertions}
        if gate:
            doc["note"] = gate
        return doc

    @staticmethod
    def _execution_gate(case: dict[str, Any], result: dict[str, Any], steps_by_no: dict[Any, Any]) -> dict[str, Any] | None:
        if result.get("execution_status") == "EXECUTION_ERROR":
            errs = result.get("errors") or [{}]
            return {"code": EXECUTION_ISSUE, "message": "; ".join(e.get("message", "") for e in errs)[:300]}
        for cstep in case.get("steps", []):
            rstep = steps_by_no.get(cstep.get("step_no"))
            if rstep is None:
                return {"code": EXECUTION_ISSUE, "message": f"bước {cstep.get('step_no')} không có trong kết quả"}
            if rstep.get("execution_status") not in ("SENT", "FIXTURE_APPLIED"):
                return {"code": EXECUTION_ISSUE,
                        "message": f"bước {cstep.get('step_no')} có execution_status={rstep.get('execution_status')}"}
        return None

    @staticmethod
    def _verdict(statuses: list[str], gate: dict[str, Any] | None) -> str:
        if FAIL in statuses:
            return FAIL  # vi phạm bảo mật được chứng minh bằng dữ liệu, kể cả khi có bước lỗi khác
        if gate or INCONCLUSIVE in statuses:
            return INCONCLUSIVE
        if not statuses:
            return INCONCLUSIVE
        return PASS

    # --- step ------------------------------------------------------------
    def _eval_step(self, case: dict[str, Any], cstep: dict[str, Any], exp: dict[str, Any],
                   rstep: dict[str, Any] | None) -> list[dict[str, Any]]:
        n = cstep.get("step_no")
        base = {"step_no": n, "transition_id": cstep.get("transition_id") or cstep.get("negative_transition_id"),
                "outcome_expected": exp.get("outcome"), "security_rule_ids": cstep.get("security_rule_ids")
                or case.get("security_rule_ids", [])}
        category = _CATEGORY_BY_OUTCOME.get(exp.get("outcome"), DOMAIN_CONSTRAINT)
        if exp.get("outcome") == "DOMAIN_CONSTRAINT" or (case.get("negative_transition_id") or "").find("QTY") >= 0:
            category = DOMAIN_CONSTRAINT
        if rstep is None or rstep.get("execution_status") != "SENT" or not isinstance(rstep.get("response"), dict):
            return [{**base, "check": "http_status", "status": INCONCLUSIVE, "category": MISSING_DATA,
                     "expected": exp.get("http_status"), "actual": None,
                     "evidence": "bước chưa gửi được hoặc không có response"}]
        resp = rstep["response"]
        code = resp.get("status_code")
        body = resp.get("body")
        out = [self._check_status(base, exp, category, code)]
        if exp.get("outcome") == "ACCEPT_BUT_SANITIZED" and isinstance(exp.get("assert_response"), dict):
            out.append(self._check_response(base, exp["assert_response"], body))
        return out

    def _check_status(self, base: dict[str, Any], exp: dict[str, Any], category: str, code: Any) -> dict[str, Any]:
        outcome = exp.get("outcome")
        expected_codes = exp.get("http_status")
        rec = {**base, "check": "http_status", "expected": expected_codes, "actual": code,
               "actual_class": _status_class(code)}
        if outcome == "REJECT":
            # vi phạm = request bị CHẤP NHẬN (2xx) trong khi lẽ ra phải bị từ chối
            if _is_2xx(code):
                return {**rec, "status": FAIL, "category": category,
                        "evidence": f"request lẽ ra phải bị từ chối nhưng server trả HTTP {code} (chấp nhận)"}
            return {**rec, "status": PASS, "category": None,
                    "evidence": f"request bị từ chối (HTTP {code}) đúng như mong đợi"}
        if outcome in ("ACCEPT", "ACCEPT_BUT_SANITIZED"):
            if _is_2xx(code):
                return {**rec, "status": PASS, "category": None, "evidence": f"request được chấp nhận (HTTP {code})"}
            return {**rec, "status": INCONCLUSIVE, "category": HTTP_STATUS_MISMATCH,
                    "evidence": f"mong đợi được chấp nhận nhưng HTTP {code}; không kết luận thuộc tính bảo mật"}
        return {**rec, "status": INCONCLUSIVE, "category": UNSUPPORTED,
                "evidence": f"outcome '{outcome}' chưa được hỗ trợ"}

    def _check_response(self, base: dict[str, Any], ar: dict[str, Any], body: Any) -> dict[str, Any]:
        path, op, value = ar.get("path"), ar.get("op", "=="), ar.get("value")
        rec = {**base, "check": "response_body", "expr": f"{path} {op} {value!r}", "expected": value}
        if op not in _OPS:
            return {**rec, "status": INCONCLUSIVE, "category": UNSUPPORTED, "actual": None,
                    "evidence": f"toán tử '{op}' chưa được hỗ trợ"}
        try:
            found = jsonpath(body, path)
        except Exception as exc:  # noqa: BLE001 - JSONPath sai cú pháp là lỗi spec, không kết luận
            return {**rec, "status": INCONCLUSIVE, "category": SPEC_ISSUE, "actual": None,
                    "evidence": f"JSONPath lỗi: {exc}"}
        if len(found) != 1:
            return {**rec, "status": INCONCLUSIVE, "category": MISSING_DATA, "actual": None,
                    "evidence": f"{path} khớp {len(found)} giá trị trong response; không kết luận được"}
        actual = found[0]
        holds = _OPS[op](actual, value)
        if holds:
            return {**rec, "status": PASS, "category": None, "actual": actual,
                    "evidence": f"{path} = {actual!r} đúng ràng buộc (đã làm sạch)"}
        return {**rec, "status": FAIL, "category": MASS_ASSIGNMENT, "actual": actual,
                "evidence": f"{path} = {actual!r}, không thỏa '{op} {value!r}' ⇒ thuộc tính đặc quyền do client đặt được"}

    # --- document --------------------------------------------------------
    def document(self, results: list[dict[str, Any]], hashes: dict[str, str | None]) -> dict[str, Any]:
        by_verdict = Counter(r["verdict"] for r in results)
        faults = [r for r in results if r["fault_detected"]]
        return {
            "schema_version": SCHEMA_VERSION, "validator": VALIDATOR_NAME,
            "scope": "đối chiếu steps[].expected (oracle tự mô tả) với response đã ghi; chỉ đọc JSON.",
            "source": {"test_cases": self.cases.get("generator"), "project": self.cases.get("project"),
                       "hashes": hashes},
            "summary": {
                "total": len(results), "by_verdict": dict(sorted(by_verdict.items())),
                "faults_detected": len(faults),
                "faults": [{"test_case_id": r["test_case_id"], "challenge": r["juice_shop_challenge"],
                            "security_rule_ids": r["security_rule_ids"]} for r in faults],
            },
            "results": results,
        }


def validate_files(test_cases: Path, execution_results: Path) -> dict[str, Any]:
    cases, ch = _read_json(Path(test_cases), "test_cases.json")
    results, rh = _read_json(Path(execution_results), "test_execution_results.json")
    v = AssertionValidator(cases, results)
    docs = v.validate_all()
    return v.document(docs, {"test_cases": ch, "test_execution_results": rh})


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=VALIDATOR_NAME)
    p.add_argument("--test-cases", default="juiceshop/test_cases.json")
    p.add_argument("--execution-results", default="juiceshop/test_execution_results.json")
    p.add_argument("--output", default="juiceshop/test_validation_results.json")
    p.add_argument("--fail-on-fault", action="store_true", help="trả mã thoát 1 nếu có test case FAIL (phát hiện lỗi)")
    args = p.parse_args(argv)
    try:
        doc = validate_files(Path(args.test_cases), Path(args.execution_results))
    except ValidatorError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    Path(args.output).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = doc["summary"]
    print(f"total={s['total']} by_verdict={s['by_verdict']} faults_detected={s['faults_detected']}")
    for f in s["faults"]:
        print(f"  FAULT {f['test_case_id']} ({f['challenge']}) rules={f['security_rule_ids']}")
    print(f"wrote {args.output}")
    return 1 if args.fail_on_fault and doc["summary"]["by_verdict"].get(FAIL) else 0


if __name__ == "__main__":
    raise SystemExit(main())
