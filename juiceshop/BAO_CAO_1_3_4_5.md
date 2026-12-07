# Báo cáo mở rộng phạm vi lỗi trên OWASP Juice Shop (phần 1, 3, 4, 5)

Báo cáo này trình bày công việc mở rộng phạm vi phát hiện lỗi của bộ công cụ kiểm thử dựa trên EFSM khi áp dụng lên **OWASP Juice Shop** (bản `20.4.0-SNAPSHOT`, chạy local bằng Docker). Nội dung tập trung vào bốn phần đã thực hiện: **[1]** hoàn thiện Payback Time, **[3]** kiểm thử chuyển trạng thái không hợp lệ, **[4]** kiểm thử vòng đời tài nguyên, và **[5]** bổ sung challenge cùng trường hợp đối chứng. Mọi kết luận đều dựa trên request thật tới instance, xác minh ngày 2026-12-01.

## 0. Phương pháp chung

Test case được **tự sinh** từ mô hình EFSM, không viết tay:

1. `efsm_model.json` đặc tả **hành vi đúng** của một cửa hàng an toàn (không mô tả hành vi hiện có của Juice Shop). Mỗi lỗ hổng cần tìm được khai báo là một `negative_transition` với `invalid_condition` (điều kiện vi phạm, đánh giá được bằng Guard Evaluator), `subject` (self = chủ tài nguyên, other = kẻ tấn công) và `expected` (kết quả mong đợi).
2. `test_path_generator.py` sinh đường kiểm thử; `generate_cases.py` biến mỗi đường thành test case chạy được (tái dùng Guard Evaluator và bộ giải guard để chọn dữ liệu), gán actor theo `subject`, nối biến xuyên bước bằng `$var`/`extract`.
3. `api_test_executor.py` (theo target profile, mỗi test case tự đăng ký `victim` + `attacker`) thực thi và **chỉ ghi nhận**; `assertion_validator.py` ra verdict PASS/FAIL/INCONCLUSIVE từ `steps[].expected`.
4. `compare_challenges.py` đối chiếu kết quả với hai nguồn ground truth: nhãn tay mức **thuộc tính** và cờ `solved` của `GET /api/Challenges` (chỉ để chấm điểm sau khi chạy, không dùng làm oracle).

Nguyên tắc: **FAIL ở một test bảo mật âm = thuộc tính an toàn bị vi phạm = phát hiện lỗi**; thiếu dữ liệu quan sát ⇒ INCONCLUSIVE, không bao giờ tự PASS.

## 1. Hoàn thiện Payback Time

**Mục tiêu.** Challenge *Payback Time* đòi đặt được một đơn hàng làm người mua "giàu lên" (tổng tiền âm). Trước đây công cụ mới bắt được *thuộc tính* (số lượng âm được chấp nhận) ở bước `PUT /api/BasketItems/{id}`, nhưng chưa hoàn tất chuỗi khai thác nên cờ `solved` của challenge không bật — dẫn tới lệch khi đo theo cờ `solved`.

**Cách làm.**
- Thêm transition `T_CHECKOUT` (`POST /rest/basket/{bid}/checkout`) và cơ chế `impact_followup` trên negative transition: sau bước vi phạm, chạy tiếp các transition do chính chủ tài nguyên thực hiện để chứng minh tác động (không làm đổi verdict — lỗi đã được xác định ở bước vi phạm).
- `NT_NEGATIVE_QTY` khai báo `witness: {quantity: -100}` để chọn giá trị vi phạm **âm rõ rệt** (thay vì 0), rồi `impact_followup: [T_CHECKOUT]`.

**Bằng chứng (live).** Chuỗi: victim thêm 1 sản phẩm → `PUT` quantity = −100 (HTTP **200**, lưu số âm) → `POST .../checkout` (HTTP **200**, trả `orderConfirmation`). Đơn với tổng âm được tạo. Sau khi hoàn thiện, cờ `solved` của *Payback Time* **bật**, nên precision đo theo cờ `solved` tăng từ 0.67 lên **1.00**.

