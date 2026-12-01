"""Tự động sinh test case Juice Shop từ đường kiểm thử (Test Path Generator) + EFSM.

Thay cho việc viết test case bằng tay. Tái dùng:
* **Guard Evaluator** + **bộ giải guard** của ``test_data_generator.TestDataGenerator`` (chỉ cần model, không cần
  catalog của BShop) để chọn giá trị ``quantity`` HỢP LỆ (bước dương) / VI PHẠM (bước âm NT_NEGATIVE_QTY).
* Đường kiểm thử do ``test_path_generator.py`` sinh (``juiceshop/test_paths.json``).

Sinh ra ``juiceshop/test_cases.json`` đúng schema mà ``api_test_executor.py`` + ``assertion_validator.py`` tiêu thụ.

Quy ước hiện thực (``juiceshop/data_mapping.json``):
* Transition ``implemented_by == "profile_setup"`` (đăng nhập) KHÔNG phát sinh bước — profile tự lo phiên actor.
* ``subject`` của transition/negative → actor: self=victim, other=attacker, any=anon.
* ``target_basket_id``: self → giỏ của chính actor (``$var:victim.bid``); other → giỏ victim trong khi actor là
  attacker ⇒ hiện thực tự nhiên BOLA (``invalid_condition: target_basket_id != actor_basket_id``).
* ``requested_privileged == 1`` ⇒ thêm ``role: "admin"`` vào body đăng ký (mass assignment).

Chạy::

    python juiceshop/generate_cases.py --paths juiceshop/test_paths.json --model juiceshop/efsm_model.json \
        --mapping juiceshop/data_mapping.json --output juiceshop/test_cases.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from test_data_generator import SolveStatus, TestDataGenerator  # noqa: E402


_SEVERITY_BY_CATEGORY = {
    "BOLA_READ": "HIGH", "BOLA_WRITE": "HIGH", "BOLA_DELETE": "HIGH", "MASS_ASSIGNMENT": "CRITICAL",
    "DOMAIN_CONSTRAINT": "HIGH", "MISSING_PRECONDITION": "LOW", "OPERATION_ON_NONEXISTENT": "LOW",
}


class GenerateError(Exception):
    pass


def _read(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GenerateError(f"không đọc được {path}: {exc}") from exc


class CaseGenerator:
    def __init__(self, model_path: Path, mapping: dict[str, Any]) -> None:
        self.tdg = TestDataGenerator(str(model_path))  # chỉ cần model; cung cấp GuardEvaluator + solver
        self.model = self.tdg.model
        self.transitions = {t["id"]: t for t in self.model["transitions"]}
        self.negatives = {n["id"]: n for n in self.model.get("negative_transitions", [])}
        self.mapping = mapping
        self.roles = mapping["actor_roles"]
        self.victim = mapping.get("victim_actor", "victim")
        self.hints = dict(mapping.get("solver_hints", {}))
        self.recipes = mapping["transitions"]

    # --- chọn giá trị input bằng solver (tái dùng guard solver) --------------
    def _solve_quantity(self, guard: Any, *, violate_condition: str | None = None) -> int:
        """Giá trị quantity: thỏa ``guard`` (hợp lệ) hoặc thỏa ``violate_condition`` (vi phạm). Dùng solver Phần 5."""
        fixed = {k: v for k, v in self.hints.items() if k != "quantity"}
        target = {"expr": violate_condition} if violate_condition else guard
        res = self.tdg.solve(target, fixed=fixed, hints={}, mutable=["quantity"])
        if res.status != SolveStatus.SAT or "quantity" not in (res.assignment or {}):
            raise GenerateError(f"solver không tìm được quantity cho {'vi phạm '+violate_condition if violate_condition else 'guard'} "
                                f"({res.status}: {res.reason})")
        return int(res.assignment["quantity"])

    # --- hiện thực một trường request ---------------------------------------
    def _value(self, spec: Any, *, subject: str, solved: dict[str, Any]) -> Any:
        if "const" in spec:
            return spec["const"]
        if "ref" in spec:
            return spec["ref"]
        if "template" in spec:
            return spec["template"]
        if "var" in spec:
            name = spec["var"]
            realized = self.mapping.get("var_request_value", {}).get(name)
            if realized is not None:
                tmpl = realized[subject]
                return tmpl.replace("{self}", self.roles["self"]).replace("{victim}", self.victim) \
                           .replace("{other}", self.roles["other"])
            if name in solved:
                return solved[name]
            raise GenerateError(f"không hiện thực được biến '{name}'")
        raise GenerateError(f"spec trường không hỗ trợ: {spec}")

    def _build_body(self, recipe: dict[str, Any], *, subject: str, solved: dict[str, Any],
                    requested_privileged: int) -> dict[str, Any]:
        body: dict[str, Any] = {}
        for field, spec in recipe.get("body", {}).items():
            if "privileged_only" in spec:
                if requested_privileged == 1:
                    body[field] = spec["privileged_only"]  # chỉ gửi role khi đăng ký đặc quyền
                continue
            body[field] = self._value(spec, subject=subject, solved=solved)
        return body

    def _build_params(self, recipe: dict[str, Any], *, subject: str, solved: dict[str, Any]) -> dict[str, Any]:
        return {k: self._value(v, subject=subject, solved=solved) for k, v in recipe.get("path_params", {}).items()}

    def _actor(self, subject: str) -> str:
        return self.roles.get(subject, self.roles["self"])

    # --- một bước ------------------------------------------------------------
    def _transition_step(self, step_no: int, tid: str, *, role: str = "path") -> dict[str, Any]:
        tr = self.transitions[tid]
        subject = tr.get("subject", "self")
        recipe = self.recipes.get(tid, {})
        solved: dict[str, Any] = {}
        if any(f.get("var") == "quantity" for f in recipe.get("body", {}).values()):
            solved["quantity"] = self._solve_quantity(tr.get("guard"))
        body = self._build_body(recipe, subject=subject, solved=solved, requested_privileged=0)
        self._uniquify_email(body, step_no)
        step = {
            "step_no": step_no, "role": role, "kind": "transition", "transition_id": tid,
            "actor": self._actor(subject),
            "request": {"method": tr["api"]["method"], "path": tr["api"]["path"],
                        "path_params": self._build_params(recipe, subject=subject, solved=solved),
                        "body": body},
            "expected": {"outcome": "ACCEPT", "http_status": [tr.get("expected_http_status", 200)]},
        }
        if recipe.get("capture"):
            step["extract"] = dict(recipe["capture"])
        return step

    def _negative_step(self, step_no: int, nid: str) -> dict[str, Any]:
        neg = self.negatives[nid]
        base_id = neg["base_transition"]
        base = self.transitions[base_id]
        subject = neg.get("subject", base.get("subject", "self"))
        # recipe cơ sở của base transition, hợp nhất override riêng của negative (vd item_id/ProductId không tồn tại)
        base_recipe = self.recipes.get(base_id, {})
        override = self.mapping.get("negatives", {}).get(nid, {})
        recipe = dict(base_recipe)
        for grp in ("path_params", "body", "capture"):
            if grp in base_recipe or grp in override:
                recipe[grp] = {**base_recipe.get(grp, {}), **override.get(grp, {})}
        requested_privileged = 1 if neg.get("invalid_condition") == "requested_privileged == 1" else 0
        witness = neg.get("witness", {})
        solved: dict[str, Any] = {}
        if any(f.get("var") == "quantity" for f in recipe.get("body", {}).values()):
            # bước âm trên quantity ⇒ giá trị VI PHẠM; ngược lại quantity hợp lệ (vi phạm nằm ở subject/role)
            if "quantity" in witness:
                solved["quantity"] = witness["quantity"]  # witness tường minh (vd -100 để đơn tổng-âm)
            elif "quantity" in (neg.get("invalid_condition") or ""):
                solved["quantity"] = self._solve_quantity(base.get("guard"), violate_condition=neg["invalid_condition"])
            else:
                solved["quantity"] = self._solve_quantity(base.get("guard"))
        exp = neg.get("expected", {})
        codes = exp.get("http_status_any") or [exp.get("http_status")]
        expected: dict[str, Any] = {"outcome": exp.get("outcome", "REJECT"), "http_status": codes}
        if exp.get("assert_response"):
            expected["assert_response"] = exp["assert_response"]
        expected["note"] = f"{neg.get('violation_category')}: {neg.get('invalid_condition')}"
        severity = _SEVERITY_BY_CATEGORY.get(neg.get("violation_category"))
        step: dict[str, Any] = {
            "step_no": step_no, "role": "negative", "kind": "negative_transition", "negative_transition_id": nid,
            "actor": self._actor(subject), "fault_group": neg.get("fault_group"),
            "violation_category": neg.get("violation_category"), "severity": severity,
            "is_control": bool(neg.get("is_control", False)),
            "request": {"method": base["api"]["method"], "path": base["api"]["path"],
                        "path_params": self._build_params(recipe, subject=subject, solved=solved),
                        "body": self._build_body(recipe, subject=subject, solved=solved,
                                                 requested_privileged=requested_privileged)},
            "expected": expected,
        }
        if neg.get("precondition"):
            step["precondition"] = neg["precondition"]
        if neg.get("postcondition"):
            step["postcondition"] = self._resolve_postcondition(neg["postcondition"], solved)
        return step

    @staticmethod
    def _uniquify_email(body: dict[str, Any], step_no: int) -> None:
        """Mỗi bước đăng ký dùng email khác nhau (path có thể lặp T_REGISTER) để tránh trùng email → 400."""
        for field in ("email",):
            if isinstance(body.get(field), str) and "{nonce}" in body[field]:
                body[field] = body[field].replace("{nonce}", f"{{nonce}}s{step_no}")

    @staticmethod
    def _resolve_postcondition(pc: dict[str, Any], solved: dict[str, Any]) -> dict[str, Any]:
        """Thay 'value_from: quantity' bằng giá trị quantity đã sinh (để khẳng định dòng giỏ đổi đúng giá trị gửi)."""
        out = dict(pc)
        if pc.get("value_from") == "quantity" and "quantity" in solved:
            out["value"] = solved["quantity"]
            out.pop("value_from", None)
        return out

    # --- một path -> test case ----------------------------------------------
    def case_for_path(self, path: dict[str, Any]) -> dict[str, Any] | None:
        nid = path.get("negative_transition_id")
        steps: list[dict[str, Any]] = []
        for raw in path["steps"]:
            tid = raw.get("transition_id")
            ntid = raw.get("negative_transition_id")
            if tid is not None:
                if self.transitions[tid].get("implemented_by") == "profile_setup":
                    continue  # đăng nhập do profile lo
                steps.append(self._transition_step(len(steps) + 1, tid))
            elif ntid is not None:
                steps.append(self._negative_step(len(steps) + 1, ntid))
                for follow_tid in self.negatives[ntid].get("impact_followup", []):
                    steps.append(self._transition_step(len(steps) + 1, follow_tid, role="impact"))
        if not steps:
            return None
        challenge = (self.negatives.get(nid, {}) or {}).get("juice_shop_challenge") if nid else None
        rule_ids = sorted({r for s in path["steps"] if s.get("transition_id")
                           for r in self.transitions[s["transition_id"]].get("rule_refs", [])}
                          | set((self.negatives.get(nid, {}) or {}).get("rule_refs", []) if nid else []))
        neg = self.negatives.get(nid, {}) if nid else {}
        return {
            "test_case_id": path["path_id"], "source_path_id": path["path_id"],
            "type": "negative" if nid else "positive", "readiness": "READY",
            "negative_transition_id": nid, "juice_shop_challenge": challenge,
            "fault_group": neg.get("fault_group"), "is_control": bool(neg.get("is_control", False)),
            "security_rule_ids": rule_ids, "path_key": path.get("path_key"),
            "initial_data": {}, "steps": steps, "assertions": [],
        }

    def generate(self, paths: dict[str, Any]) -> dict[str, Any]:
        cases: list[dict[str, Any]] = []
        seen: set[tuple] = set()
        for path in paths["paths"]:
            case = self.case_for_path(path)
            if case is None:
                continue
            if case["negative_transition_id"]:
                sig = ("neg", case["negative_transition_id"],
                       tuple((s["kind"], s.get("transition_id") or s.get("negative_transition_id"), s["actor"])
                             for s in case["steps"]))
            else:
                # ca dương là smoke/đối chứng: gộp theo TẬP transition (bỏ thứ tự/lặp) cho gọn
                sig = ("pos", frozenset(s.get("transition_id") for s in case["steps"]))
            if sig in seen:
                continue  # gộp các path trùng sau khi bỏ bước đăng nhập
            seen.add(sig)
            cases.append(case)
        cases.sort(key=lambda c: (c["type"] != "negative", c["test_case_id"]))
        return {
            "schema_version": "1.0",
            "generator": "juiceshop/generate_cases.py (Guard Evaluator + Test Path Generator + guard solver)",
            "project": "OWASP Juice Shop",
            "source": {"paths": paths.get("generator"), "model": self.model.get("model_name")},
            "test_cases": cases, "unconverted_paths": [],
        }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Tự động sinh test case Juice Shop từ EFSM + test paths")
    p.add_argument("--paths", default="juiceshop/test_paths.json")
    p.add_argument("--model", default="juiceshop/efsm_model.json")
    p.add_argument("--mapping", default="juiceshop/data_mapping.json")
    p.add_argument("--output", default="juiceshop/test_cases.json")
    args = p.parse_args(argv)
    try:
        gen = CaseGenerator(Path(args.model), _read(Path(args.mapping)))
        doc = gen.generate(_read(Path(args.paths)))
    except GenerateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    Path(args.output).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    neg = sum(1 for c in doc["test_cases"] if c["type"] == "negative")
    print(f"sinh {len(doc['test_cases'])} test case ({neg} âm / {len(doc['test_cases']) - neg} dương) -> {args.output}")
    for c in doc["test_cases"]:
        if c["type"] == "negative":
            print(f"  {c['test_case_id']} [{c['negative_transition_id']}] challenge={c['juice_shop_challenge']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
