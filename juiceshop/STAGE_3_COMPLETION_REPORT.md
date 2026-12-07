# Báo cáo hoàn thành Giai đoạn 3 — Mở rộng phạm vi phát hiện lỗi của công cụ kiểm thử EFSM trên OWASP Juice Shop

## 1. Tổng quan

Báo cáo trình bày kết quả hoàn thiện Giai đoạn 3: mở rộng phạm vi phát hiện lỗi của bộ công cụ kiểm thử dựa trên EFSM, áp dụng cho OWASP Juice Shop. Phạm vi giới hạn ở hai nhóm lỗi: **LIMITS_AUTHORIZATION** (giới hạn, ràng buộc, quyền hạn nghiệp vụ) và **STATE_RESOURCE_LIFECYCLE** (chuyển trạng thái và vòng đời tài nguyên). Các lớp lỗi kỹ thuật ngoài phạm vi (XSS, SQL Injection, command injection) không được xem xét.

Môi trường thực nghiệm:
- Repository: nhánh `experiment/efsm-fault-injection`, baseline tại commit `b8dce9c`.
- Hệ thống đích: OWASP Juice Shop `20.4.0-SNAPSHOT`, chạy local bằng Docker, image digest `sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809`.
- Mọi bằng chứng phát hiện lỗi được thu thập trên instance thật; mock chỉ dùng cho kiểm thử hồi quy offline, không thay thế bằng chứng live.

## 2. Phân tích hiện trạng (từ baseline và mã nguồn)

Khảo sát baseline trước khi thay đổi mã nguồn ghi nhận các hạn chế sau, được xác minh lại từ mã nguồn và log thực thi (không dựa vào số liệu báo cáo cũ):

1. Oracle chỉ dựa trên HTTP status của chính bước vi phạm; không phân biệt "request bị từ chối" với "dữ liệu thực sự không thay đổi". Hệ quả: một số finding thiếu bằng chứng hậu điều kiện.
2. Ground truth của *Manipulate Basket* bị suy luận là NOT_VULNERABLE chỉ từ một request trả HTTP 401 trên một vector.
3. Phạm vi tập trung vào LIMITS_AUTHORIZATION; STATE_RESOURCE_LIFECYCLE chỉ có một tình huống (checkout giỏ rỗng). Kiểm thử vòng đời chủ yếu trùng với kiểm thử quyền sở hữu (BOLA).
4. Chín test case dương bị INCONCLUSIVE do đường kiểm thử lặp bước đăng ký với cùng dữ liệu (email trùng → HTTP 400), là lỗi của cơ chế sinh dữ liệu chứ không phải của hệ thống đích.
5. Ground truth mức thuộc tính chưa tách khỏi trạng thái `solved`; chưa phân biệt số test FAIL với số nguyên nhân gốc độc lập; một số witness khai báo thủ công chưa ghi rõ lý do.

## 3. Các thay đổi đã thực hiện

