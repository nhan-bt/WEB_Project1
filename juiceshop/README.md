# Áp dụng công cụ cho OWASP Juice Shop

Thư mục này chứa mô hình và test case để chạy bộ công cụ (vốn xây cho BShop) lên **OWASP Juice Shop**, nhằm phát hiện lỗi **logic nghiệp vụ và kiểm soát truy cập**. Không nhắm vào XSS/SQLi — những lỗi đó dùng công cụ khác (ZAP/Burp).

## Nguyên tắc
Mô hình (`efsm_model.json`) và luật (`security_rules.json`) đặc tả **hành vi ĐÚNG** của một cửa hàng an toàn, **không** mô tả hành vi hiện có của Juice Shop. Chênh lệch giữa hành vi mong đợi và hành vi thật chính là lỗ hổng. (Khác với BShop, nơi luật phản ánh code đang chạy.)

`GET /api/Challenges` của Juice Shop chỉ dùng làm **ground truth để chấm điểm** (recall/precision) sau khi chạy, **không** dùng làm oracle khi phát hiện lỗi.

> **Giai đoạn 3 (mở rộng phạm vi lỗi)**: xem `juiceshop/STAGE_3_COMPLETION_REPORT.md`. Hiện có 11 negative transition (2 nhóm LIMITS_AUTHORIZATION / STATE_RESOURCE_LIFECYCLE), 37 test case tự sinh → 8 FAIL (có bằng chứng tiền/hậu điều kiện) + 3 đối chứng PASS; property-level TP=3/TN=0/FP=0/FN=0 (Manipulate Basket = UNKNOWN, loại khỏi mẫu số). Bảng dưới là tóm tắt rút gọn.

## Phạm vi hiện tại (test case tự sinh; negative transition → quan sát 20.4.0-SNAPSHOT)
| Negative | Challenge | Quy tắc | Kỳ vọng | Quan sát | Verdict |
|---|---|---|---|---|---|
| `NT_VIEW_FOREIGN_BASKET` | View Basket | JSR-BASKET-OWN-01 | attacker đọc giỏ victim → 401/403 | 200, trả giỏ victim | **FAIL (lỗi)** |
| `NT_REGISTER_PRIVILEGED` | Admin Registration | JSR-ROLE-01 | role bị ép customer | role = admin | **FAIL (lỗi)** |
| `NT_NEGATIVE_QTY` (+ checkout) | Payback Time | JSR-QTY-01 | PUT số lượng âm → 400/422 | 200, quantity −100 → checkout đặt đơn tổng-âm | **FAIL (lỗi)** |
| `NT_ADD_FOREIGN_BASKET` | Manipulate Basket | JSR-BASKET-OWN-01 | attacker POST BasketId victim → 401/403 | 401 (chặn) | PASS (đối chứng) |
| `NT_MODIFY_FOREIGN_ITEM` | — (BOLA độc lập) | JSR-BASKET-OWN-01 | attacker PUT item victim → 401/403 | 200, sửa được | **FAIL (lỗi)** |
| `NT_DELETE_FOREIGN_ITEM` | — (BOLA độc lập) | JSR-BASKET-OWN-01 | attacker DELETE item victim → 401/403 | 200, xóa được | **FAIL (lỗi)** |
| `NT_CHECKOUT_EMPTY` | — (logic, [3]) | JSR-CHECKOUT-01 | checkout giỏ rỗng → 400/422 | 200, đặt được đơn rỗng | **FAIL (lỗi)** |
| `NT_ADD_OVER_LIMIT` | — (đối chứng, [5]) | JSR-QTY-02 | thêm quá limit_per_user → 400/422 | 400 (chặn) | PASS (đối chứng) |

6 lỗi phát hiện (3 challenge có tên: View Basket, Payback Time, Admin Registration + 2 BOLA item-id + 1 checkout rỗng, đều không gắn challenge); 2 ca đối chứng (Manipulate Basket POST, thêm quá limit) đúng là được chặn → PASS. Đo trên 4 challenge có tên: recall/precision/F1 = **1.00** cả theo nhãn thuộc tính lẫn theo cờ `solved` của `/api/Challenges` (Payback Time đã hoàn tất chuỗi checkout nên cờ `solved` khớp).