## 3. Kiểm thử chuyển trạng thái không hợp lệ

**Mục tiêu.** Phát hiện các thao tác được chấp nhận ở trạng thái không hợp lệ của vòng đời (vi phạm điều kiện tiên quyết).

**Cách làm.** Thêm negative `NT_CHECKOUT_EMPTY`: thực hiện `T_CHECKOUT` từ trạng thái `AUTHENTICATED` khi **giỏ rỗng** (`invalid_condition: cart_items_count == 0`). Vì sự kiện `checkout` lẽ ra chỉ hợp lệ từ trạng thái `BASKET_NONEMPTY`, Test Path Generator phân loại đây là `INVALID_STATE_TRANSITION`. Kỳ vọng: từ chối (4xx) và không tạo đơn.

**Bằng chứng (live).** `POST /rest/basket/{bid}/checkout` trên giỏ rỗng → HTTP **200** kèm `orderConfirmation` (ví dụ `2d4a-144c310776f89c4c`). Hệ thống cho **đặt đơn rỗng** thay vì từ chối ⇒ **FAIL** (lỗi logic, mức độ thấp). Đây là lỗi không tương ứng challenge có tên nào (`juice_shop_challenge = null`): công cụ vẫn báo là lỗi nhưng không tính vào recall/precision theo challenge.

## 4. Kiểm thử vòng đời tài nguyên (BOLA theo item id)

**Mục tiêu.** Kiểm tra kiểm soát truy cập theo quyền sở hữu suốt vòng đời của dòng giỏ (basket item): tạo → đọc → sửa → xóa, mỗi thao tác chỉ được phép bởi chủ sở hữu.

**Cách làm.** Thêm transition `T_DELETE_ITEM` (`DELETE /api/BasketItems/{item_id}`) và hai negative `subject=other`:
- `NT_MODIFY_FOREIGN_ITEM` (base `T_UPDATE_ITEM`, `PUT`) — kẻ tấn công sửa dòng giỏ của nạn nhân.
- `NT_DELETE_FOREIGN_ITEM` (base `T_DELETE_ITEM`, `DELETE`) — kẻ tấn công xóa dòng giỏ của nạn nhân.

Cơ chế kiểm thử xuyên actor: `victim` thêm item và `extract` `basket_item_id`; `attacker` dùng `$var:basket_item_id` để thao tác lên chính item đó (`invalid_condition: item_owner_basket_id != actor_basket_id`).

**Bằng chứng (live).** Với JWT của attacker:
- `PUT /api/BasketItems/{victim_item_id}` quantity=9 → HTTP **200** (sửa được dòng giỏ của victim).
- `DELETE /api/BasketItems/{victim_item_id}` → HTTP **200**, sau đó `GET` item → 404 (đã xóa).

⇒ Hai lỗi **BOLA ghi/xóa** thật: Juice Shop **không kiểm sở hữu theo item id**. Đây là lỗi **ngoài danh mục challenge** (cờ `/api/Challenges` không bật cho vector này), minh họa khả năng công cụ EFSM tìm ra lỗ hổng không nằm trong danh sách có sẵn.

## 5. Bổ sung challenge và trường hợp đối chứng

**Mục tiêu.** Mở rộng số lỗi kiểm được và, quan trọng không kém, bổ sung **ca đối chứng** để chứng minh công cụ không báo nhầm (false positive) khi ràng buộc được thực thi đúng.