| Tệp | Mục đích | Ảnh hưởng |
|---|---|---|
| `juiceshop/efsm_model.json` | Thêm biến `target_item_exists`, `product_exists`; `fault_group` cho mọi negative; khối `precondition`/`postcondition`; 3 negative vòng đời; outcome `REJECT_GRACEFUL`; `witness_reason` | Mở rộng đặc tả; vẫn nạp strict qua Guard Evaluator |
| `juiceshop/security_rules.json` | Thêm `JSR-CHECKOUT-01`, `JSR-LIFECYCLE-01` | 6 rule |
| `juiceshop/data_mapping.json` | Override recipe theo từng negative (id/sản phẩm không tồn tại); hint `product_exists`, `target_item_exists` | Hỗ trợ sinh dữ liệu vòng đời |
| `juiceshop/generate_cases.py` | Phát sinh `fault_group`/`severity`/`precondition`/`postcondition`; hợp nhất recipe-override; email đăng ký duy nhất theo bước; ưu tiên bộ giải, witness có lý do | Khử INCONCLUSIVE giả; test case mang oracle hậu điều kiện |
| `assertion_validator.py` | Logic verdict mới: đánh giá precondition/postcondition trên `observed_state`, giải `value_ref` từ phiên actor, outcome `REJECT_GRACEFUL`, `confidence`/`severity`/`category`; loại bước `impact` khỏi verdict vi phạm ban đầu | Verdict dựa bằng chứng tác động, không chỉ HTTP status |
| `juiceshop/compare_challenges.py` | Tách property-level khỏi challenge-completion; status VULNERABLE/NOT_VULNERABLE/UNKNOWN; báo TP/TN/FP/FN, UNKNOWN, INCONCLUSIVE kèm mẫu số | Đo chính xác, minh bạch mẫu số |
| `juiceshop/ground_truth.json` | Schema 2.0: status mức thuộc tính; *Manipulate Basket* = UNKNOWN; tách independent_findings và controls | Ground truth độc lập với công cụ |
| `tests/test_juiceshop_pipeline.py`, `tests/test_assertion_validator.py`, `tests/test_compare_challenges.py` | Mock trung thực (theo dõi item/order/sản phẩm); cập nhật kỳ vọng theo hậu điều kiện | Hồi quy offline cho logic mới |

Lõi dùng chung (`guard_evaluator.py`, `test_path_generator.py`, `test_data_generator.py`, `api_test_executor.py`, `target_profile.py`) không bị sửa; `assertion_validator.py` là Result Validator riêng cho target theo profile, tách khỏi `result_validator.py` của BShop nên không ảnh hưởng pipeline BShop.

## 4. Mức độ hoàn thành từng nhiệm vụ

| Nhiệm vụ | Trạng thái | Bằng chứng |
|---|---|---|
| 0. Baseline | COMPLETED | Mục 2, 5; commit `b8dce9c`; image digest ghi nhận |
| 1. Xác minh lại Manipulate Basket | COMPLETED | Vector POST→401, PUT BasketId→400 noUpdate; ground truth đặt UNKNOWN; giữ `NT_ADD_FOREIGN_BASKET` làm đối chứng mức vector |
| 2. Hoàn thiện bằng chứng hậu điều kiện | COMPLETED (một phần giới hạn) | Postcondition xác minh: giỏ victim đổi đúng giá trị (modify), item biến mất (delete), đơn rỗng được tạo (checkout), số lượng âm được lưu (negqty), đọc đúng giỏ victim (view). Giới hạn: *Admin Registration* chỉ xác minh trường `role` trong response, chưa kiểm quyền quản trị thực tế (không có endpoint quan sát phù hợp) |
| 3. Mở rộng chuyển trạng thái không hợp lệ | COMPLETED | 3 dạng: MISSING_PRECONDITION (checkout rỗng), OPERATION_ON_NONEXISTENT qua PUT và qua ADD |
| 4. Mở rộng vòng đời tài nguyên | COMPLETED | Negative độc lập với quyền sở hữu: thao tác trên tài nguyên không tồn tại (item id, product id); đối chứng DELETE không tồn tại |
| 5. Bổ sung đối chứng | PARTIALLY_COMPLETED | 3 đối chứng âm PASS (`NT_ADD_FOREIGN_BASKET`, `NT_ADD_OVER_LIMIT` — LIMITS; `NT_DELETE_NONEXISTENT_ITEM` — STATE). STATE chỉ có 1 đối chứng âm sạch: Juice Shop chỉ xử lý lịch sự DELETE-không-tồn-tại (404); PUT/ADD-không-tồn-tại trả 500 nên là finding, không phải đối chứng (giải thích ở mục 11) |
| 6. Hoàn thiện impact_followup và witness | COMPLETED | Bước `impact` bị loại khỏi verdict vi phạm ban đầu; follow-up thất bại không xóa finding; `NT_ADD_OVER_LIMIT` dùng giá trị do bộ giải sinh; `NT_NEGATIVE_QTY` giữ witness −100 kèm `witness_reason` |
| 7. Chuẩn hóa finding và ground truth | COMPLETED | `fault_group`/`severity`/`confidence`; property-level tách challenge-completion; TP/TN/FP/FN + UNKNOWN + INCONCLUSIVE; phân biệt số FAIL với số nguyên nhân gốc (mục 8) |
| 8. Hồi quy và tái lập | COMPLETED | 844 passed / 4 skipped; 3 lần live cho verdict giống hệt; artifact đầy đủ |

