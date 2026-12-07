# Thiết kế API Test Executor (Phần 6)

## 1. Vai trò
`api_test_executor.py` nằm giữa Test Data Generator (Phần 5) và Result Validator (Phần 7).
Nó **chỉ thực thi và ghi nhận**: gửi request thật tới backend BShop theo từng bước của test case, lưu HTTP status, response, lỗi kỹ thuật và trạng thái quan sát được sau mỗi bước.
Nó **không** so sánh expected với actual, **không** kết luận PASS/FAIL và **không** kết luận lỗ hổng. `COMPLETED` chỉ có nghĩa là mọi bước đã được gửi; nó không có nghĩa là test đạt.

## 2. Luồng xử lý
`test_cases.json` → `SuiteLoader` (kiểm tra schema) → `TransitionApiMapper` (transition → endpoint thật) → `ApiTestExecutor` → `test_execution_results.json`.

| Thành phần | Trách nhiệm |
|---|---|
| `SuiteLoader`, `validate_case` | Đọc file Phần 5, kiểm tra schema v1.0, tính sha256 nguồn. Test case lỗi cấu trúc bị SKIPPED (`INVALID_TEST_CASE`), không làm dừng cả suite. |
| `TransitionApiMapper` | Đối chiếu request của mỗi bước với `api` của transition trong `efsm_model.json` và với bảng route thật lấy từ `app.openapi()`. Không tự bịa endpoint. Negative transition dùng endpoint của `base_transition`. |
| `ExecutionContext` | Lưu response từng bước, giải `$ref:steps.N.response.<path>` (ví dụ `order.id` từ T04), ghi `captures`. Không dùng ID cố định. |
| `TestClientTransport` | FastAPI TestClient, `raise_server_exceptions=False` để 5xx là một response chứ không phải exception. |
| `HttpxTransport` | Chế độ HTTP ngoài (cấu hình riêng). Timeout/ lỗi kết nối → `TransportError`. |
| `InProcessEnvironment` | Đặt `ONLINE_SHOP_DATABASE_URL` trỏ tới file SQLite tạm trước khi import `app`, từ chối `online_shop.db` và DB không phải SQLite, gọi `reset_database()` trước và sau mỗi test case, áp fixture. |
| `ExternalEnvironment` | Chạy vào server đang chạy, không fixture. Chạy lệnh `reset` của profile (một lần cho suite hoặc trước mỗi case). Không có reset theo case thì bắt buộc `--allow-dirty-target` và ghi `isolation: NOT_GUARANTEED`. |
| `StateObserver` | Quan sát trạng thái qua các probe GET của target profile (không đọc DB trực tiếp). Mặc định là 4 API của BShop: `/api/cart`, `/api/products`, `/api/orders`, `/api/payments`. |
| `target_profile.py` | Phần phụ thuộc hệ thống đích: actor, probe, reset, redact (xem mục 8). |

## 3. Quy tắc xử lý kết quả
- Bước đã gửi có trạng thái `SENT` bất kể HTTP status. 4xx ở negative case là phản hồi nghiệp vụ, 5xx được ghi nhận như response; không dừng case vì status khác 2xx.
- Lỗi kỹ thuật (→ `EXECUTION_ERROR`): timeout, lỗi kết nối, exception transport, request không khớp EFSM/route, fixture thất bại, trạng thái ban đầu không khớp `initial_data` (`ENVIRONMENT_MISMATCH`).
- `PARTIAL`: có bước `NOT_SENT` (ví dụ `$ref` không giải được vì bước tạo đơn bị từ chối) hoặc không có bước nào.
- `SKIPPED`: readiness `BLOCKED`/không hỗ trợ, 49 path trong `unconverted_paths` (lý do `NO_FEASIBLE_DATA_FOUND`), test case không hợp lệ, hoặc cần fixture mà môi trường không áp được. Không gửi request nào.
- Mỗi bước có `expected_ref {test_case_id, step_no}` chỉ là con trỏ để Phần 7 tra expected trong `test_cases.json`; executor không đọc hay so sánh nội dung expected.
- Assertion probe (GET theo `assertions` của test case) chạy một lần cho mỗi URL, chỉ ghi lại phản hồi, không đánh giá.

## 4. Cô lập dữ liệu và bảo mật log
- Mỗi test case: reset → kiểm tra trạng thái ban đầu khớp `initial_data` → chạy → quan sát cuối → reset.
- `online_shop.db` không bao giờ được mở để ghi; `_assert_safe_database` ném `UnsafeEnvironmentError` nếu engine trỏ vào file này.
- Các trường `customer_name`, `phone`, `address` được che trong request/response/observed state (`<redacted len=N>`); giá trị thật không xuất hiện trong file kết quả.

## 5. Định dạng `test_execution_results.json`
`schema_version`, `executor`, `scope`, `source{test_cases, sha256, generator, schema_version}`, `environment`, `summary`, `results[]`.
Mỗi kết quả gồm: `test_case_id, path_id, path_key, test_type, readiness, negative_transition_id, skip_reason, steps[], errors[], isolation, initial_observed_state, assertion_probes[], final_observed_state, execution_status, duration_ms`.
Mỗi bước gồm: `step_no, role, kind, transition_id | negative_transition_id, expected_ref, mapped_from, request, response, captured, capture_missing, observed_state, observation_errors, duration_ms, error, execution_status`.