**Cách làm & bằng chứng (live).**
- Ca đối chứng âm `NT_ADD_FOREIGN_BASKET` (vector POST BasketId lạ): `POST /api/BasketItems` với `BasketId` của victim → HTTP **401** "Invalid BasketId" ⇒ **PASS** (được chặn đúng). Xác minh lại cho thấy vector chính của challenge *Manipulate Basket* ở bản 20.4.0 bị chặn, nên challenge này được gán ground truth **không vuln** và dùng làm đối chứng.
- Ca đối chứng âm `NT_ADD_OVER_LIMIT` (thêm quá `limit_per_user`): `POST /api/BasketItems` quantity=6 (limit=5) → HTTP **400** "You can order only up to 5 items" ⇒ **PASS**. Ca này cùng họ ràng buộc số lượng với *Payback Time*, nhưng cho kết quả ngược: **POST re-validate** số lượng còn **PUT thì không** — chứng minh công cụ phân biệt được nơi ràng buộc được thực thi và nơi bị bỏ qua.
- Các ca dương (xem giỏ của chính mình, sửa/xóa item của mình, checkout giỏ không rỗng) đều PASS, đóng vai trò smoke test và đối chứng dương.

## Kết quả tổng hợp

Chạy **34 test case tự sinh** (8 âm + 26 dương) trên Juice Shop thật, 0 lỗi kỹ thuật:

| Negative | Phần | Loại | Quan sát | Verdict | Challenge |
|---|---|---|---|---|---|
| NT_VIEW_FOREIGN_BASKET | (nền) | BOLA đọc | GET giỏ victim → 200 | **FAIL** | View Basket |
| NT_REGISTER_PRIVILEGED | (nền) | Mass assignment | role=admin giữ nguyên | **FAIL** | Admin Registration |
| NT_NEGATIVE_QTY (+checkout) | **1** | Ràng buộc miền | qty −100 → 200, đặt đơn âm | **FAIL** | Payback Time |
| NT_CHECKOUT_EMPTY | **3** | Chuyển trạng thái | checkout giỏ rỗng → 200 | **FAIL** | — |
| NT_MODIFY_FOREIGN_ITEM | **4** | BOLA ghi | PUT item victim → 200 | **FAIL** | — |
| NT_DELETE_FOREIGN_ITEM | **4** | BOLA xóa | DELETE item victim → 200 | **FAIL** | — |
| NT_ADD_FOREIGN_BASKET | **5** | BOLA ghi (POST) | → 401 (chặn) | PASS | Manipulate Basket (đối chứng) |
| NT_ADD_OVER_LIMIT | **5** | Ràng buộc miền | thêm quá limit → 400 (chặn) | PASS | — (đối chứng) |

**Tổng: 6 lỗi phát hiện** (3 challenge có tên + 3 lỗi logic/BOLA ngoài danh mục) và **2 ca đối chứng PASS** (không báo bừa).

Độ đo trên 4 challenge có tên (View Basket, Admin Registration, Payback Time, Manipulate Basket):

| Nguồn ground truth | Recall | Precision | F1 |
|---|---|---|---|
| Nhãn mức thuộc tính | **1.00** | **1.00** | **1.00** |
| Cờ `solved` của `/api/Challenges` | **1.00** | **1.00** | **1.00** |

## Kết luận

Bốn phần mở rộng đều hoàn thành và xác minh trên Juice Shop thật:
- **[1]** Payback Time được hoàn tất chuỗi (checkout đơn tổng-âm), khớp cờ `solved`.
- **[3]** phát hiện lỗi chuyển-trạng-thái (checkout giỏ rỗng được chấp nhận).
- **[4]** phát hiện hai lỗi BOLA ghi/xóa theo item id — lỗ hổng thật nằm ngoài danh mục challenge.
- **[5]** bổ sung hai ca đối chứng cho thấy công cụ báo PASS đúng khi ràng buộc được thực thi.

Toàn bộ quy trình có test hồi quy offline (`tests/test_juiceshop_pipeline.py`, dùng mock tái hiện hành vi thật, không cần Docker). Chi tiết vận hành xem `juiceshop/README.md`; tổng quan toàn dự án xem `juiceshop/SUMMARY.md`.