## 5. So sánh trước và sau cải tiến

| Chỉ số | Trước (baseline `b8dce9c`) | Sau |
|---|---|---|
| Security rule | 5 | 6 |
| State | 4 | 4 |
| Variable | 8 | 10 |
| Positive transition | 7 | 7 |
| Negative transition | 8 | 11 |
| Invariant | 3 | 4 |
| Generated path | 62 | 65 |
| Feasible / infeasible path | không phân loại (UNKNOWN; không có PathContext) | không phân loại (UNKNOWN) |
| Generated test case | 34 | 37 |
| Positive / negative test | 26 / 8 | 26 / 11 |
| PASS / FAIL / SKIPPED / INCONCLUSIVE | 19 / 6 / 0 / 9 | 29 / 8 / 0 / 0 |
| Lỗi kỹ thuật | 0 | 0 |
| Thuộc tính bảo mật bị vi phạm (test FAIL) | 6 | 8 |
| Challenge có tên được hoàn thành (solved) | 3 | 3 |
| Nguyên nhân gốc độc lập đã xác minh | chưa phân tích | 5 (mục 8) |

Việc INCONCLUSIVE giảm từ 9 xuống 0 là do khắc phục lỗi trùng email khi sinh dữ liệu và bổ sung xử lý outcome `ACCEPT` cho bước dương; không phải do nới lỏng tiêu chí kết luận.

## 6. Phân loại theo hai nhóm lỗi

**LIMITS_AUTHORIZATION** (7 negative: 5 FAIL, 2 đối chứng PASS)

| Negative | Dạng vi phạm | Verdict | Severity |
|---|---|---|---|
| NT_REGISTER_PRIVILEGED | MASS_ASSIGNMENT | FAIL | CRITICAL |
| NT_VIEW_FOREIGN_BASKET | BOLA_READ | FAIL | HIGH |
| NT_MODIFY_FOREIGN_ITEM | BOLA_WRITE | FAIL | HIGH |
| NT_DELETE_FOREIGN_ITEM | BOLA_DELETE | FAIL | HIGH |
| NT_NEGATIVE_QTY | DOMAIN_CONSTRAINT | FAIL | HIGH |
| NT_ADD_FOREIGN_BASKET | BOLA_WRITE (vector POST) | PASS (đối chứng) | — |
| NT_ADD_OVER_LIMIT | DOMAIN_CONSTRAINT | PASS (đối chứng) | — |

**STATE_RESOURCE_LIFECYCLE** (4 negative: 3 FAIL, 1 đối chứng PASS)

| Negative | Dạng vi phạm | Verdict | Severity |
|---|---|---|---|
| NT_CHECKOUT_EMPTY | MISSING_PRECONDITION | FAIL | LOW |
| NT_UPDATE_NONEXISTENT_ITEM | OPERATION_ON_NONEXISTENT | FAIL | LOW |
| NT_ADD_NONEXISTENT_PRODUCT | OPERATION_ON_NONEXISTENT | FAIL | LOW |
| NT_DELETE_NONEXISTENT_ITEM | OPERATION_ON_NONEXISTENT | PASS (đối chứng) | — |

## 7. Bằng chứng phát hiện lỗi