**Lưu ý phương pháp**: BOLA sửa/xóa dòng giỏ người khác (PUT/DELETE theo item id) là lỗi THẬT nhưng không tương ứng challenge có tên nào (cờ `/api/Challenges` không bật) — công cụ vẫn báo là lỗi (`fault_detected`) nhưng để `juice_shop_challenge=null` nên không chấm vào recall/precision theo challenge. Đây là ví dụ công cụ EFSM tìm ra lỗi NGOÀI danh mục challenge.

## File
- `efsm_model.json`: EFSM đặc tả hành vi đúng (states ANON → AUTHENTICATED → BASKET_NONEMPTY; transitions đăng ký/đăng nhập/giỏ; `negative_transitions` là các vi phạm cần thử; invariants).
- `security_rules.json`: Business Security Rules mong đợi (quyền sở hữu giỏ, số lượng dương, role do server gán).
- `api_test_mapping.json`: ánh xạ transition ↔ endpoint thật + probe (truy vết, cho người đọc).
- `data_mapping.json`: mapping cho `generate_cases.py` — cách hiện thực mỗi transition thành HTTP request (body/path_params/capture, vai actor). Khác schema BShop của `test_data_generator.py`.
- `generate_cases.py`: **tự sinh** `test_cases.json` từ `test_paths.json` + model, tái dùng Guard Evaluator + bộ giải guard của `test_data_generator`.
- `test_paths.json`: đường kiểm thử do `test_path_generator.py` sinh.
- `test_cases.json`: test case **tự sinh** (không còn viết tay), truy vết tới transition/negative-transition + quy tắc. Chạy bằng executor (actor, `extract`, `$var:`, template `{case_slug}`/`{nonce}`).
- `test_execution_results.json` / `test_validation_results.json` / `challenge_comparison.json`: kết quả executor / verdict / đối chiếu (JWT và mật khẩu đã che).

Quy trình **tự động hóa EFSM** (xem `tests/test_juiceshop_pipeline.py` chạy toàn bộ offline, không cần Docker):
`guard_evaluator` kiểm chứng model → `test_path_generator` sinh đường → `generate_cases.py` sinh dữ liệu/test case → `api_test_executor` ánh xạ + thực thi → `assertion_validator` ra verdict → `compare_challenges` đo recall/precision. `test_path_generator.py` dùng trực tiếp; `test_data_generator.py` được tái dùng ở **bộ giải guard** (chọn `quantity` hợp lệ/vi phạm), không dùng phần mô phỏng trạng thái gắn-BShop (`catalog`, `cart`, `stock`).

## Chạy
```bash
# 1. Juice Shop local (chỉ chạy với instance của mình, không chạy instance public của người khác)
docker run -d --name juice-shop -p 127.0.0.1:3000:3000 bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809

# 2. Kiểm chứng Guard Evaluator trên model (nạp strict + đánh giá guard)
python guard_evaluator.py juiceshop/efsm_model.json

# 3. Tự sinh đường kiểm thử (test_path_generator dùng trực tiếp)
python test_path_generator.py --model juiceshop/efsm_model.json --strategy both --max-depth 6 \
    --max-paths 100 --include-negative --output juiceshop/test_paths.json \
    --coverage-output juiceshop/test_path_coverage.json

# 4. Tự sinh test case (tái dùng bộ giải guard cho dữ liệu)
python juiceshop/generate_cases.py --paths juiceshop/test_paths.json --model juiceshop/efsm_model.json \
    --mapping juiceshop/data_mapping.json --output juiceshop/test_cases.json

# 5. Ánh xạ + thực thi API (executor theo target profile; mỗi test case tự đăng ký victim+attacker)
python api_test_executor.py --mode external --target-profile targets/juiceshop.json --allow-dirty-target \
    --test-cases juiceshop/test_cases.json --model juiceshop/efsm_model.json \
    --output juiceshop/test_execution_results.json
```
Executor **chỉ ghi nhận** request/response/trạng thái, không kết luận PASS/FAIL.

