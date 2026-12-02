# Báo cáo Giai đoạn 4 – Phần 1: Chuẩn hóa baseline và kết quả phát hiện lỗi

## 1. Mục tiêu

Phần 1 của Giai đoạn 4 thực hiện hai nhiệm vụ chuẩn bị cho đánh giá thực nghiệm định lượng: (1) cố định phiên bản mã nguồn và Docker image làm baseline tái lập được; (2) chuẩn hóa tập finding theo loại finding, mức nghiêm trọng (severity), độ tin cậy (confidence) và nguyên nhân gốc (root cause). Phạm vi giới hạn ở hai nhóm lỗi `LIMITS_AUTHORIZATION` và `STATE_RESOURCE_LIFECYCLE`; không mở rộng sang PathContext, Coverage Analyzer, benchmark, ablation hay so sánh công cụ.

## 2. Hiện trạng trước khi thực hiện

Giai đoạn 3 hoàn thành tại commit `3161b6b` với 37 test case tự sinh (26 dương, 11 âm), 29 PASS và 8 FAIL, 0 INCONCLUSIVE. Tám test case FAIL trước đây được tổng hợp chung dưới nhãn "phát hiện lỗi" (`faults_detected = 8`) mà chưa phân tách thành các loại finding khác nhau (vi phạm bảo mật, sai lệch nghiệp vụ, sai lệch xử lý lỗi). Severity được gán theo ánh xạ sơ bộ từ nhóm vi phạm, chưa dựa hoàn toàn trên tác động đã xác minh; đặc biệt *Admin Registration* ở mức CRITICAL và các vector BOLA đồng mức HIGH. Số liệu này chỉ là tham chiếu và đã được kiểm tra lại trực tiếp từ artifact trước khi dùng làm baseline.

## 3. Kết quả xác minh Git baseline

HEAD xác minh trực tiếp là `3161b6b92155ebbbb18fad2d4c52010482182914` trên nhánh `experiment/efsm-fault-injection`. Commit hoàn thành Giai đoạn 3 được xác định là `3161b6b` (căn cứ thông điệp commit và nội dung). Giả định ban đầu rằng `b8dce9c` là commit hoàn thành Giai đoạn 3 bị bác bỏ: `b8dce9c` là commit báo cáo mở rộng, nằm trước `3161b6b`. Working tree chứa các thay đổi chưa commit **ngoài phạm vi** (thư mục `experiments/FI-*`, `experiments/after_fix*`, `test_online_shop.db`, `test_validation_results.json` gốc, `tests/test_api_test_executor.py`); các mục này được giữ nguyên, không đưa vào staging. Baseline Giai đoạn 4 được cô lập trong một commit riêng chỉ gồm `experiments/stage4/` và cập nhật tài liệu tái lập, kèm tag `stage4-experimental-baseline-v1`.

## 4. Kết quả xác minh Docker image

Image `bkimminich/juice-shop:latest`, Juice Shop `20.4.0-SNAPSHOT`, port `127.0.0.1:3000`. Image ID (config) và repository digest (manifest) được Docker báo cùng giá trị `sha256:877fc77b…` trên host này. Việc chạy `docker pull bkimminich/juice-shop@sha256:877fc77b…` resolve thành công trên `docker.io` xác nhận đây là repository digest hợp lệ, dùng được cho tái lập, và trùng khớp giá trị ghi trong báo cáo Giai đoạn 3. Container đã tồn tại ở trạng thái dừng và được khởi động lại bằng `docker start` để không làm mất dữ liệu. Chi tiết trong `baseline_verification.md` và `baseline_manifest.json`.

## 5. Phương pháp chuẩn hóa finding

Mỗi test case âm được truy vết từ security rule → negative transition → đường kiểm thử → test case → kết quả thực thi → kết quả assertion → finding → giả thuyết nguyên nhân gốc. Dữ kiện (verdict, mã HTTP, bằng chứng tiền/hậu điều kiện) lấy trực tiếp từ `test_validation_results.json` và `test_execution_results.json`; phán đoán phân loại (finding type, severity, confidence, root cause) là bước chuẩn hóa chuyên gia, có lý do kèm theo. Mỗi FAIL được xếp vào một trong các loại: `SECURITY_PROPERTY_VIOLATION`, `BUSINESS_LOGIC_VIOLATION`, `ERROR_HANDLING_VIOLATION`, `TECHNICAL_ERROR`, `INCONCLUSIVE`. HTTP 500 từ hệ thống đích **không** được coi là `TECHNICAL_ERROR` của công cụ. Verdict của test case và loại finding được giữ phân biệt: một test case có thể FAIL do vi phạm đặc tả xử lý lỗi mà không phải lỗ hổng bảo mật.