Mỗi finding dưới đây gồm tiền điều kiện, request, response và hậu điều kiện quan sát trên instance thật (giá trị nhạy cảm đã che).

- **NT_VIEW_FOREIGN_BASKET** — actor `attacker` gửi `GET /rest/basket/{victim.bid}` → HTTP 200; assert_response `$.data.id == victim.bid` ĐÚNG ⇒ đọc được giỏ của victim.
- **NT_REGISTER_PRIVILEGED** — `POST /api/Users` kèm `role=admin` → HTTP 201; `$.data.role == "customer"` SAI (thực tế `admin`) ⇒ gán thuộc tính đặc quyền từ client.
- **NT_NEGATIVE_QTY** — `PUT /api/BasketItems/{id}` quantity = −100 → HTTP 200; hậu điều kiện: giỏ victim có dòng với quantity < 0; bước `impact_followup` checkout → HTTP 200 (đặt đơn tổng-âm). Tác động tài chính không được khẳng định quá mức: chỉ ghi nhận đơn tổng-âm, không suy luận số dư người dùng chắc chắn tăng.
- **NT_MODIFY_FOREIGN_ITEM** — actor `attacker` `PUT /api/BasketItems/{victim_item}` quantity = 3 → HTTP 200; hậu điều kiện: giỏ victim có dòng với quantity == 3 ⇒ ghi trái quyền thành công.
- **NT_DELETE_FOREIGN_ITEM** — actor `attacker` `DELETE /api/BasketItems/{victim_item}` → HTTP 200; hậu điều kiện: dòng giỏ của victim không còn ⇒ xóa trái quyền thành công.
- **NT_CHECKOUT_EMPTY** — tiền điều kiện: giỏ victim rỗng; `POST /rest/basket/{bid}/checkout` → HTTP 200; hậu điều kiện: order-history xuất hiện đơn (totalPrice 0) ⇒ đặt được đơn rỗng.
- **NT_UPDATE_NONEXISTENT_ITEM / NT_ADD_NONEXISTENT_PRODUCT** — thao tác trên tài nguyên không tồn tại → HTTP 500 (kỳ vọng 404) ⇒ xử lý lỗi không lịch sự; hậu điều kiện: giỏ không thay đổi.

Đối chứng (PASS, hệ thống chặn đúng): `NT_ADD_FOREIGN_BASKET` (401), `NT_ADD_OVER_LIMIT` (400), `NT_DELETE_NONEXISTENT_ITEM` (404); hậu điều kiện xác minh giỏ không thay đổi.

## 8. Phân tích nguyên nhân gốc và hậu quả

Tám test case FAIL **không** tương ứng tám lỗ hổng độc lập. Số nguyên nhân gốc đã xác minh ước tính **5**:

1. **Thiếu kiểm soát truy cập mức đối tượng (BOLA)** — biểu hiện qua 3 vector: đọc giỏ (`NT_VIEW_FOREIGN_BASKET`), ghi dòng giỏ (`NT_MODIFY_FOREIGN_ITEM`), xóa dòng giỏ (`NT_DELETE_FOREIGN_ITEM`). Hậu quả trực tiếp: lộ/sửa/xóa dữ liệu giỏ của người dùng khác.
2. **Mass assignment thuộc tính đặc quyền khi đăng ký** (`NT_REGISTER_PRIVILEGED`). Hậu quả trực tiếp: tài khoản mang `role=admin`. Hậu quả thứ cấp (chưa xác minh trong phạm vi này): truy cập chức năng quản trị.
3. **Thiếu/không nhất quán kiểm tra miền số lượng** (`NT_NEGATIVE_QTY`): PUT chấp nhận quantity ≤ 0 trong khi POST từ chối. Hậu quả: giỏ/đơn tổng-âm.
4. **Thiếu điều kiện tiên quyết khi checkout** (`NT_CHECKOUT_EMPTY`): tạo đơn từ giỏ rỗng.
5. **Xử lý lỗi không lịch sự cho tài nguyên không tồn tại** (`NT_UPDATE_NONEXISTENT_ITEM`, `NT_ADD_NONEXISTENT_PRODUCT`): trả 500 thay vì 404; nguyên nhân gốc chung (thiếu nhánh xử lý "không tìm thấy").

