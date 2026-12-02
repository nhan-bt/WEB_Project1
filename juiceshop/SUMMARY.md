# Tổng kết: ứng dụng bộ công cụ EFSM để tìm lỗi trên OWASP Juice Shop

Tài liệu này tổng kết việc mở rộng bộ công cụ kiểm thử dựa trên EFSM (vốn xây cho ứng dụng BShop trong repo) để áp dụng lên **OWASP Juice Shop** — một ứng dụng web cố ý chứa lỗ hổng, dùng làm đối tượng đánh giá. Mục tiêu: phát hiện **lỗi logic nghiệp vụ và kiểm soát truy cập** và đo lại kết quả bằng ground truth sẵn có của Juice Shop.

Đối tượng kiểm thử: OWASP Juice Shop `20.4.0-SNAPSHOT`, chạy local bằng Docker, xác minh ngày 2026-11-23/24.

## 1. Bối cảnh và phạm vi

Bộ công cụ gồm chuỗi: mô hình EFSM → sinh đường kiểm thử → sinh dữ liệu → **Executor** (gửi request, ghi nhận) → **Result Validator** (ra PASS/FAIL) → báo cáo. Công cụ mạnh ở lỗi **logic nghiệp vụ** và **kiểm soát truy cập** (BOLA/IDOR, mass assignment, ràng buộc miền giá trị). Không nhắm tới XSS/SQLi — những lỗi đó thuộc phạm vi công cụ khác (ZAP/Burp).

Nguyên tắc phương pháp quan trọng nhất: mô hình và luật đặc tả **hành vi ĐÚNG** của một cửa hàng an toàn, **không** mô tả hành vi hiện có của Juice Shop. **Chênh lệch giữa hành vi mong đợi và hành vi thật chính là lỗ hổng.**

## 2. Những gì đã làm

Hướng triển khai: **giữ nguyên phần lõi, tách phần phụ thuộc hệ thống đích ra cấu hình**, thay vì viết lại công cụ.

### 2.1. Tổng quát hóa Executor cho nhiều hệ thống đích và nhiều người dùng
- Thêm **target profile** (`target_profile.py`, `targets/*.json`): mô tả phần khác nhau giữa các hệ thống đích — **actor** (nhiều phiên người dùng độc lập, mỗi phiên tự đăng ký/đăng nhập và giữ JWT riêng), **probe** quan sát trạng thái (cấu hình được, lọc bằng JSONPath), **lệnh reset**, khóa cần che. Không có profile thì dùng profile BShop tích hợp sẵn — hành vi cũ giữ nguyên.
- Mở rộng `api_test_executor.py`: mỗi bước test ghi rõ **actor** thực hiện (header JWT tương ứng được gửi kèm); lấy biến từ response bằng **`extract`** (JSONPath); tham chiếu **`$var:`** để một actor dùng tài nguyên của actor khác (nền tảng để viết test IDOR, ví dụ `attacker` đọc `victim.bid`); template `{case_slug}`/`{nonce}` để tạo dữ liệu duy nhất mỗi lần chạy; chế độ external hỗ trợ reset theo suite/case.
- **Bảo mật log**: JWT và mật khẩu bị che trong mọi file kết quả (JWT của Juice Shop chứa cả hash mật khẩu).
- Kiểm chứng trên Juice Shop thật: đăng ký/đăng nhập, probe, và `docker restart` reset sạch dữ liệu đều hoạt động.

### 2.2. Xây đặc tả EFSM cho Juice Shop
Trong thư mục `juiceshop/`:
- `efsm_model.json`: EFSM đặc tả hành vi đúng (trạng thái `ANON → AUTHENTICATED → BASKET_NONEMPTY`; transitions đăng ký/đăng nhập/thêm/sửa/xem giỏ; `negative_transitions` là các vi phạm cần thử; invariants về sở hữu giỏ, số lượng dương, role do server gán).
- `security_rules.json`: 4 Business Security Rule mong đợi.
- `api_test_mapping.json`: ánh xạ transition ↔ endpoint thật + probe (truy vết).
- `test_cases.json`: test case **tự sinh** (xem 2.5).

