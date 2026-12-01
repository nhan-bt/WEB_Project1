"""Tự động hóa EFSM cho Juice Shop — test hồi quy OFFLINE (không cần Docker).

Chứng minh cả 4 phần chạy thông bằng công cụ sẵn có + model juiceshop:
  [1] Guard Evaluator: nạp model strict + guard đánh giá đúng.
  [2] Test Path Generator: tự sinh đường (4 negative khớp 4 challenge).
  [3] generate_cases.py: tự sinh test case (tái dùng bộ giải guard cho quantity).
  [4] Executor (target profile) ánh xạ + thực thi, rồi assertion_validator ra verdict.

Hệ thống đích là JuiceShopMock — tái hiện ĐÚNG hành vi đã xác minh trên Juice Shop 20.4.0 thật
(IDOR đọc giỏ, chấp nhận số lượng ≤ 0 qua PUT, mass-assignment role khi đăng ký, chặn ghi giỏ người khác).
"""
from __future__ import annotations

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import test_path_generator  # noqa: E402
from api_test_executor import ApiTestExecutor, ExternalEnvironment, TransitionApiMapper  # noqa: E402
from assertion_validator import AssertionValidator  # noqa: E402
from guard_evaluator import GuardEvaluator, GuardStatus  # noqa: E402
from target_profile import ResetSpec, load_profile  # noqa: E402

_spec = importlib.util.spec_from_file_location("juice_generate_cases", ROOT / "juiceshop" / "generate_cases.py")
generate_cases = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generate_cases)

MODEL = ROOT / "juiceshop" / "efsm_model.json"
MAPPING = ROOT / "juiceshop" / "data_mapping.json"
PROFILE = ROOT / "targets" / "juiceshop.json"
CHALLENGE_BY_NT = {
    "NT_VIEW_FOREIGN_BASKET": "View Basket", "NT_ADD_FOREIGN_BASKET": "Manipulate Basket",
    "NT_MODIFY_FOREIGN_ITEM": None, "NT_DELETE_FOREIGN_ITEM": None,  # BOLA thật, không gắn challenge có tên
    "NT_CHECKOUT_EMPTY": None, "NT_ADD_OVER_LIMIT": None,  # [3] finding logic ; [5] ca đối chứng
    "NT_NEGATIVE_QTY": "Payback Time", "NT_REGISTER_PRIVILEGED": "Admin Registration",
}


# ---------------------------------------------------------------------------
# Mock Juice Shop (tái hiện hành vi thật đã xác minh)
# ---------------------------------------------------------------------------
class JuiceShopMock:
    def __init__(self) -> None:
        self.users: dict[str, dict] = {}
        self.baskets: dict[int, list] = {}
        self._item = 100

    def _user(self, req: httpx.Request) -> dict | None:
        auth = req.headers.get("Authorization", "")
        return next((u for u in self.users.values() if auth == f"Bearer tok-{u['id']}"), None)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, method = req.url.path, req.method
        body = json.loads(req.content) if req.content else {}
        if path == "/rest/admin/application-version":
            return httpx.Response(200, json={"version": "mock"})
        if (method, path) == ("POST", "/api/Users/"):
            if body.get("email") in self.users:
                return httpx.Response(400, json={"error": "exists"})
            uid = len(self.users) + 1
            self.users[body["email"]] = {"id": uid, "password": body.get("password"), "bid": 10 + uid}
            self.baskets[10 + uid] = []
            # LỖI mass assignment: role do client gửi được giữ nguyên (thật: Juice Shop trả role=admin)
            role = body.get("role", "customer")
            return httpx.Response(201, json={"status": "success", "data": {"id": uid, "email": body["email"], "role": role}})
        if (method, path) == ("POST", "/rest/user/login"):
            u = self.users.get(body.get("email"))
            if not u or u["password"] != body.get("password"):
                return httpx.Response(401, text="invalid")
            return httpx.Response(200, json={"authentication": {"token": f"tok-{u['id']}", "bid": u["bid"], "umail": body["email"]}})
        u = self._user(req)
        if u is None:
            return httpx.Response(401, json={"error": "Unauthorized"})
        if method == "GET" and path.startswith("/rest/basket/"):
            bid = int(path.rsplit("/", 1)[1])  # LỖI IDOR: không kiểm bid thuộc actor
            return httpx.Response(200, json={"status": "success", "data": {"id": bid, "UserId": bid - 10, "Products": self.baskets.get(bid, [])}})
        if (method, path) == ("POST", "/api/BasketItems/"):
            if body.get("BasketId") != u["bid"]:
                return httpx.Response(401, json={"error": "Invalid BasketId"})  # ghi giỏ người khác bị CHẶN
            if body.get("quantity", 1) > 5:
                return httpx.Response(400, json={"error": "You can order only up to 5 items of this product."})  # limit THỰC THI trên POST
            self._item += 1
            self.baskets[body["BasketId"]].append({"id": body["ProductId"], "BasketItem": {"id": self._item, "quantity": body.get("quantity", 1)}})
            return httpx.Response(200, json={"status": "success", "data": {"id": self._item, **body}})
        if method == "PUT" and path.startswith("/api/BasketItems/"):
            # LỖI: nhận mọi quantity VÀ không kiểm sở hữu item id (attacker sửa được item victim)
            return httpx.Response(200, json={"status": "success", "data": {"id": int(path.rsplit("/", 1)[1]), "quantity": body.get("quantity")}})
        if method == "DELETE" and path.startswith("/api/BasketItems/"):
            return httpx.Response(200, json={"status": "success", "data": {}})  # LỖI: xóa item không kiểm sở hữu
        if method == "POST" and path.startswith("/rest/basket/") and path.endswith("/checkout"):
            return httpx.Response(200, json={"orderConfirmation": "mock-order-001"})  # checkout nhận cả giỏ tổng-âm
        if path in ("/rest/wallet/balance", "/rest/order-history"):
            return httpx.Response(200, json={"status": "success", "data": [] if "order" in path else 0})
        if path == "/api/Quantitys/":
            return httpx.Response(200, json={"status": "success", "data": [{"ProductId": 1, "quantity": 50, "limitPerUser": 5}]})
        return httpx.Response(404, json={"error": "not found"})