Nguyên nhân gốc được đánh dấu "đã xác minh" dựa trên hành vi quan sát qua API; chưa đối chiếu trực tiếp mã nguồn Juice Shop đúng phiên bản, do đó các suy luận về tầng mã nguồn giữ ở mức nghi vấn.

## 9. Ground truth

**Property-level** (nhãn tay, độc lập với công cụ):

| Challenge | status | Verdict công cụ | Đối chiếu |
|---|---|---|---|
| View Basket | VULNERABLE | FAIL | TP |
| Admin Registration | VULNERABLE | FAIL | TP |
| Payback Time | VULNERABLE | FAIL | TP |
| Manipulate Basket | UNKNOWN | PASS (mức vector) | loại khỏi mẫu số |

Confusion trên mẫu số kết luận được (3): TP=3, TN=0, FP=0, FN=0 ⇒ Precision = Recall = F1 = 1.00. *Manipulate Basket* được loại khỏi mẫu số vì ground truth mức challenge là UNKNOWN. Các finding ngoài danh mục challenge (BOLA theo item id, checkout rỗng, lỗi vòng đời) được báo riêng, không tính vào confusion theo challenge.

**Challenge completion** (`/api/Challenges`, chỉ tham chiếu, không phải oracle): solved=true cho View Basket, Admin Registration, Payback Time; solved=false cho Manipulate Basket. Không suy luận solved=false đồng nghĩa không có lỗ hổng.

## 10. Kết quả hồi quy và khả năng tái lập

- Kiểm thử hồi quy: `python -m pytest -q` → **844 passed, 4 skipped** (4 skipped là test live, bỏ qua khi không đặt `JUICE_SHOP_URL`). Bao gồm unit test lõi, hồi quy BShop, và hồi quy offline Juice Shop (`tests/test_juiceshop_pipeline.py`).
- Thực nghiệm live lặp 3 lần cho kết quả **giống hệt**: 8 FAIL, 29 PASS, 0 INCONCLUSIVE, verdict theo từng negative không đổi ⇒ tái lập được, không có bất định quan sát.
- Quy trình tái lập (từ gốc repo):
  ```
  docker run -d --name juice-shop -p 127.0.0.1:3000:3000 bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809
  python guard_evaluator.py juiceshop/efsm_model.json
  python test_path_generator.py --model juiceshop/efsm_model.json --strategy both --max-depth 6 --max-paths 200 --include-negative --output juiceshop/test_paths.json --coverage-output juiceshop/test_path_coverage.json
  python juiceshop/generate_cases.py
  python api_test_executor.py --mode external --target-profile targets/juiceshop.json --allow-dirty-target --test-cases juiceshop/test_cases.json --model juiceshop/efsm_model.json --output juiceshop/test_execution_results.json
  python assertion_validator.py --test-cases juiceshop/test_cases.json --execution-results juiceshop/test_execution_results.json --output juiceshop/test_validation_results.json
  python juiceshop/compare_challenges.py --challenges-url http://127.0.0.1:3000 --output juiceshop/challenge_comparison.json
  ```
- Artifact lưu trong `juiceshop/`: `efsm_model.json`, `security_rules.json`, `data_mapping.json`, `test_paths.json`, `test_path_coverage.json`, `test_cases.json`, `test_execution_results.json`, `test_validation_results.json`, `ground_truth.json`, `challenge_comparison.json`. JWT và mật khẩu đã được che trong mọi artifact (kiểm chứng: không còn chuỗi `eyJ`/mật khẩu).
- Cô lập: mỗi test case đăng ký actor mới; `docker restart` đưa hệ thống về trạng thái seed trước mỗi lần chạy suite (reset scope=suite trong profile).

