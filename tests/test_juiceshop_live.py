"""Kiểm thử tích hợp với OWASP Juice Shop THẬT (tùy chọn).

Bị bỏ qua nếu không đặt ``JUICE_SHOP_URL``. Chỉ dùng với Juice Shop chạy local, ví dụ::

    docker run -d --name juice-shop -p 127.0.0.1:3000:3000 bkimminich/juice-shop
    JUICE_SHOP_URL=http://127.0.0.1:3000 python -m pytest -q tests/test_juiceshop_live.py

Test không reset container (reset để ``scope: none``); mỗi test case tự đăng ký user mới nên chạy lặp lại được.
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api_test_executor import ApiTestExecutor, ExternalEnvironment, TransitionApiMapper  # noqa: E402
from target_profile import ResetSpec, load_profile  # noqa: E402

BASE_URL = os.environ.get("JUICE_SHOP_URL")
pytestmark = pytest.mark.skipif(not BASE_URL, reason="đặt JUICE_SHOP_URL để chạy với Juice Shop thật")

MODEL = {"transitions": [
    {"id": "T_ADD", "api": {"method": "POST", "path": "/api/BasketItems/"}},
    {"id": "T_VIEW_BASKET", "api": {"method": "GET", "path": "/rest/basket/{bid}"}},
], "negative_transitions": [{"id": "NT_FOREIGN_BASKET", "base_transition": "T_VIEW_BASKET"}]}

IDOR_CASE = {
    "test_case_id": "LIVE-IDOR", "source_path_id": "P1", "type": "negative", "readiness": "READY", "initial_data": {},
    "negative_transition_id": "NT_FOREIGN_BASKET",
    "steps": [
        {"step_no": 1, "role": "path", "kind": "transition", "transition_id": "T_ADD", "actor": "victim",
         "request": {"method": "POST", "path": "/api/BasketItems/", "path_params": {},
                     "body": {"ProductId": 1, "BasketId": "$var:victim.bid", "quantity": 2}},
         "extract": {"basket_item_id": "$.data.id"}},
        {"step_no": 2, "role": "negative", "kind": "negative_transition", "negative_transition_id": "NT_FOREIGN_BASKET",
         "actor": "attacker",
         "request": {"method": "GET", "path": "/rest/basket/{bid}", "path_params": {"bid": "$var:victim.bid"}, "body": {}}},
    ],
}


@pytest.fixture(scope="module")
def run():
    profile = dataclasses.replace(load_profile(ROOT / "targets" / "juiceshop.json"), reset=ResetSpec())
    env = ExternalEnvironment(BASE_URL, allow_dirty_target=True, routes_path=profile.routes_openapi_path)
    return ApiTestExecutor(env.transport(), env, TransitionApiMapper(MODEL), profile=profile).run_case(IDOR_CASE)


def test_profile_sessions_and_probes_work(run):
    assert run["execution_status"] == "COMPLETED", run["errors"]
    assert set(run["actors"]) == {"anon", "victim", "attacker"}
    assert run["initial_observed_state"].get("_unavailable") is None  # mọi probe của profile đều đọc được


def test_steps_run_as_their_actor_and_capture(run):
    step1, step2 = run["steps"]
    assert step1["actor"] == "victim" and step1["response"]["status_code"] == 200
    assert isinstance(step1["captured"]["basket_item_id"], int)
    assert step2["actor"] == "attacker"


def test_known_idor_is_observable(run):
    """Juice Shop (challenge "View Basket") cho attacker đọc giỏ của victim: executor phải ghi lại được bằng chứng."""
    body = run["steps"][1]["response"]["body"]["data"]
    assert run["steps"][1]["response"]["status_code"] == 200
    assert [p["BasketItem"]["quantity"] for p in body["Products"]] == [2]


def test_no_secret_in_result(run):
    dumped = json.dumps(run)
    assert "eyJ" not in dumped and "Victim-" not in dumped and "Attacker-" not in dumped