### 2.5. Tự động hóa EFSM (thay cho viết test case bằng tay)
Quy trình sinh test case tự động bằng chính các công cụ của bộ:
- **Kiểm chứng Guard Evaluator**: model Juice Shop viết lại đạt chuẩn `guard_evaluator.py` (mọi biến guard được khai báo; `invalid_condition` của negative dùng số nên đánh giá được). `python guard_evaluator.py juiceshop/efsm_model.json` nạp strict + guard đánh giá đúng (SATISFIED khi hợp lệ, NOT_SATISFIED khi vi phạm).
- **Tự sinh đường kiểm thử**: `test_path_generator.py` dùng **trực tiếp** → 16 đường (12 dương, 4 âm); 4 đường âm khớp đúng 4 challenge.
- **Tự sinh dữ liệu/test case**: `juiceshop/generate_cases.py` biến mỗi đường thành test case chạy được, **tái dùng Guard Evaluator + bộ giải guard** của `test_data_generator.py` để chọn `quantity` hợp lệ (bước dương) / vi phạm (NT_NEGATIVE_QTY). BOLA hiện thực bằng `subject=other` (actor attacker, `target_basket_id = $var:victim.bid`); mass assignment bằng cờ `requested_privileged`. Bỏ qua bước đăng nhập (profile lo). Không dùng phần mô phỏng trạng thái gắn-BShop (`catalog`/`cart`/`stock`) của `test_data_generator.py`.
- **Tự ánh xạ + thực thi**: `api_test_executor.py` (target profile) tự dựng request từ `model.api` + mapping, gửi, ghi nhận.

Kết quả trên test case tự sinh (sau mở rộng, xem 2.6): 6 lỗi phát hiện + 2 ca đối chứng PASS, recall/precision = 1.00 (xem mục 3). Toàn bộ quy trình có test hồi quy offline (`tests/test_juiceshop_pipeline.py`, mock, không cần Docker).

### 2.3. Result Validator tổng quát
- `assertion_validator.py`: Result Validator **tổng quát**, viết tách khỏi `result_validator.py` của BShop (vì validator BShop suy oracle từ shadow-state EFSM nên gắn chặt BShop). Validator mới đọc **oracle tự mô tả** trong `steps[].expected` (`outcome` ∈ REJECT / ACCEPT_BUT_SANITIZED / ACCEPT; dải `http_status`; `assert_response` bằng JSONPath), ra PASS / FAIL / SKIPPED / INCONCLUSIVE theo cùng định dạng. Với test bảo mật âm: **FAIL = vi phạm thuộc tính = phát hiện lỗi**. Thiếu dữ liệu quan sát ⇒ INCONCLUSIVE, không tự PASS.

### 2.4. Đối chiếu ground truth và đo độ chính xác
- `juiceshop/compare_challenges.py`: so kết quả công cụ với hai nguồn ground truth, báo cả hai.
  - `ground_truth.json`: nhãn tay mức **thuộc tính** (đúng cái công cụ kiểm), xác minh bằng request trực tiếp.
  - Cờ `solved` của `GET /api/Challenges` (độc lập, nhưng đo việc **hoàn tất toàn bộ chuỗi khai thác**).
- `GET /api/Challenges` **chỉ dùng chấm điểm sau khi chạy**, không bao giờ làm oracle lúc phát hiện lỗi (tránh thiên lệch).