```bash
# 6. Ra verdict PASS/FAIL tự động (đọc steps[].expected vs response đã ghi; thuần JSON, không mạng)
python assertion_validator.py --test-cases juiceshop/test_cases.json \
    --execution-results juiceshop/test_execution_results.json --output juiceshop/test_validation_results.json

# 7. Đối chiếu ground truth, đo recall/precision (challenges-url chỉ đọc, không khai thác)
python juiceshop/compare_challenges.py --validation juiceshop/test_validation_results.json \
    --ground-truth juiceshop/ground_truth.json --challenges-url http://127.0.0.1:3000 \
    --output juiceshop/challenge_comparison.json
```

### Validator (`assertion_validator.py`)
Vì `result_validator.py` của BShop suy ra oracle từ shadow-state EFSM (tồn kho/giỏ/đơn, INV-01..12) nên gắn chặt BShop. `assertion_validator.py` là Result Validator tổng quát: đọc **oracle tự mô tả** trong `steps[].expected` (`outcome` ∈ REJECT / ACCEPT_BUT_SANITIZED / ACCEPT; `http_status`; `assert_response` JSONPath) và ra PASS / FAIL / SKIPPED / INCONCLUSIVE, cùng định dạng `test_validation_results.json`. Với test bảo mật âm: **FAIL = vi phạm thuộc tính = phát hiện lỗi** (`fault_detected`). Thiếu dữ liệu quan sát ⇒ INCONCLUSIVE, không tự PASS.

Kết quả thật trên test case **tự sinh** (`juiceshop/test_validation_results.json`): 3 FAIL = 3 lỗi (View Basket, Payback Time, Admin Registration); Manipulate Basket PASS (bị chặn). Các ca dương còn lại PASS/INCONCLUSIVE (smoke test, không ảnh hưởng phát hiện lỗi).

### Ground truth & độ đo (`compare_challenges.py`)
Hai nguồn ground truth, báo cả hai:
- `ground_truth.json`: nhãn tay mức **thuộc tính** (đúng cái công cụ kiểm), xác minh bằng request trực tiếp. → recall = precision = F1 = **1.00** trên 4 challenge.
- Cờ `solved` của `GET /api/Challenges`: độc lập nhưng đo việc **hoàn tất chuỗi khai thác**. Payback Time: công cụ bắt đúng số-lượng-âm nhưng challenge chỉ `solved` khi đặt được đơn làm giàu hoàn chỉnh (test dừng ở bước PUT), nên theo cờ này precision tụt còn ~0.67. Chênh lệch này là **tính chất của oracle, không phải báo sai** — xem `ground_truth.json/caveats`.

Dùng `/api/Challenges` **chỉ để chấm điểm sau khi chạy**, không bao giờ làm oracle lúc phát hiện lỗi.

Kiểm thử:
- `tests/test_juiceshop_pipeline.py`: chạy TOÀN BỘ quy trình tự động offline (mock tái hiện hành vi thật) — guard eval → sinh đường → sinh ca → thực thi → verdict → 3 lỗi. Không cần Docker.
- `tests/test_juiceshop_live.py` (tùy chọn, cần instance chạy): `JUICE_SHOP_URL=http://127.0.0.1:3000 python -m pytest -q tests/test_juiceshop_live.py`.

## Lưu ý kỹ thuật (đã kiểm trên 20.4.0-SNAPSHOT, 2026-11-23)
- Juice Shop **không có OpenAPI** (`/openapi.json` trả HTML), nên `routes_openapi_path` trong profile để `null`.
- **Tồn kho đổi mỗi lần khởi động container**; test không ghi cứng, đọc lúc chạy qua probe `stock`.
- Cô lập: mỗi test case dùng user mới nên giỏ không dính nhau; tồn kho/sản phẩm/coupon vẫn dùng chung → vẫn cần `--allow-dirty-target`. Reset sạch bằng `docker restart juice-shop`.