def _profile_for_mock():
    return dataclasses.replace(load_profile(PROFILE), reset=ResetSpec())


# ---------------------------------------------------------------------------
# [1] Guard Evaluator
# ---------------------------------------------------------------------------
class TestGuardEvaluator:
    def test_model_loads_strict(self):
        ev = GuardEvaluator(str(MODEL), strict=True)
        assert ev.model_issues == [] and len(ev._transitions) == 7

    @pytest.mark.parametrize("state, ctx, expect", [
        ("AUTHENTICATED", {"target_basket_id": 10, "actor_basket_id": 10, "quantity": 2, "limit_per_user": 5, "stock": 50}, GuardStatus.GUARD_SATISFIED),
        ("AUTHENTICATED", {"target_basket_id": 11, "actor_basket_id": 10, "quantity": 2, "limit_per_user": 5, "stock": 50}, GuardStatus.GUARD_NOT_SATISFIED),
        ("AUTHENTICATED", {"target_basket_id": 10, "actor_basket_id": 10, "quantity": 0, "limit_per_user": 5, "stock": 50}, GuardStatus.GUARD_NOT_SATISFIED),
    ])
    def test_add_item_guard(self, state, ctx, expect):
        ev = GuardEvaluator(str(MODEL), strict=True)
        assert ev.check_transition("T_ADD_ITEM", state, ctx).status == expect

    def test_negative_conditions_applicable(self):
        ev = GuardEvaluator(str(MODEL), strict=True)
        r = ev.check_negative_transition("NT_VIEW_FOREIGN_BASKET", "AUTHENTICATED", {"target_basket_id": 11, "actor_basket_id": 10})
        assert r.status == GuardStatus.NEGATIVE_APPLICABLE
        r2 = ev.check_negative_transition("NT_NEGATIVE_QTY", "BASKET_NONEMPTY", {"quantity": -5})
        assert r2.status == GuardStatus.NEGATIVE_APPLICABLE


# ---------------------------------------------------------------------------
# [2] Test Path Generator  +  [3] generate_cases
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    d = tmp_path_factory.mktemp("juice")
    paths_out, cases_out = d / "paths.json", d / "cases.json"
    rc = test_path_generator.main(["--model", str(MODEL), "--strategy", "both", "--max-depth", "6",
                                   "--max-paths", "100", "--include-negative", "--output", str(paths_out),
                                   "--coverage-output", str(d / "cov.json")])
    assert rc == 0
    gen = generate_cases.CaseGenerator(MODEL, json.loads(MAPPING.read_text(encoding="utf-8")))
    cases_doc = gen.generate(json.loads(paths_out.read_text(encoding="utf-8")))
    cases_out.write_text(json.dumps(cases_doc, ensure_ascii=False), encoding="utf-8")
    return json.loads(paths_out.read_text(encoding="utf-8")), cases_doc


def test_path_generator_emits_all_negative_challenges(generated):
    paths, _ = generated
    negs = {p["negative_transition_id"] for p in paths["paths"] if p.get("negative_transition_id")}
    assert negs == set(CHALLENGE_BY_NT)