## 6. Kết quả phân loại từng finding

Tám test case FAIL được phân loại: **5** `SECURITY_PROPERTY_VIOLATION`, **1** `BUSINESS_LOGIC_VIOLATION` (checkout giỏ rỗng), **2** `ERROR_HANDLING_VIOLATION` (HTTP 500 trên tài nguyên không tồn tại), **0** `TECHNICAL_ERROR`, **0** `INCONCLUSIVE`. Ngoài ra có **3** ca đối chứng âm PASS (hệ thống chặn đúng). Chi tiết ở Bảng 2 và `normalized_findings.json`.

## 7. Đánh giá severity và confidence

Severity được đánh giá lại theo tác động đã xác minh, tách khỏi confidence. Hai thay đổi đáng chú ý: *Admin Registration* hạ từ CRITICAL xuống HIGH (role đặc quyền được lưu bền vững trong JWT đã xác minh, nhưng khả năng thực hiện hành động quản trị thực tế chưa xác minh độc lập); *View Basket* hạ từ HIGH xuống MEDIUM (lộ nội dung giỏ — độ nhạy trung bình). Các vector BOLA được đánh giá riêng: đọc = MEDIUM, ghi và xóa = HIGH. Hai trường hợp HTTP 500 và checkout rỗng ở mức LOW. Confidence của các vi phạm có hậu điều kiện xác minh là HIGH; hai trường hợp HTTP 500 là MEDIUM (chỉ sai mã trạng thái, chưa chứng minh tác động bảo mật). Không sử dụng điểm CVSS giả định. Căn cứ chi tiết trong `severity_assessment.json`.

## 8. Phân tích nguyên nhân gốc

Tám test case FAIL **không** tương ứng tám lỗ hổng độc lập. Tám giả thuyết nguyên nhân gốc được giữ **riêng từng vector** (không gom) và đều ở trạng thái `BEHAVIOR_SUPPORTED` (được hỗ trợ bởi hành vi quan sát qua API), **không** có nguyên nhân nào ở trạng thái `SOURCE_CONFIRMED` do chưa đối chiếu mã nguồn Juice Shop đúng phiên bản trong Phần 1. Ba vector BOLA (RC-01/02/03) *có thể* cùng một nguyên nhân (thiếu kiểm soát truy cập mức đối tượng) và hai lỗi HTTP 500 (RC-07/08) *có thể* cùng một nguyên nhân (thiếu nhánh xử lý "không tìm thấy"); nếu gom theo cơ chế giả định chưa xác minh thì còn khoảng 5 nhóm. Việc gom chỉ được thực hiện khi có xác minh ở tầng mã nguồn. Chi tiết trong `root_cause_analysis.json`.

## 9. So sánh trước và sau chuẩn hóa

Xem Bảng 4. Verdict, số PASS/FAIL và ground truth không thay đổi; chuẩn hóa chỉ làm rõ cấu trúc phân loại phía sau cùng một tập kết quả.

## 10. Kết quả kiểm tra

Các artifact JSON mới được kiểm tra tính hợp lệ cú pháp và được sinh trực tiếp từ `test_validation_results.json` (không hardcode số liệu). Số liệu tổng hợp trong `finding_classification_summary.json` được tính từ dữ liệu thực tế. Verdict trước và sau chuẩn hóa được đối chiếu: không có finding hay bằng chứng nào bị mất, không có verdict nào bị thay đổi. Các bài kiểm thử đơn vị liên quan đến validator và đối chiếu ground truth được chạy trong phạm vi cần thiết (xem mục 13). Git diff đã được rà soát và không chứa JWT, mật khẩu hay database tạm trong phần đưa vào baseline.

## 11. Danh sách file được tạo hoặc thay đổi

Tạo mới trong `experiments/stage4/`: `baseline_manifest.json`, `normalized_findings.json`, `finding_classification_summary.json`, `severity_assessment.json`, `root_cause_analysis.json`, `baseline_verification.md`, `stage4_part1_report.md`. Cập nhật tài liệu tái lập: `juiceshop/README.md`, `juiceshop/SUMMARY.md` (bổ sung pull theo digest cố định). Không sửa mã lõi, không sửa oracle, không sửa mã nguồn Juice Shop/BShop.

## 12. Hạn chế còn tồn tại