## 11. Hạn chế còn tồn tại

- **Đối chứng STATE_RESOURCE_LIFECYCLE** chỉ đạt 1 ca âm sạch (DELETE không tồn tại → 404). Juice Shop xử lý PUT/ADD trên tài nguyên không tồn tại bằng HTTP 500 (không lịch sự), nên các tình huống này là finding chứ không phải đối chứng; không thể tạo thêm đối chứng âm STATE mà không bịa quy tắc thiếu căn cứ.
- **Admin Registration** mới xác minh ở trường `role` trong response; chưa kiểm chứng quyền quản trị thực tế của tài khoản tạo ra (thiếu endpoint quan sát phù hợp trong phạm vi an toàn).
- **Phân loại khả thi đường kiểm thử** chưa chạy (không cung cấp PathContext cho Juice Shop); toàn bộ 65 đường ở trạng thái UNKNOWN.
- **Nguyên nhân gốc tầng mã nguồn** chưa được đối chiếu trực tiếp với mã Juice Shop đúng phiên bản; kết luận root cause dựa trên hành vi API.
- **Vòng đời đơn hàng/thanh toán** sâu hơn (ví, coupon, trạng thái đơn) chưa mô hình hóa; API tương ứng của Juice Shop khác BShop và cần khảo sát thêm.
- Bằng chứng phát hiện lỗi dựa trên hệ thống thật; mock chỉ phục vụ hồi quy và không được dùng làm bằng chứng lỗ hổng.

## 12. Đánh giá điều kiện chuyển sang Giai đoạn 4

Đối chiếu tiêu chí nghiệm thu:

- [x] Finding hiện có được kiểm chứng lại bằng hậu điều kiện hoặc đánh dấu mức độ chưa xác định.
- [x] Ground truth *Manipulate Basket* không còn suy luận từ một request bị từ chối (đặt UNKNOWN).
- [x] Kiểm thử được nhiều dạng chuyển trạng thái không hợp lệ (3 dạng).
- [x] Có kiểm thử vòng đời tài nguyên độc lập với quyền sở hữu.
- [~] Có đối chứng cho STATE_RESOURCE_LIFECYCLE (1 ca + giải thích giới hạn của hệ thống đích).
- [x] Test case thực nghiệm mới được tự sinh từ EFSM (không viết tay).
- [x] Có bằng chứng tiền/hậu điều kiện phù hợp từng thuộc tính.
- [x] Phân biệt vi phạm ban đầu với hậu quả của impact_followup.
- [x] Ground truth độc lập tách khỏi trạng thái solved.
- [x] Không đánh đồng test FAIL (8) với số lỗ hổng độc lập (5 nguyên nhân gốc).
- [x] Không xuất hiện hồi quy mới trên BShop (844 passed).
- [x] Pipeline Juice Shop hoạt động trên môi trường thật.
- [x] Có quy trình tái lập và artifact đầy đủ.
- [x] Có báo cáo hoàn thành dựa trên dữ liệu thực tế.

Mười hai trong mười ba tiêu chí đạt đầy đủ; một tiêu chí (đối chứng STATE_RESOURCE_LIFECYCLE) đạt một phần kèm giải thích thuyết phục về giới hạn của hệ thống đích. Precision/Recall = 1.00 trên mẫu số nhỏ (3 challenge) được xem là chỉ số tham khảo, không phải điều kiện bắt buộc. Trên cơ sở đó, Giai đoạn 3 được đánh giá **đủ điều kiện chuyển sang Giai đoạn 4 — Đánh giá thực nghiệm**, với khuyến nghị ưu tiên trong Giai đoạn 4: mở rộng mẫu challenge để tăng mẫu số đánh giá, bổ sung phân loại khả thi đường kiểm thử, và đối chiếu nguyên nhân gốc với mã nguồn đúng phiên bản.
