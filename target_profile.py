"""Target profile: phần phụ thuộc hệ thống đích của API Test Executor.

Executor (``api_test_executor.py``) là lõi chung: đọc test case, gửi request, ghi nhận. Những gì khác nhau giữa các
hệ thống đích được mô tả bằng một file profile JSON (ví dụ ``targets/juiceshop.json``):

* **actors**: các phiên người dùng độc lập (attacker, victim, ...). Mỗi test case tạo phiên mới: chạy các bước xác thực
  (đăng ký, đăng nhập), lấy biến từ response bằng JSONPath (``token``, ``bid``, ``user_id``) và dựng header (JWT).
* **probes**: các request GET để quan sát trạng thái sau mỗi bước, có thể gắn actor và lọc bằng JSONPath.
* **reset**: lệnh đưa hệ thống đích về trạng thái sạch (ví dụ ``docker restart``) và URL chờ sẵn sàng.
* **redact_keys**, **routes_openapi_path**, **initial_state_check**, **normalizer**.

Không có profile thì executor dùng ``default_profile()``: đúng hành vi cũ với BShop (4 probe, không actor).

Module này không phụ thuộc ``api_test_executor`` (tránh import vòng); transport chỉ cần có phương thức
``request(method, url, *, json_body=None, params=None, headers=None)``.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

PROFILE_SCHEMA_MAJOR = "1"
DEFAULT_REDACT_KEYS = ("customer_name", "phone", "address")
BSHOP_PROBES = (("cart", "/api/cart"), ("products", "/api/products"), ("orders", "/api/orders"),
                ("payments", "/api/payments"))

__all__ = [
    "ProfileError", "TemplateError", "ActorSetupError", "ResetError",
    "AuthStep", "ActorSpec", "ProbeSpec", "ResetSpec", "TargetProfile", "ActorSession",
    "jsonpath", "jsonpath_one", "render", "case_slug", "load_profile", "default_profile", "open_sessions", "run_reset",
]


class ProfileError(ValueError):
    """File profile không hợp lệ."""


class TemplateError(LookupError):
    """Template tham chiếu tới biến chưa có."""


class ActorSetupError(RuntimeError):
    """Không tạo được phiên cho một actor (đăng ký/đăng nhập thất bại, không lấy được token...)."""


class ResetError(RuntimeError):
    """Lệnh reset thất bại hoặc hệ thống đích không sẵn sàng lại trong thời gian cho phép."""


# ---------------------------------------------------------------------------
# JSONPath (tập con)
# ---------------------------------------------------------------------------
# Hỗ trợ: $  .name  ['name']  [n]  [-n]  [*]  .*  [?(@.a.b <op> literal)]  với op: == != > >= < <=
_SEGMENT = re.compile(r"""
    \.\*
  | \[\*\]
  | \.(?P<name>[A-Za-z_][\w\-]*)
  | \[(?P<idx>-?\d+)\]
  | \[(?P<quoted>'[^']*'|"[^"]*")\]
  | \[\?\(\s*@(?P<fpath>(?:\.[A-Za-z_][\w\-]*)+)\s*(?P<op>==|!=|>=|<=|>|<)\s*(?P<lit>[^)]*?)\s*\)\]