- Nguyên nhân gốc chưa được xác minh ở tầng mã nguồn (không đối chiếu mã Juice Shop đúng phiên bản); mọi nguyên nhân ở mức `BEHAVIOR_SUPPORTED`.
- *Admin Registration*: xác minh role đặc quyền được lưu (JWT), nhưng chưa chứng minh năng lực thực hiện hành động quản trị thực tế; tác động leo thang để ở mức tiềm năng.
- *Payback Time*: xác minh đơn tổng-âm được tạo, nhưng chưa xác minh số dư tài khoản thực tế tăng.
- Khả năng rò rỉ thông tin qua trang lỗi HTTP 500 chưa được đánh giá.
- Container tại thời điểm khảo sát đang dừng; phần kiểm tra này không yêu cầu chạy lại toàn bộ pipeline live (thuộc phần sau của Giai đoạn 4).

## 13. Đánh giá mức độ hoàn thành nhiệm vụ

- **Nhiệm vụ 1 (cố định commit và Docker image): COMPLETED.** Xác định đúng commit hoàn thành Giai đoạn 3 (`3161b6b`, bác bỏ giả định `b8dce9c`); xác minh repository digest bằng pull-by-digest; cung cấp lệnh tái lập cố định bằng digest; tạo `baseline_manifest.json` kèm checksum; không làm mất thay đổi hiện có. Commit baseline + tag được tạo cục bộ, không push.
- **Nhiệm vụ 2 (chuẩn hóa finding/severity/root cause): COMPLETED.** Toàn bộ 8 FAIL được kiểm tra lại từ artifact và phân loại; phân biệt vi phạm bảo mật / sai lệch nghiệp vụ / sai lệch xử lý lỗi; hai trường hợp HTTP 500 phân loại `ERROR_HANDLING_VIOLATION`; severity có căn cứ và tách khỏi confidence; phân biệt tác động đã xác minh và tiềm năng; nguyên nhân gốc ở mức `BEHAVIOR_SUPPORTED` (không bịa `SOURCE_CONFIRMED`); verdict và ground truth không bị làm sai lệch.

Toàn bộ Phần 1 **không** được tuyên bố hoàn thành đầy đủ: nhiệm vụ regression và live test toàn diện được thực hiện ở phần tiếp theo của Giai đoạn 4.

---

## Bảng 1 – Baseline thực nghiệm

| Thành phần | Trước chuẩn hóa | Sau chuẩn hóa | Trạng thái xác minh |
|---|---|---|---|
| Git branch | `experiment/efsm-fault-injection` | như trước | VERIFIED |
| Git commit | `3161b6b` (HEAD) | commit baseline GĐ4 (xem tag) | VERIFIED (HEAD); PENDING (ghi SHA tự tham chiếu) |
| Git tag | — | `stage4-experimental-baseline-v1` | CREATED (local) |
| Docker image | `bkimminich/juice-shop:latest` | như trước, cố định bằng digest | VERIFIED |
| Docker digest | `sha256:877fc77b…` (ghi trong báo cáo GĐ3) | `sha256:877fc77b…` (RepoDigest đã xác minh pull) | VERIFIED |
| Juice Shop version | `20.4.0-SNAPSHOT` | như trước | VERIFIED |
| Working tree | có thay đổi ngoài phạm vi | giữ nguyên, không stage | DOCUMENTED |

## Bảng 2 – Chuẩn hóa từng finding

| Finding | Negative transition | Verdict | Loại finding | Severity cũ | Severity mới | Confidence | Bằng chứng |
|---|---|---|---|---|---|---|---|
| JS-F001 | NT_REGISTER_PRIVILEGED | FAIL | SECURITY_PROPERTY_VIOLATION | CRITICAL | HIGH | HIGH | response role=admin + JWT role=admin (persisted) |
| JS-F002 | NT_VIEW_FOREIGN_BASKET | FAIL | SECURITY_PROPERTY_VIOLATION | HIGH | MEDIUM | HIGH | response $.data.id == victim.bid (HTTP 200) |
| JS-F003 | NT_MODIFY_FOREIGN_ITEM | FAIL | SECURITY_PROPERTY_VIOLATION | HIGH | HIGH | HIGH | postcondition giỏ victim quantity==3 |
| JS-F004 | NT_DELETE_FOREIGN_ITEM | FAIL | SECURITY_PROPERTY_VIOLATION | HIGH | HIGH | HIGH | postcondition item absent khỏi giỏ victim |
| JS-F005 | NT_NEGATIVE_QTY | FAIL | SECURITY_PROPERTY_VIOLATION | HIGH | HIGH | HIGH | postcondition quantity<0; đơn tổng-âm trong order-history |
| JS-F006 | NT_CHECKOUT_EMPTY | FAIL | BUSINESS_LOGIC_VIOLATION | LOW | LOW | HIGH | precondition giỏ rỗng; postcondition đơn (totalPrice 0) được tạo |
| JS-F007 | NT_UPDATE_NONEXISTENT_ITEM | FAIL | ERROR_HANDLING_VIOLATION | LOW | LOW | MEDIUM | HTTP 500 (kỳ vọng 404); hậu điều kiện không đổi |
| JS-F008 | NT_ADD_NONEXISTENT_PRODUCT | FAIL | ERROR_HANDLING_VIOLATION | LOW | LOW | MEDIUM | HTTP 500 (kỳ vọng 404); hậu điều kiện không đổi |
| (đối chứng) | NT_ADD_FOREIGN_BASKET | PASS | NEGATIVE_CONTROL_PASS | — | — | — | 401; giỏ victim không đổi |
| (đối chứng) | NT_ADD_OVER_LIMIT | PASS | NEGATIVE_CONTROL_PASS | — | — | — | 400; giỏ không đổi |
| (đối chứng) | NT_DELETE_NONEXISTENT_ITEM | PASS | NEGATIVE_CONTROL_PASS | — | — | — | 404 lịch sự |

