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
_MISSING = object()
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
        steps_by_no = {s.get("step_no"): s for s in result.get("steps", [])}
        checks: list[dict[str, Any]] = []
        conclusions: list[dict[str, Any]] = []
        fault_group = case.get("fault_group")
        for cstep in case.get("steps", []):
            exp = cstep.get("expected")
            if not isinstance(exp, dict) or "outcome" not in exp or cstep.get("role") == "impact":
                continue  # bước setup / bước impact_followup: không phải điểm kiểm tra vi phạm ban đầu
            rstep = steps_by_no.get(cstep.get("step_no"))
            recs, concl = self._eval_step(case, cstep, exp, rstep, result)
            checks.extend(recs)
            conclusions.append(concl)
            fault_group = fault_group or cstep.get("fault_group")
        gate = self._execution_gate(case, result, steps_by_no)
        verdict, confidence, severity, category = self._combine(conclusions, gate)
        fault = verdict == FAIL and str(case.get("type", "")).upper() == "NEGATIVE"
        doc = {**head, "fault_group": fault_group, "is_control": bool(case.get("is_control", False)),
               "verdict": verdict, "confidence": confidence,
               "severity": severity if fault else None, "category": category if fault else None,
               "fault_detected": fault, "assertions": checks}
        if gate:
            doc["note"] = gate
        return doc

    @staticmethod
    def _execution_gate(case: dict[str, Any], result: dict[str, Any], steps_by_no: dict[Any, Any]) -> dict[str, Any] | None:
        if result.get("execution_status") == "EXECUTION_ERROR":
            errs = result.get("errors") or [{}]
            return {"code": EXECUTION_ISSUE, "message": "; ".join(e.get("message", "") for e in errs)[:300]}
        for cstep in case.get("steps", []):
            if cstep.get("role") == "impact":
                continue  # follow-up thất bại KHÔNG xóa finding ban đầu (ghi nhận riêng ở assertion impact)
            rstep = steps_by_no.get(cstep.get("step_no"))
            if rstep is None:
                return {"code": EXECUTION_ISSUE, "message": f"bước {cstep.get('step_no')} không có trong kết quả"}
            if rstep.get("execution_status") not in ("SENT", "FIXTURE_APPLIED"):
                return {"code": EXECUTION_ISSUE,
                        "message": f"bước {cstep.get('step_no')} có execution_status={rstep.get('execution_status')}"}
        return None

    _SEV_RANK = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1, None: 0}
    _CONF_RANK = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, None: 0}

    @classmethod
    def _combine(cls, conclusions: list[dict[str, Any]], gate: dict[str, Any] | None) -> tuple[str, str | None, str | None, str | None]:
        fails = [c for c in conclusions if c["status"] == FAIL]
        if fails:
            top = max(fails, key=lambda c: cls._SEV_RANK.get(c.get("severity"), 0))
            conf = max((c.get("confidence") for c in fails), key=lambda x: cls._CONF_RANK.get(x, 0))
            return FAIL, conf, top.get("severity"), top.get("category")
        if gate or any(c["status"] == INCONCLUSIVE for c in conclusions) or not conclusions:
            return INCONCLUSIVE, None, None, None
        conf = min((c.get("confidence") for c in conclusions), key=lambda x: cls._CONF_RANK.get(x, 99))
        return PASS, conf, None, None

    # --- đánh giá một bước điểm-kiểm-tra ---------------------------------
    def _eval_step(self, case: dict[str, Any], cstep: dict[str, Any], exp: dict[str, Any],
                   rstep: dict[str, Any] | None, result: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        n = cstep.get("step_no")
        sev = cstep.get("severity")
        base = {"step_no": n, "transition_id": cstep.get("transition_id") or cstep.get("negative_transition_id"),
                "outcome_expected": exp.get("outcome"),
                "security_rule_ids": cstep.get("security_rule_ids") or case.get("security_rule_ids", [])}
        if rstep is None or rstep.get("execution_status") != "SENT" or not isinstance(rstep.get("response"), dict):
            rec = {**base, "check": "http_status", "status": INCONCLUSIVE, "category": MISSING_DATA,
                   "expected": exp.get("http_status"), "actual": None, "evidence": "bước chưa gửi được hoặc không có response"}
            return [rec], {"status": INCONCLUSIVE, "confidence": "LOW", "severity": sev, "category": MISSING_DATA}
        resp = rstep["response"]
        code, body = resp.get("status_code"), resp.get("body")
        accepted = _is_2xx(code)
        recs: list[dict[str, Any]] = [{**base, "check": "http_status", "category": None,
                                       "expected": exp.get("http_status"), "actual": code,
                                       "actual_class": _status_class(code)}]
        # bằng chứng response (assert_response) và hậu điều kiện (observed_state)
        resp_holds = None
        if isinstance(exp.get("assert_response"), dict):
            rec, resp_holds = self._eval_assert(exp["assert_response"], body, result, base, "response_body")
            recs.append(rec)
        pc_holds, pc_confirms = None, None
        if isinstance(cstep.get("postcondition"), dict):
            pc = cstep["postcondition"]
            pc_confirms = pc.get("confirms")
            rec, pc_holds = self._eval_assert(pc, self._probe_state(rstep, pc.get("probe")), result, base,
                                              f"postcondition[{pc.get('probe')}]")
            recs.append(rec)
        pre_ok = None
        if isinstance(cstep.get("precondition"), dict):
            pre = cstep["precondition"]
            rec, pre_ok = self._eval_assert(pre, self._probe_state(rstep, pre.get("probe")), result, base,
                                            f"precondition[{pre.get('probe')}]", initial=result.get("initial_observed_state"))
            recs.append(rec)
        concl = self._conclude(exp.get("outcome"), accepted, code, exp, resp_holds, pc_holds, pc_confirms, pre_ok, sev)
        return recs, concl

    @staticmethod
    def _probe_state(rstep: dict[str, Any], probe: str | None) -> Any:
        state = rstep.get("observed_state") or {}
        return state.get(probe) if probe else state

    def _conclude(self, outcome: str | None, accepted: bool, code: Any, exp: dict[str, Any],
                  resp_holds: bool | None, pc_holds: bool | None, pc_confirms: str | None,
                  pre_ok: bool | None, sev: str | None) -> dict[str, Any]:
        def r(status, conf, category=None, severity=sev):
            return {"status": status, "confidence": conf, "severity": severity, "category": category}
        if pre_ok is False:
            return r(INCONCLUSIVE, "LOW", "PRECONDITION_NOT_MET")
        if outcome == "ACCEPT":  # bước dương: hợp lệ phải được chấp nhận
            return r(PASS, "HIGH") if accepted else r(INCONCLUSIVE, "MEDIUM", HTTP_STATUS_MISMATCH)
        if outcome == "ACCEPT_BUT_SANITIZED":
            if not accepted:
                return r(INCONCLUSIVE, "LOW", HTTP_STATUS_MISMATCH)
            if resp_holds is True:
                return r(PASS, "HIGH")
            if resp_holds is False:
                return r(FAIL, "HIGH", MASS_ASSIGNMENT)
            return r(INCONCLUSIVE, "LOW", MISSING_DATA)
        if outcome == "REJECT_GRACEFUL":
            if accepted:
                return r(FAIL, "HIGH", ACCESS_CONTROL)
            if isinstance(code, int) and code in (exp.get("http_status") or []):
                return r(PASS, "HIGH")
            return r(FAIL, "MEDIUM", "IMPROPER_ERROR_HANDLING", severity="LOW")
        if outcome == "REJECT":
            if accepted:
                harm = self._harm(resp_holds, pc_holds, pc_confirms)
                if harm == "CONFIRMED":
                    return r(FAIL, "HIGH")
                if harm == "REFUTED":
                    return r(INCONCLUSIVE, "MEDIUM", "ACCEPTED_NO_OBSERVABLE_EFFECT")
                return r(FAIL, "MEDIUM")  # chấp nhận (control thiếu) nhưng chưa quan sát được tác động
            # bị từ chối
            if pc_confirms == "no_change":
                if pc_holds is True:
                    return r(PASS, "HIGH")
                if pc_holds is False:
                    return r(FAIL, "HIGH", ACCESS_CONTROL)
            elif pc_confirms == "effect":
                if pc_holds is True:
                    return r(FAIL, "HIGH")
                if pc_holds is False:
                    return r(PASS, "HIGH")
            return r(PASS, "MEDIUM")
        return r(INCONCLUSIVE, "LOW", UNSUPPORTED)

    @staticmethod
    def _harm(resp_holds: bool | None, pc_holds: bool | None, pc_confirms: str | None) -> str:
        """Khi request được CHẤP NHẬN ở ca REJECT: tác động có hại CONFIRMED / REFUTED / UNOBSERVED."""
        if resp_holds is not None:
            return "CONFIRMED" if resp_holds else "REFUTED"
        if pc_confirms == "effect" and pc_holds is not None:
            return "CONFIRMED" if pc_holds else "REFUTED"
        if pc_confirms == "no_change" and pc_holds is not None:
            return "REFUTED" if pc_holds else "CONFIRMED"  # no_change đúng = không hại; sai = có thay đổi
        return "UNOBSERVED"

    def _resolve_value(self, spec: dict[str, Any], result: dict[str, Any]) -> Any:
        """Giá trị so sánh: 'value' tĩnh, hoặc 'value_ref'=$var:<actor>.<biến> lấy từ phiên actor (bid... không bị che)."""
        if "value_ref" in spec:
            ref = spec["value_ref"]
            if isinstance(ref, str) and ref.startswith("$var:"):
                actor, _, key = ref[len("$var:"):].partition(".")
                try:
                    return result.get("actors", {})[actor]["variables"][key]
                except KeyError:
                    return _MISSING
            return ref
        return spec.get("value")

    def _eval_assert(self, spec: dict[str, Any], doc: Any, result: dict[str, Any], base: dict[str, Any],
                     check: str, initial: Any = None) -> tuple[dict[str, Any], bool | None]:
        """Đánh giá {path, op, value|value_ref} trên ``doc``. op present/absent dựa số phần tử khớp.
        Trả về (bản ghi assertion, holds) với holds True/False/None(không quan sát được)."""
        path, op = spec.get("path", "$"), spec.get("op", "==")
        rec = {**base, "check": check, "op": op, "path": path}
        if doc is None:
            return {**rec, "status": INCONCLUSIVE, "category": MISSING_DATA, "actual": None,
                    "evidence": "không quan sát được (probe/response trống)"}, None
        try:
            found = jsonpath(doc, path)
        except Exception as exc:  # noqa: BLE001
            return {**rec, "status": INCONCLUSIVE, "category": SPEC_ISSUE, "actual": None,
                    "evidence": f"JSONPath lỗi: {exc}"}, None
        if op in ("present", "absent"):
            holds = (len(found) == 0) if op == "absent" else (len(found) > 0)
            return {**rec, "status": (PASS if holds else FAIL), "category": None, "actual": f"{len(found)} khớp",
                    "evidence": f"{path}: {len(found)} phần tử khớp ⇒ {op}={holds}"}, holds
        value = self._resolve_value(spec, result)
        rec["expected"] = value
        if value is _MISSING:
            return {**rec, "status": INCONCLUSIVE, "category": MISSING_DATA, "actual": None,
                    "evidence": f"không giải được value_ref {spec.get('value_ref')!r}"}, None
        if op not in _OPS:
            return {**rec, "status": INCONCLUSIVE, "category": UNSUPPORTED, "actual": None,
                    "evidence": f"toán tử '{op}' chưa hỗ trợ"}, None
        if len(found) != 1:
            return {**rec, "status": INCONCLUSIVE, "category": MISSING_DATA, "actual": None,
                    "evidence": f"{path} khớp {len(found)} giá trị; không kết luận"}, None
        actual = found[0]
        holds = bool(_OPS[op](actual, value))
        return {**rec, "status": (PASS if holds else FAIL), "category": None, "actual": actual,
                "evidence": f"{path} = {actual!r} {op} {value!r} ⇒ {holds}"}, holds

    # --- document --------------------------------------------------------
    def document(self, results: list[dict[str, Any]], hashes: dict[str, str | None]) -> dict[str, Any]:
        by_verdict = Counter(r["verdict"] for r in results)
        faults = [r for r in results if r["fault_detected"]]
        negatives = [r for r in results if r.get("type") == "NEGATIVE"]
        controls = [r for r in negatives if r.get("is_control")]
        by_group: dict[str, dict[str, int]] = {}
        for r in negatives:
            g = by_group.setdefault(r.get("fault_group") or "UNSPECIFIED",
                                    {"total": 0, "FAIL": 0, "PASS": 0, "INCONCLUSIVE": 0, "controls": 0})
            g["total"] += 1
            g[r["verdict"]] = g.get(r["verdict"], 0) + 1
            if r.get("is_control"):
                g["controls"] += 1
        return {
            "schema_version": SCHEMA_VERSION, "validator": VALIDATOR_NAME,
            "scope": "đối chiếu steps[].expected + precondition/postcondition (observed_state) với kết quả đã ghi; chỉ đọc JSON.",
            "source": {"test_cases": self.cases.get("generator"), "project": self.cases.get("project"),
                       "hashes": hashes},
            "summary": {
                "total": len(results), "by_verdict": dict(sorted(by_verdict.items())),
                "negatives": len(negatives), "controls": len(controls),
                "controls_passed": sum(1 for r in controls if r["verdict"] == PASS),
                "faults_detected": len(faults),
                "by_fault_group": by_group,
                "by_severity": dict(Counter(r.get("severity") for r in faults if r.get("severity"))),
                "faults": [{"test_case_id": r["test_case_id"], "challenge": r["juice_shop_challenge"],
                            "negative_transition_id": r["negative_transition_id"], "fault_group": r.get("fault_group"),
                            "violation": (r.get("category")), "severity": r.get("severity"),
                            "confidence": r.get("confidence"), "security_rule_ids": r["security_rule_ids"]}
                           for r in faults],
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