""", re.VERBOSE)
_MISSING = object()


def _parse_literal(text: str) -> Any:
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1]
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProfileError(f"literal JSONPath không hợp lệ: {text!r}") from exc


def _compile(expr: str) -> list[tuple[str, Any]]:
    if not isinstance(expr, str) or not expr.startswith("$"):
        raise ProfileError(f"JSONPath phải bắt đầu bằng '$': {expr!r}")
    segments: list[tuple[str, Any]] = []
    pos = 1
    while pos < len(expr):
        m = _SEGMENT.match(expr, pos)
        if not m:
            raise ProfileError(f"JSONPath không hỗ trợ tại vị trí {pos}: {expr!r}")
        if m.group("name") is not None:
            segments.append(("key", m.group("name")))
        elif m.group("quoted") is not None:
            segments.append(("key", m.group("quoted")[1:-1]))
        elif m.group("idx") is not None:
            segments.append(("idx", int(m.group("idx"))))
        elif m.group("fpath") is not None:
            segments.append(("filter", (m.group("fpath")[1:].split("."), m.group("op"), _parse_literal(m.group("lit")))))
        else:
            segments.append(("wild", None))
        pos = m.end()
    return segments


def _children(node: Any) -> list[Any]:
    if isinstance(node, list):
        return list(node)
    if isinstance(node, dict):
        return list(node.values())
    return []


def _get_path(node: Any, keys: Sequence[str]) -> Any:
    for k in keys:
        if not isinstance(node, dict) or k not in node:
            return _MISSING
        node = node[k]
    return node


_OPS: dict[str, Callable[[Any, Any], bool]] = {
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b, ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
}


def _matches(child: Any, fpath: Sequence[str], op: str, lit: Any) -> bool:
    value = _get_path(child, fpath)
    if value is _MISSING:
        return False
    if isinstance(value, bool) != isinstance(lit, bool):
        return op == "!="
    try:
        return _OPS[op](value, lit)
    except TypeError:
        return False


def jsonpath(doc: Any, expr: str) -> list[Any]:
    """Mọi giá trị khớp ``expr`` trong ``doc`` (danh sách rỗng nếu không khớp)."""
    nodes = [doc]
    for kind, arg in _compile(expr):
        out: list[Any] = []
        for node in nodes:
            if kind == "key":
                if isinstance(node, dict) and arg in node:
                    out.append(node[arg])
            elif kind == "idx":
                if isinstance(node, list) and -len(node) <= arg < len(node):
                    out.append(node[arg])
            elif kind == "wild":
                out.extend(_children(node))
            else:
                fpath, op, lit = arg
                out.extend(c for c in _children(node) if _matches(c, fpath, op, lit))
        nodes = out
    return nodes


def jsonpath_one(doc: Any, expr: str) -> Any:
    """Đúng một giá trị khớp ``expr``; ``LookupError`` nếu không khớp hoặc khớp nhiều giá trị."""
    found = jsonpath(doc, expr)
    if len(found) != 1:
        raise LookupError(f"{expr}: khớp {len(found)} giá trị, cần đúng 1")
    return found[0]


# ---------------------------------------------------------------------------
# Template
# ---------------------------------------------------------------------------
_PLACEHOLDER = re.compile(r"\{([A-Za-z_]\w*(?:\.\w+)*)\}")


def _lookup_var(variables: Mapping[str, Any], name: str) -> Any:
    if name not in variables:
        raise TemplateError(f"biến '{name}' chưa có")
    return variables[name]


def render(value: Any, variables: Mapping[str, Any]) -> Any:
    """Thay ``{tên}`` bằng biến. Chuỗi chỉ gồm một placeholder giữ nguyên kiểu (số vẫn là số)."""
    if isinstance(value, str):
        whole = _PLACEHOLDER.fullmatch(value)
        if whole:
            return _lookup_var(variables, whole.group(1))
        return _PLACEHOLDER.sub(lambda m: str(_lookup_var(variables, m.group(1))), value)
    if isinstance(value, dict):
        return {k: render(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, variables) for v in value]
    return value


def case_slug(case_id: Any) -> str:
    """``test_case_id`` dạng an toàn cho email/tên đăng nhập (chữ thường, số, gạch ngang)."""
    return re.sub(r"[^a-z0-9]+", "-", str(case_id or "case").lower()).strip("-") or "case"


# ---------------------------------------------------------------------------
# Mô hình profile
# ---------------------------------------------------------------------------
@dataclass
class AuthStep:
    name: str
    method: str
    path: str
    body: Any = None
    expect_status: tuple[int, ...] = (200,)
    extract: dict[str, str] = field(default_factory=dict)


@dataclass
class ActorSpec:
    name: str
    credentials: dict[str, Any] = field(default_factory=dict)
    auth: list[AuthStep] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class ProbeSpec:
    name: str
    path: str
    method: str = "GET"
    actor: str | None = None
    query: dict[str, Any] = field(default_factory=dict)
    select: str | None = None
    many: bool = False
    optional: bool = False


@dataclass
class ResetSpec:
    scope: str = "none"                      # none | suite | case
    command: list[str] = field(default_factory=list)
    command_timeout: float = 120.0
    ready_path: str | None = None
    ready_timeout: float = 120.0
    ready_interval: float = 1.0


@dataclass
class TargetProfile:
    name: str
    description: str = ""
    base_url: str | None = None
    actors: dict[str, ActorSpec] = field(default_factory=dict)
    default_actor: str | None = None
    probes: list[ProbeSpec] = field(default_factory=list)
    normalizer: str = "select"               # bshop | select
    initial_state_check: str = "none"        # bshop | none
    redact_keys: tuple[str, ...] = DEFAULT_REDACT_KEYS
    routes_openapi_path: str | None = None
    reset: ResetSpec = field(default_factory=ResetSpec)
    source: str | None = None

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "source": self.source, "actors": sorted(self.actors),
                "default_actor": self.default_actor, "probes": [p.name for p in self.probes],
                "reset_scope": self.reset.scope}


def default_profile() -> TargetProfile:
    """Profile BShop tích hợp sẵn: giữ nguyên hành vi của executor trước khi có profile."""
    return TargetProfile(
        name="bshop", description="BShop FastAPI (một giỏ dùng chung, không xác thực)",
        probes=[ProbeSpec(name=n, path=p) for n, p in BSHOP_PROBES], normalizer="bshop", initial_state_check="bshop",
        redact_keys=DEFAULT_REDACT_KEYS, routes_openapi_path="/openapi.json", source="<built-in>")


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ProfileError(message)


def _str_map(value: Any, where: str) -> dict[str, str]:
    _require(isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()),
             f"{where} phải là đối tượng {{tên: chuỗi}}")
    return dict(value)


def _parse_auth_step(raw: Any, where: str) -> AuthStep:
    _require(isinstance(raw, dict), f"{where} phải là đối tượng")
    for k in ("name", "method", "path"):
        _require(isinstance(raw.get(k), str) and raw[k], f"{where}.{k} là bắt buộc")
    expect = raw.get("expect_status", [200])
    expect = [expect] if isinstance(expect, int) else expect
    _require(isinstance(expect, list) and expect and all(isinstance(c, int) and not isinstance(c, bool) for c in expect),
             f"{where}.expect_status phải là số hoặc danh sách số")
    extract = _str_map(raw.get("extract", {}), f"{where}.extract")
    for expr in extract.values():
        _compile(expr)
    return AuthStep(raw["name"], raw["method"].upper(), raw["path"], raw.get("body"), tuple(expect), extract)


def _parse_actor(name: str, raw: Any) -> ActorSpec:
    where = f"actors.{name}"
    _require(re.fullmatch(r"[A-Za-z_]\w*", name) is not None, f"tên actor không hợp lệ: {name!r}")
    _require(isinstance(raw, dict), f"{where} phải là đối tượng")
    creds = raw.get("credentials", {})
    _require(isinstance(creds, dict), f"{where}.credentials phải là đối tượng")
    auth = raw.get("auth", [])
    _require(isinstance(auth, list), f"{where}.auth phải là danh sách")
    return ActorSpec(name, dict(creds), [_parse_auth_step(s, f"{where}.auth[{i}]") for i, s in enumerate(auth)],
                     _str_map(raw.get("headers", {}), f"{where}.headers"))


def _parse_probe(raw: Any, index: int, actors: Mapping[str, ActorSpec]) -> ProbeSpec:
    where = f"probes[{index}]"
    _require(isinstance(raw, dict), f"{where} phải là đối tượng")
    for k in ("name", "path"):
        _require(isinstance(raw.get(k), str) and raw[k], f"{where}.{k} là bắt buộc")
    _require(raw.get("method", "GET").upper() == "GET", f"{where}: probe chỉ được dùng GET (không làm đổi trạng thái)")
    actor = raw.get("actor")
    _require(actor is None or actor in actors, f"{where}.actor '{actor}' không có trong actors")
    if raw.get("select") is not None:
        _compile(raw["select"])
    query = raw.get("query", {})
    _require(isinstance(query, dict), f"{where}.query phải là đối tượng")
    return ProbeSpec(raw["name"], raw["path"], "GET", actor, dict(query), raw.get("select"),
                     bool(raw.get("many", False)), bool(raw.get("optional", False)))


def _parse_reset(raw: Any) -> ResetSpec:
    if raw is None:
        return ResetSpec()
    _require(isinstance(raw, dict), "reset phải là đối tượng")
    scope = raw.get("scope", "none")
    _require(scope in ("none", "suite", "case"), "reset.scope phải là none | suite | case")
    command = raw.get("command", [])
    _require(isinstance(command, list) and all(isinstance(c, str) for c in command),
             "reset.command phải là danh sách chuỗi (argv, không qua shell)")
    _require(scope == "none" or command or raw.get("ready_path"), "reset.scope khác none cần command hoặc ready_path")
    return ResetSpec(scope, list(command), float(raw.get("command_timeout", 120)), raw.get("ready_path"),
                     float(raw.get("ready_timeout", 120)), float(raw.get("ready_interval", 1)))


def profile_from_data(data: Any, source: str = "<memory>") -> TargetProfile:
    _require(isinstance(data, dict), "profile phải là đối tượng JSON")
    version = str(data.get("schema_version", ""))
    _require(version.split(".")[0] == PROFILE_SCHEMA_MAJOR, f"schema_version '{version}' chưa được hỗ trợ")
    _require(isinstance(data.get("name"), str) and data["name"], "name là bắt buộc")
    raw_actors = data.get("actors", {})
    _require(isinstance(raw_actors, dict), "actors phải là đối tượng {tên: actor}")
    actors = {n: _parse_actor(n, a) for n, a in raw_actors.items()}
    default_actor = data.get("default_actor")
    _require(default_actor is None or default_actor in actors, f"default_actor '{default_actor}' không có trong actors")
    raw_probes = data.get("probes", [])
    _require(isinstance(raw_probes, list), "probes phải là danh sách")
    probes = [_parse_probe(p, i, actors) for i, p in enumerate(raw_probes)]
    names = [p.name for p in probes]
    _require(len(names) == len(set(names)), "tên probe bị trùng")
    normalizer = data.get("normalizer", "select")
    _require(normalizer in ("bshop", "select"), "normalizer phải là bshop | select")
    check = data.get("initial_state_check", "none")
    _require(check in ("bshop", "none"), "initial_state_check phải là bshop | none")
    redact_keys = data.get("redact_keys", list(DEFAULT_REDACT_KEYS))
    _require(isinstance(redact_keys, list) and all(isinstance(k, str) for k in redact_keys), "redact_keys phải là danh sách chuỗi")
    return TargetProfile(
        name=data["name"], description=str(data.get("description", "")), base_url=data.get("base_url"),
        actors=actors, default_actor=default_actor, probes=probes, normalizer=normalizer, initial_state_check=check,
        redact_keys=tuple(redact_keys), routes_openapi_path=data.get("routes_openapi_path"),
        reset=_parse_reset(data.get("reset")), source=source)


def load_profile(path: str | Path) -> TargetProfile:
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProfileError(f"không đọc được profile {p}: {exc}") from exc
    return profile_from_data(data, str(p))


# ---------------------------------------------------------------------------
# Phiên actor
# ---------------------------------------------------------------------------
@dataclass
class ActorSession:
    name: str
    variables: dict[str, Any]
    headers: dict[str, str]
    log: list[dict[str, Any]]


def open_sessions(profile: TargetProfile, transport: Any, *, case_id: Any, nonce: str) -> dict[str, ActorSession]:
    """Tạo phiên mới cho mọi actor (theo thứ tự khai báo). Ném ``ActorSetupError`` nếu một bước xác thực thất bại.

    Biến có sẵn trong template: ``case_id``, ``case_slug``, ``nonce``, ``actor`` và biến của các actor đã tạo trước
    (``<actor>.<biến>``), cùng với ``credentials`` của chính actor.
    """
    sessions: dict[str, ActorSession] = {}
    shared: dict[str, Any] = {"case_id": case_id, "case_slug": case_slug(case_id), "nonce": nonce}
    for spec in profile.actors.values():
        variables: dict[str, Any] = {**shared, "actor": spec.name}
        try:
            variables.update(render(spec.credentials, variables))
        except TemplateError as exc:
            raise ActorSetupError(f"{spec.name}: credentials: {exc}") from exc
        log: list[dict[str, Any]] = []
        for step in spec.auth:
            where = f"{spec.name}/{step.name}"
            try:
                path, body = render(step.path, variables), render(step.body, variables)
            except TemplateError as exc:
                raise ActorSetupError(f"{where}: {exc}") from exc
            try:
                res = transport.request(step.method, path, json_body=body)
            except Exception as exc:  # noqa: BLE001 - lỗi kết nối cũng là lỗi tạo phiên
                raise ActorSetupError(f"{where}: {type(exc).__name__}: {exc}") from exc
            log.append({"step": step.name, "method": step.method, "path": path, "status_code": res.status_code})
            if res.status_code not in step.expect_status:
                raise ActorSetupError(f"{where}: HTTP {res.status_code}, cần {list(step.expect_status)}")
            for var, expr in step.extract.items():
                try:
                    variables[var] = jsonpath_one(res.body, expr)
                except LookupError as exc:
                    raise ActorSetupError(f"{where}: không lấy được '{var}': {exc}") from exc
        try:
            headers = {h: str(render(v, variables)) for h, v in spec.headers.items()}
        except TemplateError as exc:
            raise ActorSetupError(f"{spec.name}: headers: {exc}") from exc
        own = {k: v for k, v in variables.items() if k not in shared and k != "actor"}
        sessions[spec.name] = ActorSession(spec.name, own, headers, log)
        shared.update({f"{spec.name}.{k}": v for k, v in own.items()})
    return sessions


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------
def run_reset(spec: ResetSpec, transport: Any, *, runner: Callable[..., Any] = subprocess.run,
              sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Chạy lệnh reset (argv, không qua shell) rồi chờ ``ready_path`` trả về mã < 500."""
    info: dict[str, Any] = {"command": list(spec.command)}
    if spec.command:
        try:
            done = runner(spec.command, capture_output=True, text=True, timeout=spec.command_timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ResetError(f"lệnh reset lỗi: {type(exc).__name__}: {exc}") from exc
        info["returncode"] = done.returncode
        if done.returncode != 0:
            raise ResetError(f"lệnh reset trả về {done.returncode}: {(done.stderr or '').strip()[:300]}")
    if spec.ready_path:
        deadline = clock() + spec.ready_timeout
        attempts, last = 0, "chưa thử"
        while True:
            attempts += 1
            try:
                res = transport.request("GET", spec.ready_path)
                if res.status_code < 500:
                    info.update(ready_attempts=attempts, ready_status=res.status_code)
                    return info
                last = f"HTTP {res.status_code}"
            except Exception as exc:  # noqa: BLE001 - server đang khởi động
                last = f"{type(exc).__name__}"
            if clock() >= deadline:
                raise ResetError(f"{spec.ready_path} chưa sẵn sàng sau {spec.ready_timeout}s ({last})")
            sleep(spec.ready_interval)
    return info