## Bảng 3 – Phân tích nguyên nhân gốc

| Root cause ID | Finding liên quan | Giả thuyết nguyên nhân | Bằng chứng hành vi | Bằng chứng mã nguồn | Trạng thái |
|---|---|---|---|---|---|
| RC-01 | NT_VIEW_FOREIGN_BASKET | Thiếu object-level authz khi ĐỌC giỏ | 200 + trả giỏ victim | — | BEHAVIOR_SUPPORTED |
| RC-02 | NT_MODIFY_FOREIGN_ITEM | Thiếu object-level authz khi GHI dòng giỏ | 200 + giỏ victim đổi | — | BEHAVIOR_SUPPORTED |
| RC-03 | NT_DELETE_FOREIGN_ITEM | Thiếu object-level authz khi XÓA dòng giỏ | 200 + item victim mất | — | BEHAVIOR_SUPPORTED |
| RC-04 | NT_REGISTER_PRIVILEGED | Mass assignment trường `role` | role=admin persisted (JWT) | — | BEHAVIOR_SUPPORTED |
| RC-05 | NT_NEGATIVE_QTY | PUT không áp cận dưới số lượng | quantity<0 được lưu | — | BEHAVIOR_SUPPORTED |
| RC-06 | NT_CHECKOUT_EMPTY | Thiếu điều kiện tiên quyết checkout | đơn rỗng được tạo | — | BEHAVIOR_SUPPORTED |
| RC-07 | NT_UPDATE_NONEXISTENT_ITEM | Thiếu xử lý not-found (PUT) | 500 thay vì 404 | — | BEHAVIOR_SUPPORTED |
| RC-08 | NT_ADD_NONEXISTENT_PRODUCT | Thiếu xử lý not-found (ADD) | 500 thay vì 404 | — | BEHAVIOR_SUPPORTED |

Ghi chú: RC-01/02/03 có thể cùng một nguyên nhân (object-level authz) và RC-07/08 có thể cùng một nguyên nhân (not-found handling); nếu gom theo cơ chế giả định chưa xác minh → ~5 nhóm. Không gom khi chưa có `SOURCE_CONFIRMED`.

## Bảng 4 – So sánh trước và sau

| Chỉ số | Trước | Sau | Giải thích |
|---|---|---|---|
| Tổng test case | 37 | 37 | Không đổi |
| PASS | 29 | 29 | Không đổi (26 dương + 3 đối chứng âm) |
| FAIL | 8 | 8 | Không đổi |
| INCONCLUSIVE | 0 | 0 | Không đổi |
| Vi phạm thuộc tính bảo mật | 8 (gộp chung) | 5 | Tách riêng theo loại finding |
| Sai lệch logic nghiệp vụ | 0 (không phân biệt) | 1 | Checkout giỏ rỗng |
| Sai lệch xử lý lỗi | 0 (không phân biệt) | 2 | Hai trường hợp HTTP 500 |
| Lỗi kỹ thuật | 0 | 0 | HTTP 500 của đích không tính là lỗi công cụ |
| Nhóm nguyên nhân giả định | 5 | 8 (≈5 nếu gom chưa xác minh) | Giữ riêng từng vector, không gom khi chưa xác minh mã nguồn |
| Nguyên nhân gốc xác minh từ mã nguồn | 0 | 0 | Chưa đối chiếu mã nguồn trong Phần 1 |