### 2.6. Mở rộng phạm vi lỗi (BOLA item-id + Payback hoàn chỉnh)
- **[4] BOLA theo item id**: thêm `T_DELETE_ITEM` + negative `NT_MODIFY_FOREIGN_ITEM` (PUT) / `NT_DELETE_FOREIGN_ITEM` (DELETE), `subject=other`. Victim thêm item (capture `basket_item_id`), attacker sửa/xóa item đó bằng `$var:basket_item_id`. Juice Shop 20.4.0 **không kiểm sở hữu theo item id** → cả hai trả 200 ⇒ lỗi THẬT. Đây là lỗi NGOÀI danh mục challenge (cờ `/api/Challenges` không bật), nên `juice_shop_challenge=null`: báo là lỗi nhưng không chấm vào recall/precision theo challenge.
- **[1] Payback hoàn chỉnh**: thêm `T_CHECKOUT` + cơ chế `impact_followup` trên negative (chạy tiếp một transition sau bước vi phạm để chứng minh tác động). `NT_NEGATIVE_QTY` dùng `witness: {quantity: -100}` rồi checkout ⇒ đặt được đơn tổng-âm ⇒ cờ `solved` của Payback Time bật.
- **[2] Xác minh lại Manipulate Basket**: vector của challenge (POST/PUT đổi BasketId) ở 20.4.0 bị chặn (401/400) ⇒ giữ `NT_ADD_FOREIGN_BASKET` làm **ca đối chứng âm** (phải PASS). Ground truth challenge này = không vuln.
- **[3] Chuyển trạng thái không hợp lệ**: thêm `NT_CHECKOUT_EMPTY` (checkout khi giỏ rỗng, source AUTHENTICATED, `invalid_condition: cart_items_count == 0`). Juice Shop 20.4.0 trả 200 + `orderConfirmation` ⇒ **FAIL** (đặt được đơn rỗng — finding logic, không gắn challenge có tên).
- **[5] Bổ sung challenge + đối chứng**: thêm `NT_ADD_OVER_LIMIT` (thêm quá `limit_per_user`) làm **ca đối chứng dương-tính-đúng**: Juice Shop THỰC THI (400) ⇒ PASS. Tương phản với `NT_NEGATIVE_QTY` (cùng họ ràng buộc số lượng nhưng PUT không re-validate) — chứng minh công cụ phân biệt được nơi ràng buộc được thực thi và nơi không. Cùng với `NT_ADD_FOREIGN_BASKET`, bộ đối chứng cho thấy công cụ không báo bừa.

## 3. Kết quả

Chạy 34 test case **tự sinh** trên Juice Shop thật (8 âm + 26 dương smoke/đối chứng); 0 lỗi kỹ thuật:

| Negative | Challenge | Loại lỗi | Hành vi quan sát | Verdict | `solved` |
|---|---|---|---|---|---|
| NT_VIEW_FOREIGN_BASKET | View Basket | BOLA đọc | attacker GET giỏ victim → 200 | **FAIL** | yes |
| NT_REGISTER_PRIVILEGED | Admin Registration | Mass assignment | role=admin → `role=admin` | **FAIL** | yes |
| NT_NEGATIVE_QTY (+checkout) | Payback Time | Ràng buộc miền | qty −100 → 200, checkout đơn tổng-âm | **FAIL** | yes |
| NT_MODIFY_FOREIGN_ITEM | — (BOLA độc lập) | BOLA ghi (PUT item) | → 200, sửa item victim | **FAIL** | — |
| NT_DELETE_FOREIGN_ITEM | — (BOLA độc lập) | BOLA xóa (DELETE item) | → 200, xóa item victim | **FAIL** | — |
| NT_CHECKOUT_EMPTY | — (logic [3]) | Chuyển trạng thái | checkout giỏ rỗng → 200, đặt đơn rỗng | **FAIL** | — |
| NT_ADD_FOREIGN_BASKET | Manipulate Basket | BOLA ghi (POST) | → 401 (chặn) | PASS (đối chứng) | no |
| NT_ADD_OVER_LIMIT | — (đối chứng [5]) | Ràng buộc miền | thêm quá limit → 400 (chặn) | PASS (đối chứng) | — |

**6 lỗi phát hiện** (3 challenge có tên + 2 BOLA item-id + 1 checkout rỗng); **2 ca đối chứng PASS** (Manipulate Basket POST, thêm quá limit — đều được chặn đúng) — công cụ không báo bừa.

Độ đo trên 4 challenge có tên:

| Nguồn ground truth | Recall | Precision | F1 |
|---|---|---|---|
| Nhãn mức thuộc tính (`ground_truth.json`) | **1.00** | **1.00** | **1.00** |
| Cờ `solved` của `/api/Challenges` | **1.00** | **1.00** | **1.00** |

Sau khi hoàn thiện Payback Time (checkout đơn tổng-âm), cờ `solved` khớp hoàn toàn ⇒ precision theo cờ `solved` lên 1.00 (trước là 0.67). Hai lỗi BOLA item-id được báo riêng như finding ngoài danh mục challenge.

## 4. Giới hạn hiện tại
- **Phạm vi 4 challenge**, tập trung BOLA / mass assignment / ràng buộc miền. Chưa mở rộng sang coupon/ví/deluxe, trạng thái đơn không hợp lệ, v.v.
- Test case **tự sinh** từ EFSM (xem 2.5); phần sinh dữ liệu tái dùng bộ giải guard chứ không chạy toàn bộ `test_data_generator.py` (shadow-state của nó gắn với BShop).
- Cô lập: mỗi test case dùng user mới nên giỏ không dính nhau; tồn kho/sản phẩm/coupon vẫn dùng chung → vẫn cần `--allow-dirty-target`, reset sạch bằng `docker restart`.
- Juice Shop không có OpenAPI (`/openapi.json` trả HTML) nên không kiểm được route tự động; tồn kho đổi mỗi lần khởi động nên model không ghi cứng tồn kho.

## 5. Hướng mở rộng
1. ~~Tự sinh test case từ EFSM~~ — ĐÃ LÀM (mục 2.5). Mở rộng tiếp: tổng quát hóa cả phần mô phỏng trạng thái của `test_data_generator.py` (hiện chỉ tái dùng bộ giải guard).
2. Thêm challenge: Forged Coupon, Deluxe Fraud, Christmas Special, Negative Order (checkout đầy đủ để khớp cờ `solved` của Payback Time).
3. So sánh với baseline khác (Schemathesis, RESTler, ZAP) trên cùng nhóm challenge theo số lỗi phát hiện, cảnh báo sai, số request, thời gian.

## 6. Tái lập
Xem `juiceshop/README.md` cho lệnh đầy đủ. Tóm tắt:
```bash
docker run -d --name juice-shop -p 127.0.0.1:3000:3000 bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809
python api_test_executor.py --mode external --target-profile targets/juiceshop.json --allow-dirty-target \
    --test-cases juiceshop/test_cases.json --model juiceshop/efsm_model.json --output juiceshop/test_execution_results.json
python assertion_validator.py --test-cases juiceshop/test_cases.json \
    --execution-results juiceshop/test_execution_results.json --output juiceshop/test_validation_results.json
python juiceshop/compare_challenges.py --validation juiceshop/test_validation_results.json \
    --ground-truth juiceshop/ground_truth.json --challenges-url http://127.0.0.1:3000
```
Kiểm thử tự động liên quan: `tests/test_target_profile.py`, `tests/test_assertion_validator.py`, `tests/test_compare_challenges.py` (offline), `tests/test_juiceshop_live.py` (cần instance đang chạy). Toàn bộ suite: 836 passed, 4 skipped.

## 7. Phụ lục — file đã thêm/sửa
**Thêm:** `target_profile.py`, `targets/juiceshop.json`, `assertion_validator.py`; `juiceshop/` (`efsm_model.json`, `security_rules.json`, `api_test_mapping.json`, `data_mapping.json`, `generate_cases.py`, `test_paths.json`, `test_cases.json`, `test_execution_results.json`, `test_validation_results.json`, `ground_truth.json`, `challenge_comparison.json`, `compare_challenges.py`, `README.md`, `SUMMARY.md`); 5 file test (`tests/test_target_profile.py`, `tests/test_juiceshop_live.py`, `tests/test_assertion_validator.py`, `tests/test_compare_challenges.py`, `tests/test_juiceshop_pipeline.py`).

**Sửa:** `api_test_executor.py` (actor/extract/`$var`/template/reset external), `docs/api_test_executor_design.md` (mục 8: target profile), `README.md`.
