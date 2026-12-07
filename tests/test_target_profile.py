"""Kiểm thử target profile và chế độ nhiều actor của API Test Executor.

Không gọi mạng: hệ thống đích là một server giả lập kiểu Juice Shop chạy qua ``httpx.MockTransport``
(đăng ký, đăng nhập JWT, giỏ hàng theo user, và cố ý có lỗi IDOR ở ``GET /rest/basket/{bid}``).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api_test_executor import (  # noqa: E402
    OBSERVE_PROBES,
    ApiTestExecutor,
    ExecutionContext,
    ExternalEnvironment,
    StateObserver,
    TransitionApiMapper,
    UnresolvedReference,
    UnsafeEnvironmentError,
    main,
)
from target_profile import (  # noqa: E402
    ActorSetupError,
    ProfileError,
    ResetError,
    ResetSpec,
    TemplateError,
    default_profile,
    jsonpath,
    jsonpath_one,
    load_profile,
    open_sessions,
    profile_from_data,
    render,
    run_reset,
)

JUICE_PROFILE = ROOT / "targets" / "juiceshop.json"


# ---------------------------------------------------------------------------
# Server giả lập kiểu Juice Shop
# ---------------------------------------------------------------------------
class FakeJuice:
    def __init__(self, *, login_status: int | None = None, ready_after: int = 0) -> None:
        self.users: dict[str, dict] = {}
        self.baskets: dict[int, list] = {}
        self.requests: list[httpx.Request] = []
        self.login_status = login_status
        self.ready_after = ready_after
        self.ready_calls = 0
        self._item_id = 100

    def _user(self, request: httpx.Request) -> dict | None:
        auth = request.headers.get("Authorization", "")
        for user in self.users.values():
            if auth == f"Bearer tok-{user['id']}":
                return user
        return None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        if path == "/rest/admin/application-version":
            self.ready_calls += 1
            return httpx.Response(503 if self.ready_calls <= self.ready_after else 200, json={"version": "fake"})
        if (method, path) == ("POST", "/api/Users/"):
            if body["email"] in self.users:
                return httpx.Response(400, json={"message": "email must be unique"})
            uid = len(self.users) + 1
            self.users[body["email"]] = {"id": uid, "password": body["password"], "bid": 10 + uid}
            self.baskets[10 + uid] = []
            return httpx.Response(201, json={"status": "success", "data": {"id": uid, "email": body["email"], "role": "customer"}})
        if (method, path) == ("POST", "/rest/user/login"):
            user = self.users.get(body.get("email"))
            if self.login_status or user is None or user["password"] != body.get("password"):
                return httpx.Response(self.login_status or 401, text="Invalid email or password.")
            return httpx.Response(200, json={"authentication": {"token": f"tok-{user['id']}", "bid": user["bid"],
                                                                "umail": body["email"]}})
        user = self._user(request)
        if user is None:
            return httpx.Response(401, json={"error": "Unauthorized"})
        if method == "GET" and path.startswith("/rest/basket/"):
            bid = int(path.rsplit("/", 1)[1])  # lỗi IDOR cố ý: không kiểm tra bid có thuộc user hay không
            return httpx.Response(200, json={"status": "success", "data": {"id": bid, "Products": self.baskets.get(bid, [])}})
        if (method, path) == ("POST", "/api/BasketItems/"):
            self._item_id += 1
            self.baskets[body["BasketId"]].append({"id": body["ProductId"], "BasketItem": {"id": self._item_id,
                                                                                           "quantity": body["quantity"]}})
            return httpx.Response(200, json={"status": "success", "data": {"id": self._item_id, **body}})
        if path == "/rest/wallet/balance":
            return httpx.Response(500, text="boom")
        return httpx.Response(404, json={"error": "not found"})


MODEL = {"transitions": [
    {"id": "T_ADD", "api": {"method": "POST", "path": "/api/BasketItems/"}},
    {"id": "T_VIEW_BASKET", "api": {"method": "GET", "path": "/rest/basket/{bid}"}},
], "negative_transitions": [
    {"id": "NT_FOREIGN_BASKET", "base_transition": "T_VIEW_BASKET"},
]}

PROFILE_DATA = {
    "schema_version": "1.0", "name": "fake-juice", "default_actor": "victim",
    "redact_keys": ["password", "passwordRepeat", "token"],
    "actors": {
        name: {"credentials": {"email": f"{name}-{{case_slug}}-{{nonce}}@juice-sh.op", "password": f"{name}-pw"},
               "auth": [
                   {"name": "register", "method": "POST", "path": "/api/Users/",
                    "body": {"email": "{email}", "password": "{password}", "passwordRepeat": "{password}"},
                    "expect_status": 201, "extract": {"user_id": "$.data.id"}},
                   {"name": "login", "method": "POST", "path": "/rest/user/login",
                    "body": {"email": "{email}", "password": "{password}"},
                    "extract": {"token": "$.authentication.token", "bid": "$.authentication.bid"}}],
               "headers": {"Authorization": "Bearer {token}"}}
        for name in ("victim", "attacker")},
    "probes": [
        {"name": "victim_basket", "actor": "victim", "path": "/rest/basket/{victim.bid}", "select": "$.data"},
        {"name": "victim_items", "actor": "victim", "path": "/rest/basket/{victim.bid}",
         "select": "$.data.Products[*].BasketItem.quantity", "many": True},
        {"name": "victim_wallet", "actor": "victim", "path": "/rest/wallet/balance", "select": "$.data", "optional": True},
    ],
}


def idor_case(case_id: str = "TC-IDOR-1") -> dict:
    return {
        "test_case_id": case_id, "source_path_id": "P1", "type": "negative", "readiness": "READY", "initial_data": {},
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
        "assertions": [{"id": "A1", "probe": {"method": "GET", "path": "/rest/basket/{bid}", "actor": "victim"},
                        "path_params": {"bid": "$var:victim.bid"}}],
    }


class NoopEnv:
    supports_fixture = False
    isolation = "NOT_GUARANTEED"

    def prepare(self): ...
    def cleanup(self): ...
    def describe(self): return {"mode": "fake", "isolation": self.isolation}


def make_executor(server: FakeJuice, profile_data: dict | None = None, **kw):
    env = ExternalEnvironment("http://juice.local", allow_dirty_target=True, routes_path=None,
                              http_transport=httpx.MockTransport(server))
    profile = profile_from_data(profile_data or PROFILE_DATA)
    return ApiTestExecutor(env.transport(), env, TransitionApiMapper(MODEL), profile=profile, **kw)


# ---------------------------------------------------------------------------
# JSONPath và template
# ---------------------------------------------------------------------------
class TestJsonPath:
    DOC = {"data": {"id": 7, "Products": [{"id": 1, "name": "Apple", "BasketItem": {"quantity": 2}},
                                          {"id": 6, "name": "Banana", "BasketItem": {"quantity": -5}}],
                    "x-y": True}}

    def test_basic_segments(self):
        assert jsonpath_one(self.DOC, "$.data.id") == 7
        assert jsonpath_one(self.DOC, "$.data.Products[1].name") == "Banana"
        assert jsonpath_one(self.DOC, "$.data.Products[-1].id") == 6
        assert jsonpath_one(self.DOC, "$['data']['x-y']") is True
        assert jsonpath(self.DOC, "$.data.Products[*].id") == [1, 6]
        assert jsonpath(self.DOC, "$.data.Products.*.id") == [1, 6]
        assert jsonpath_one(self.DOC, "$") is self.DOC

    def test_filters(self):
        assert jsonpath(self.DOC, "$.data.Products[?(@.BasketItem.quantity < 0)].name") == ["Banana"]
        assert jsonpath(self.DOC, "$.data.Products[?(@.name == 'Apple')].id") == [1]
        assert jsonpath(self.DOC, '$.data.Products[?(@.name != "Apple")].id') == [6]
        assert jsonpath(self.DOC, "$.data.Products[?(@.missing == 1)]") == []
        assert jsonpath(self.DOC, "$.data.Products[?(@.name > 3)]") == []  # so sánh khác kiểu: không khớp, không lỗi

    def test_bool_is_not_number_in_filter(self):
        assert jsonpath([{"v": True}, {"v": 1}], "$[?(@.v == 1)]") == [{"v": 1}]

    def test_one_requires_exactly_one(self):
        with pytest.raises(LookupError, match="khớp 0"):
            jsonpath_one(self.DOC, "$.data.nope")
        with pytest.raises(LookupError, match="khớp 2"):
            jsonpath_one(self.DOC, "$.data.Products[*].id")

    @pytest.mark.parametrize("expr", ["data.id", "$..id", "$.data[", "$[?(@.a ~ 1)]", "$[?(@.a == nope)]"])
    def test_unsupported_syntax_is_rejected(self, expr):
        with pytest.raises(ProfileError):
            jsonpath(self.DOC, expr)


class TestTemplate:
    def test_whole_placeholder_keeps_type(self):
        assert render("{victim.bid}", {"victim.bid": 12}) == 12
        assert render({"a": ["{n}", "id-{n}"]}, {"n": 3}) == {"a": [3, "id-3"]}
        assert render(5, {}) == 5

    def test_missing_variable(self):
        with pytest.raises(TemplateError, match="'x'"):
            render("/rest/basket/{x}", {})


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------
class TestProfile:
    def test_default_profile_is_previous_bshop_behaviour(self):
        p = default_profile()
        assert [(x.name, x.path) for x in p.probes] == list(OBSERVE_PROBES)
        assert p.normalizer == "bshop" and p.initial_state_check == "bshop" and not p.actors
        assert p.routes_openapi_path == "/openapi.json" and p.reset.scope == "none"

    def test_juiceshop_profile_loads(self):
        p = load_profile(JUICE_PROFILE)
        assert set(p.actors) == {"anon", "victim", "attacker"} and p.default_actor == "victim"
        assert p.actors["anon"].auth == [] and p.actors["anon"].headers == {}
        assert p.routes_openapi_path is None and p.initial_state_check == "none"
        assert p.reset.scope == "suite" and p.reset.command[:2] == ["docker", "restart"]
        assert {"password", "token"} <= set(p.redact_keys)
        assert all(probe.method == "GET" for probe in p.probes)

    @pytest.mark.parametrize("patch, message", [
        ({"schema_version": "2.0"}, "schema_version"),
        ({"default_actor": "ghost"}, "default_actor"),
        ({"probes": [{"name": "p", "path": "/x", "actor": "ghost"}]}, "actor 'ghost'"),
        ({"probes": [{"name": "p", "path": "/x", "method": "POST"}]}, "chỉ được dùng GET"),
        ({"probes": [{"name": "p", "path": "/x"}, {"name": "p", "path": "/y"}]}, "trùng"),
        ({"probes": [{"name": "p", "path": "/x", "select": "data"}]}, "JSONPath"),
        ({"reset": {"scope": "case"}}, "command hoặc ready_path"),
        ({"reset": {"scope": "case", "command": "docker restart x"}}, "argv"),
        ({"actors": {"bad name": {}}}, "tên actor"),
    ])
    def test_invalid_profiles_are_rejected(self, patch, message):
        with pytest.raises(ProfileError, match=message):
            profile_from_data({**PROFILE_DATA, **patch})

    def test_unreadable_profile(self, tmp_path):
        bad = tmp_path / "p.json"
        bad.write_text("{", encoding="utf-8")
        with pytest.raises(ProfileError, match="không đọc được"):
            load_profile(bad)


# ---------------------------------------------------------------------------
# Phiên actor
# ---------------------------------------------------------------------------
class TestSessions:
    def test_each_actor_registers_and_logs_in(self):
        server = FakeJuice()
        transport = make_executor(server).transport
        sessions = open_sessions(profile_from_data(PROFILE_DATA), transport, case_id="TC 01/x", nonce="n1")
        victim, attacker = sessions["victim"], sessions["attacker"]
        assert victim.variables["email"] == "victim-tc-01-x-n1@juice-sh.op"
        assert victim.headers == {"Authorization": f"Bearer tok-{victim.variables['user_id']}"}
        assert attacker.variables["bid"] != victim.variables["bid"]
        assert [e["step"] for e in victim.log] == ["register", "login"]

    def test_failed_login_raises(self):
        server = FakeJuice(login_status=401)
        with pytest.raises(ActorSetupError, match="victim/login: HTTP 401"):
            open_sessions(profile_from_data(PROFILE_DATA), make_executor(server).transport, case_id="c", nonce="n")

    def test_missing_extract_raises(self):
        data = json.loads(json.dumps(PROFILE_DATA))
        data["actors"]["victim"]["auth"][1]["extract"]["token"] = "$.authentication.jwt"
        with pytest.raises(ActorSetupError, match="'token'"):
            open_sessions(profile_from_data(data), make_executor(FakeJuice()).transport, case_id="c", nonce="n")


# ---------------------------------------------------------------------------
# Thực thi nhiều actor
# ---------------------------------------------------------------------------
class TestMultiActorExecution:
    def test_idor_case_runs_each_step_as_its_actor(self):
        server = FakeJuice()
        run = make_executor(server).run_case(idor_case())
        assert run["execution_status"] == "COMPLETED", run["errors"]
        victim_tok = f"Bearer tok-{server.users[run['actors']['victim']['variables']['email']]['id']}"
        attacker_tok = f"Bearer tok-{server.users[run['actors']['attacker']['variables']['email']]['id']}"
        sent = [r for r in server.requests if r.url.path in ("/api/BasketItems/",) or
                (r.url.path.startswith("/rest/basket/") and r.headers.get("Authorization") == attacker_tok)]
        assert sent[0].headers["Authorization"] == victim_tok
        assert sent[1].headers["Authorization"] == attacker_tok
        step1, step2 = run["steps"]
        assert step1["actor"] == "victim" and step2["actor"] == "attacker"
        victim_bid = server.users[run["actors"]["victim"]["variables"]["email"]]["bid"]
        assert step1["request"]["body"]["BasketId"] == victim_bid
        assert step1["captured"] == {"basket_item_id": 101} and step1["capture_missing"] == {}
        # bằng chứng IDOR được ghi lại nguyên vẹn để Result Validator kết luận
        assert step2["request"]["url"] == f"/rest/basket/{victim_bid}"
        assert step2["response"]["status_code"] == 200
        assert step2["response"]["body"]["data"]["Products"][0]["BasketItem"]["quantity"] == 2
        assert run["isolation"]["actors"] == "FRESH_SESSION_PER_CASE"
        assert run["isolation"]["initial_state_matches_test_case"] is None

    def test_observation_uses_actor_session_and_select(self):
        run = make_executor(FakeJuice()).run_case(idor_case())
        initial, final = run["initial_observed_state"], run["final_observed_state"]
        assert initial["victim_basket"]["Products"] == [] and initial["victim_items"] == []
        assert final["victim_items"] == [2]
        assert "victim_wallet" in final["_unavailable"] and "victim_wallet" not in final
        assert not any(e["kind"] == "OBSERVATION_FAILED" for e in run["errors"])

    def test_assertion_probe_runs_as_actor(self):
        run = make_executor(FakeJuice()).run_case(idor_case())
        [probe] = run["assertion_probes"]
        assert probe["actor"] == "victim" and probe["response"]["status_code"] == 200

    def test_secrets_never_reach_the_result(self):
        run = make_executor(FakeJuice()).run_case(idor_case())
        dumped = json.dumps(run)
        assert "tok-" not in dumped and "victim-pw" not in dumped and "attacker-pw" not in dumped
        assert run["actors"]["victim"]["variables"]["token"].startswith("<redacted")
        assert run["steps"][0]["request"]["headers"]["Authorization"].startswith("<redacted")
        assert run["actors"]["victim"]["headers"] == ["Authorization"]

    def test_every_case_gets_fresh_users(self):
        server = FakeJuice()
        ex = make_executor(server)
        first, second = ex.run_case(idor_case("A")), ex.run_case(idor_case("B"))
        assert first["execution_status"] == second["execution_status"] == "COMPLETED"
        assert first["actors"]["victim"]["variables"]["user_id"] != second["actors"]["victim"]["variables"]["user_id"]
        assert len(server.users) == 4

    def test_default_actor_applies_to_steps_without_actor(self):
        case = idor_case()
        del case["steps"][0]["actor"]
        run = make_executor(FakeJuice()).run_case(case)
        assert run["steps"][0]["actor"] == "victim" and run["execution_status"] == "COMPLETED"

    def test_actor_setup_failure_stops_case_before_any_step(self):
        server = FakeJuice(login_status=500)
        run = make_executor(server).run_case(idor_case())
        assert run["execution_status"] == "EXECUTION_ERROR" and run["steps"] == []
        assert run["errors"][0]["kind"] == "ACTOR_SETUP_FAILED"
        assert not any(r.url.path == "/api/BasketItems/" for r in server.requests)

    def test_unknown_actor_is_not_sent(self):
        case = idor_case()
        case["steps"][1]["actor"] = "admin"
        server = FakeJuice()
        run = make_executor(server).run_case(case)
        assert run["steps"][1]["execution_status"] == "ERROR"
        assert run["steps"][1]["error"]["kind"] == "UNKNOWN_ACTOR"
        assert run["execution_status"] == "EXECUTION_ERROR"

    def test_unresolved_var_is_not_sent(self):
        case = idor_case()
        case["steps"][1]["request"]["path_params"]["bid"] = "$var:basket_of_nobody"
        run = make_executor(FakeJuice()).run_case(case)
        assert run["steps"][1]["execution_status"] == "NOT_SENT"
        assert run["steps"][1]["error"]["kind"] == "UNRESOLVED_REF"

    def test_extract_miss_is_recorded_not_fatal(self):
        case = idor_case()
        case["steps"][0]["extract"] = {"x": "$.data.nope"}
        run = make_executor(FakeJuice()).run_case(case)
        assert run["execution_status"] == "COMPLETED" and "x" in run["steps"][0]["capture_missing"]

    def test_case_templates_in_step_request(self):
        case = idor_case()
        case["steps"][0]["request"]["body"]["marker"] = "u-{case_slug}-{nonce}"
        server = FakeJuice()
        run = make_executor(server).run_case(case)
        sent = next(r for r in server.requests if r.url.path == "/api/BasketItems/")
        marker = json.loads(sent.content)["marker"]
        assert marker.startswith("u-tc-idor-1-") and len(marker) > len("u-tc-idor-1-")

    def test_unknown_case_template_is_not_sent(self):
        case = idor_case()
        case["steps"][0]["request"]["body"]["x"] = "{no_such_var}"
        run = make_executor(FakeJuice()).run_case(case)
        assert run["steps"][0]["execution_status"] == "NOT_SENT"
        assert run["steps"][0]["error"]["kind"] == "UNRESOLVED_TEMPLATE"

    def test_extra_request_headers(self):
        case = idor_case()
        case["steps"][1]["request"]["headers"] = {"X-User-Email": "$var:victim.email"}
        server = FakeJuice()
        run = make_executor(server).run_case(case)
        last = [r for r in server.requests if r.headers.get("X-User-Email")]
        assert len(last) == 1 and last[0].headers["X-User-Email"] == run["actors"]["victim"]["variables"]["email"]

    @pytest.mark.parametrize("patch", [{"actor": 3}, {"extract": {"x": 1}}, {"extract": "$.a"}])
    def test_invalid_step_fields_are_skipped(self, patch):
        case = idor_case()
        case["steps"][0].update(patch)
        run = make_executor(FakeJuice()).run_case(case)
        assert run["execution_status"] == "SKIPPED" and run["skip_reason"]["code"] == "INVALID_TEST_CASE"


class TestExecutionContextVar:
    def test_var_reference(self):
        ctx = ExecutionContext()
        ctx.variables.update({"victim.bid": 4, "nothing": None})
        assert ctx.resolve({"b": "$var:victim.bid", "l": ["$var:victim.bid"]}) == {"b": 4, "l": [4]}
        with pytest.raises(UnresolvedReference, match="chưa có"):
            ctx.resolve("$var:attacker.bid")
        with pytest.raises(UnresolvedReference, match="null"):
            ctx.resolve("$var:nothing")


class TestBshopObserverUnchanged:
    def test_observer_without_profile_uses_bshop_probes(self):
        calls = []

        class T:
            def request(self, method, url, *, json_body=None, params=None):
                calls.append(url)
                return SimpleNamespace(status_code=200, body=[] if url != "/api/cart" else
                                       {"items": [], "total_quantity": 0, "total_amount": 0}, body_format="json", duration_ms=0)

        state, errors = StateObserver(T()).observe()
        assert calls == [p for _, p in OBSERVE_PROBES] and errors == []
        assert state["cart"]["items"] == [] and "_unavailable" not in state


# ---------------------------------------------------------------------------
# Reset và môi trường external
# ---------------------------------------------------------------------------
class TestReset:
    def test_command_then_wait_until_ready(self):
        server = FakeJuice(ready_after=2)
        transport = make_executor(server).transport
        ran = []
        info = run_reset(ResetSpec("case", ["docker", "restart", "juice-shop"], ready_path="/rest/admin/application-version"),
                         transport, runner=lambda cmd, **kw: ran.append(cmd) or SimpleNamespace(returncode=0, stderr=""),
                         sleep=lambda s: None)
        assert ran == [["docker", "restart", "juice-shop"]] and info["ready_attempts"] == 3

    def test_failed_command(self):
        with pytest.raises(ResetError, match="trả về 1"):
            run_reset(ResetSpec("case", ["x"]), None, runner=lambda cmd, **kw: SimpleNamespace(returncode=1, stderr="no such container"))

    def test_ready_timeout(self):
        server = FakeJuice(ready_after=10**6)
        clock = iter(range(0, 1000, 50))
        with pytest.raises(ResetError, match="chưa sẵn sàng"):
            run_reset(ResetSpec("case", [], ready_path="/rest/admin/application-version", ready_timeout=100),
                      make_executor(server).transport, sleep=lambda s: None, clock=lambda: next(clock))

    def test_case_reset_allows_external_without_dirty_flag(self):
        server = FakeJuice()
        reset = ResetSpec("case", [sys.executable, "-c", "pass"], ready_path="/rest/admin/application-version")
        env = ExternalEnvironment("http://juice.local", reset=reset, routes_path=None, http_transport=httpx.MockTransport(server))
        assert env.isolation == "RESET_BETWEEN_CASES" and env.routes() is None
        ex = ApiTestExecutor(env.transport(), env, TransitionApiMapper(MODEL), profile=profile_from_data(PROFILE_DATA))
        ex.run_case(idor_case("A"))
        ex.run_case(idor_case("B"))
        assert server.ready_calls == 2 and len(env.reset_log) == 2

    def test_suite_reset_runs_once_and_still_needs_flag(self):
        reset = ResetSpec("suite", [], ready_path="/rest/admin/application-version")
        with pytest.raises(UnsafeEnvironmentError):
            ExternalEnvironment("http://juice.local", reset=reset)
        server = FakeJuice()
        env = ExternalEnvironment("http://juice.local", allow_dirty_target=True, reset=reset, routes_path=None,
                                  http_transport=httpx.MockTransport(server))
        env.prepare()
        env.prepare()
        assert server.ready_calls == 1 and env.isolation == "NOT_GUARANTEED"

    def test_reset_failure_is_execution_error(self):
        server = FakeJuice(ready_after=10**6)
        reset = ResetSpec("case", [], ready_path="/rest/admin/application-version", ready_timeout=0)
        env = ExternalEnvironment("http://juice.local", reset=reset, routes_path=None, http_transport=httpx.MockTransport(server))
        run = ApiTestExecutor(env.transport(), env, TransitionApiMapper(MODEL), profile=profile_from_data(PROFILE_DATA)).run_case(idor_case())
        assert run["execution_status"] == "EXECUTION_ERROR" and "reset thất bại" in run["errors"][0]["message"]


class TestCli:
    def test_bad_profile_exits_2(self, tmp_path, capsys):
        cases = tmp_path / "cases.json"
        cases.write_text(json.dumps({"schema_version": "1.0", "test_cases": []}), encoding="utf-8")
        bad = tmp_path / "p.json"
        bad.write_text(json.dumps({"schema_version": "1.0"}), encoding="utf-8")
        assert main(["--test-cases", str(cases), "--target-profile", str(bad), "--mode", "external"]) == 2
        assert "name là bắt buộc" in capsys.readouterr().err

    def test_external_uses_profile_base_url(self, tmp_path, capsys):
        cases = tmp_path / "cases.json"
        cases.write_text(json.dumps({"schema_version": "1.0", "test_cases": []}), encoding="utf-8")
        data = {**PROFILE_DATA, "base_url": "http://127.0.0.1:9", "reset": {"scope": "none"}}
        prof = tmp_path / "p.json"
        prof.write_text(json.dumps(data), encoding="utf-8")
        (tmp_path / "efsm_model.json").write_text(json.dumps(MODEL), encoding="utf-8")
        out = tmp_path / "out.json"
        assert main(["--test-cases", str(cases), "--target-profile", str(prof), "--mode", "external",
                     "--allow-dirty-target", "--output", str(out)]) == 0
        result = json.loads(out.read_text(encoding="utf-8"))
        assert result["environment"]["base_url"] == "http://127.0.0.1:9"
        assert result["environment"]["target_profile"]["name"] == "fake-juice"