## 6. Chạy
```
python api_test_executor.py --test-cases test_cases.json --model efsm_model.json --output test_execution_results.json
```
Tùy chọn: `--mode {inprocess,external}`, `--db-path`, `--base-url`, `--target-profile`, `--allow-dirty-target`, `--timeout`, `--only`, `--limit`, `--no-observe`. Mã thoát 2 khi có `ExecutorError`.

## 7. Cách Phần 7 dùng kết quả
Với mỗi bước `SENT`, Result Validator tra expected qua `expected_ref`, so với `response.status_code`/`response.body` và `observed_state`; dùng `assertion_probes` cho các assertion trạng thái cuối; chỉ chấp nhận các case `COMPLETED` (hoặc xử lý riêng `PARTIAL`).

## 8. Target profile: chạy với hệ thống đích khác (ví dụ OWASP Juice Shop)
Lõi executor không gắn với BShop. Phần phụ thuộc hệ thống đích nằm trong một file profile JSON (`--target-profile`, ví dụ `targets/juiceshop.json`, đọc bằng `target_profile.py`). Không truyền profile thì dùng profile BShop tích hợp sẵn (`default_profile()`), hành vi và định dạng kết quả giữ nguyên như trước.

| Khóa | Ý nghĩa |
|---|---|
| `actors` | Các phiên người dùng độc lập (ví dụ `victim`, `attacker`). Mỗi test case tạo phiên mới: render `credentials` (biến có sẵn: `case_id`, `case_slug`, `nonce`), chạy lần lượt các bước `auth` (đăng ký, đăng nhập), kiểm tra `expect_status`, lấy biến bằng `extract` (JSONPath), rồi dựng `headers` (ví dụ `"Authorization": "Bearer {token}"`). Bước xác thực thất bại → `ACTOR_SETUP_FAILED`, case dừng trước khi gửi bước nào. |
| `default_actor` | Actor dùng cho các bước không ghi `actor`. |
| `probes` | Các probe GET để quan sát trạng thái: `actor`, `path`/`query` có template (`/rest/basket/{victim.bid}`), `select` (JSONPath), `many`, `optional` (lỗi thì ghi vào `_unavailable`, không thành lỗi của case). |
| `normalizer`, `initial_state_check` | `bshop` giữ cách chuẩn hóa và kiểm tra `initial_data` của BShop; `select`/`none` cho hệ thống khác. |
| `reset` | `scope` (`none` / `suite` / `case`), `command` (argv, không qua shell, ví dụ `docker restart juice-shop`), `ready_path` (chờ trả về mã < 500). `scope: case` cô lập đủ nên không cần `--allow-dirty-target`. |
| `redact_keys`, `routes_openapi_path`, `base_url` | Khóa cần che, đường dẫn OpenAPI để kiểm route (`null` nếu không có), URL mặc định cho `--base-url`. |

Phần bổ sung trong test case (không bắt buộc, file cũ vẫn chạy):
- `steps[].actor`: actor gửi bước đó. Header của actor được gửi kèm; trong kết quả chỉ ghi tên header, giá trị bị che.
- `steps[].extract`: `{biến: JSONPath}` lấy từ response của chính bước đó, ví dụ `{"basket_item_id": "$.data.id"}`. Không khớp thì ghi vào `capture_missing`, không phải lỗi.
- `steps[].request.headers`: header bổ sung.
- Tham chiếu `$var:<tên>` trong `path_params`/`body`/`query`/`headers`: biến đã bắt được hoặc biến của actor (`$var:victim.bid`). Chưa có biến → bước `NOT_SENT` (`UNRESOLVED_REF`).
- `assertions[].probe.actor` (hoặc `assertions[].actor`): chạy assertion probe bằng phiên của actor đó.

Kết quả của mỗi case có thêm `actors{tên: {variables (đã che), headers (chỉ tên), auth[]}}` và `isolation.actors = FRESH_SESSION_PER_CASE`; `environment.target_profile` mô tả profile đã dùng.

JSONPath hỗ trợ một tập con: `$`, `.key`, `['key']`, `[n]`, `[-n]`, `[*]`, `.*`, `[?(@.a.b <op> literal)]` với `== != > >= < <=`. Cú pháp khác bị từ chối ngay khi đọc profile.

Ví dụ chạy với Juice Shop local:
```
docker run -d --name juice-shop -p 3000:3000 bkimminich/juice-shop
python api_test_executor.py --mode external --target-profile targets/juiceshop.json --allow-dirty-target \
    --test-cases juiceshop/test_cases.json --model juiceshop/efsm_model.json --output juiceshop/test_execution_results.json
```
Kiểm thử: `tests/test_target_profile.py` (server giả lập kiểu Juice Shop qua `httpx.MockTransport`, không gọi mạng).
Kiểm thử với Juice Shop thật (tùy chọn): `JUICE_SHOP_URL=http://127.0.0.1:3000 python -m pytest -q tests/test_juiceshop_live.py`. Profile đã được kiểm trên Juice Shop 20.4.0-SNAPSHOT (2026-11-23): đăng ký 201, đăng nhập trả `authentication.{token,bid}`, các probe đều trả 200, `docker restart` xóa sạch dữ liệu. Juice Shop không có OpenAPI (`/openapi.json` trả về trang HTML với mã 200), nên `routes_openapi_path` phải để `null`. Tồn kho (`/api/Quantitys`) đổi sau mỗi lần khởi động, nên EFSM phải đọc tồn kho lúc chạy, không ghi cứng.