def test_generate_cases_builds_executable_negative_cases(generated):
    _, cases = generated
    by_nt = {c["negative_transition_id"]: c for c in cases["test_cases"] if c["type"] == "negative"}
    assert set(by_nt) == set(CHALLENGE_BY_NT)
    # BOLA read: attacker gọi lên giỏ victim
    view = by_nt["NT_VIEW_FOREIGN_BASKET"]["steps"][-1]
    assert view["actor"] == "attacker" and view["request"]["path_params"]["bid"] == "$var:victim.bid"
    assert view["expected"]["outcome"] == "REJECT"
    # [4] BOLA item-id: victim thêm item (capture), attacker PUT/DELETE theo item id đó
    mod = by_nt["NT_MODIFY_FOREIGN_ITEM"]
    assert mod["steps"][0]["actor"] == "victim" and mod["steps"][0]["extract"] == {"basket_item_id": "$.data.id"}
    assert mod["steps"][-1]["actor"] == "attacker"
    assert mod["steps"][-1]["request"]["path_params"]["item_id"] == "$var:basket_item_id"
    dele = by_nt["NT_DELETE_FOREIGN_ITEM"]["steps"][-1]
    assert dele["actor"] == "attacker" and dele["request"]["method"] == "DELETE"
    # [1] Payback hoàn chỉnh: bước PUT vi phạm + followup checkout (role impact)
    pay = by_nt["NT_NEGATIVE_QTY"]
    neg_step = next(s for s in pay["steps"] if s["kind"] == "negative_transition")
    assert neg_step["request"]["body"]["quantity"] <= 0
    checkout = pay["steps"][-1]
    assert checkout["role"] == "impact" and checkout["transition_id"] == "T_CHECKOUT"
    assert checkout["request"]["method"] == "POST" and checkout["request"]["path"].endswith("/checkout")
    # Admin: role=admin, kỳ vọng sanitized về customer
    admin = by_nt["NT_REGISTER_PRIVILEGED"]["steps"][-1]
    assert admin["request"]["body"]["role"] == "admin"
    assert admin["expected"]["assert_response"]["value"] == "customer"


# ---------------------------------------------------------------------------
# [4] Executor ánh xạ + thực thi  →  validator ra verdict (end-to-end offline)
# ---------------------------------------------------------------------------
def test_full_pipeline_detects_faults(generated):
    _, cases = generated
    env = ExternalEnvironment("http://juice.local", allow_dirty_target=True, routes_path=None,
                              http_transport=httpx.MockTransport(JuiceShopMock()))
    mapper = TransitionApiMapper(json.loads(MODEL.read_text(encoding="utf-8")))
    ex = ApiTestExecutor(env.transport(), env, mapper, profile=_profile_for_mock())
    results = {"results": [ex.run_case(c) for c in cases["test_cases"]], "schema_version": "1.0"}
    assert all(r["execution_status"] in ("COMPLETED", "PARTIAL") for r in results["results"]), \
        [r["errors"] for r in results["results"] if r["execution_status"] == "EXECUTION_ERROR"]
    doc = AssertionValidator(cases, results)
    out = doc.document(doc.validate_all(), {})
    named_faults = {f["challenge"] for f in out["summary"]["faults"] if f["challenge"]}
    assert named_faults == {"View Basket", "Payback Time", "Admin Registration"}
    assert out["summary"]["faults_detected"] == 6  # 3 challenge + 2 BOLA item-id + 1 checkout rỗng
    verdict = {r["negative_transition_id"]: r["verdict"] for r in out["results"] if r.get("negative_transition_id")}
    # [4] BOLA item-id là LỖI thật (dù không gắn challenge có tên); vector POST BasketId lạ là đối chứng được chặn ⇒ PASS
    assert verdict["NT_MODIFY_FOREIGN_ITEM"] == "FAIL" and verdict["NT_DELETE_FOREIGN_ITEM"] == "FAIL"
    # [3] checkout giỏ rỗng được chấp nhận ⇒ FAIL (finding logic)
    assert verdict["NT_CHECKOUT_EMPTY"] == "FAIL"
    # [5] ca đối chứng: vector POST foreign + thêm quá limit đều ĐƯỢC CHẶN đúng ⇒ PASS (không báo bừa)
    assert verdict["NT_ADD_FOREIGN_BASKET"] == "PASS" and verdict["NT_ADD_OVER_LIMIT"] == "PASS"
    # [1] Payback: witness quantity=-100 + followup checkout được chấp nhận (chuỗi hoàn tất), case vẫn FAIL do bước số-âm
    assert verdict["NT_NEGATIVE_QTY"] == "FAIL"
    pay = next(r for r in results["results"] if r["negative_transition_id"] == "NT_NEGATIVE_QTY")
    assert any(s.get("role") == "impact" and s["response"]["status_code"] == 200 for s in pay["steps"])
    neg = next(s for s in pay["steps"] if s["kind"] == "negative_transition")
    assert neg["request"]["body"]["quantity"] == -100


def test_no_secret_leak(generated):
    _, cases = generated
    env = ExternalEnvironment("http://juice.local", allow_dirty_target=True, routes_path=None,
                              http_transport=httpx.MockTransport(JuiceShopMock()))
    mapper = TransitionApiMapper(json.loads(MODEL.read_text(encoding="utf-8")))
    ex = ApiTestExecutor(env.transport(), env, mapper, profile=_profile_for_mock())
    dumped = json.dumps([ex.run_case(c) for c in cases["test_cases"]])
    assert "tok-" not in dumped and "Pwn-12345" not in dumped
