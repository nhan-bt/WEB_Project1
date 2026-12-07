# Báo cáo Giai đoạn 4 – Phần 1 (nhiệm vụ cuối): Regression Testing và Live Validation

Tài liệu khép lại Phần 1 bằng kiểm thử hồi quy và kiểm chứng trực tiếp (live), tích hợp bốn yêu cầu tái lập: Git Worktree, xác minh container, môi trường Python và reset dữ liệu. Thời điểm thực hiện: 2026-12-07. Mọi số liệu lấy trực tiếp từ lần chạy thực tế, không dùng số liệu báo cáo cũ.

## 1. Mục tiêu

Xác nhận rằng baseline đã đóng băng (commit `671cd52`, tag `stage4-experimental-baseline-v1`) chạy được và cho kết quả phát hiện lỗi ổn định, với quy trình tái lập rõ ràng về nguồn mã, image, môi trường và trạng thái dữ liệu.

## 2. Git Worktree (cô lập mã nguồn đóng băng)

Một git worktree ở chế độ detached được tạo tại đúng commit của tag baseline, tách biệt khỏi các thay đổi chưa commit của working tree chính:

```
git worktree add --detach <path> stage4-experimental-baseline-v1^{commit}   # HEAD = 671cd52
# ... chạy regression + live ...
git worktree remove --force <path>
```

Toàn bộ regression và live validation trong báo cáo này được chạy từ worktree đóng băng (trình thông dịch dùng venv của repo chính, thư mục làm việc là worktree ⇒ mã nguồn nạp từ bản đóng băng). Nhờ đó kết quả không bị ảnh hưởng bởi các sửa đổi chưa commit ngoài phạm vi.

## 3. Xác minh container

| Mục | Giá trị |
|---|---|
| Container | `juice-shop` (running) |
| Repository digest | `bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809` |
| Juice Shop version | `20.4.0-SNAPSHOT` |
| Port | `127.0.0.1:3000->3000` |
| Docker server | `29.9.1` |

Digest của image gắn với container trùng khớp digest baseline đã xác minh ở Phần 1 (pull-by-digest thành công). Image được dùng xuyên suốt là đúng một bản.

## 4. Môi trường Python

| Mục | Giá trị |
|---|---|
| Python | 3.14.3 |
| Trình thông dịch | `.venv/Scripts/python.exe` |
| Gói chính | pytest 9.2.0, httpx 0.28.1, fastapi 0.165.0, starlette 1.10.0, SQLAlchemy 2.1.9, pydantic 2.14.4, uvicorn 0.54.0, anyio 4.16.0 |
| Tổng số gói | 29 |

Chi tiết trong `environment_manifest.json`.

## 5. Reset dữ liệu

Cơ chế reset là `docker restart juice-shop` (cấu hình `reset.scope=suite` trong `targets/juiceshop.json`; executor tự reset trước mỗi lần chạy suite). Reset được xác minh tường minh: đăng ký một email marker trả HTTP 201; sau `docker restart`, đăng ký **lại cùng email** tiếp tục trả HTTP 201 ⇒ cơ sở dữ liệu đã bị đưa về trạng thái seed (nếu còn lưu sẽ trả 400). Kết quả: `RESET_VERIFIED = True`.

## 6. Regression Testing

Chạy toàn bộ bộ kiểm thử (`pytest -q`) từ worktree đóng băng:

| Phạm vi | passed | failed | skipped |
|---|---|---|---|
| Toàn bộ (worktree đóng băng) | 835 | 9 | 4 |
| Nhóm Juice Shop/EFSM (worktree) | 84 | 0 | — |
| Toàn bộ (working tree chính, tham chiếu) | 844 | 0 | 4 |

**Chín test fail đều thuộc BShop/core**, không có test nào thuộc phạm vi Juice Shop (target profile, assertion validator, compare challenges, pipeline). Nguyên nhân được xác minh: chúng PASS trong working tree chính nhưng FAIL trong worktree đóng băng, tức do **khác biệt giữa bản committed và working tree** — cụ thể các sửa đổi **chưa commit** (một dòng nới điều kiện thời gian trong `tests/test_api_test_executor.py`: `kind in {CONNECTION_ERROR, TIMEOUT}`; và bản `test_validation_results.json` gốc BShop đã căn chỉnh với generator/validator). Các sửa đổi này có từ trước, nằm ngoài phạm vi công việc Juice Shop/EFSM.

Kết luận hồi quy: **công việc Giai đoạn 3–4 (Juice Shop/EFSM) không gây hồi quy** (84/84 PASS trên mã nguồn đóng băng). Chi tiết và danh sách test trong `regression_results.json`.

## 7. Live Validation

Chạy pipeline live ba lần từ worktree đóng băng, mỗi lần executor tự reset bằng `docker restart`:

| Chỉ số | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| by_verdict | FAIL 8 / PASS 29 | FAIL 8 / PASS 29 | FAIL 8 / PASS 29 |
| faults_detected | 8 | 8 | 8 |
| controls_passed | 3/3 | 3/3 | 3/3 |

Ba lần cho **verdict giống hệt nhau** trên từng negative transition ⇒ kết quả tái lập được (tính xác định). Tám FAIL khớp chính xác baseline đã chuẩn hóa: 5 `SECURITY_PROPERTY_VIOLATION`, 1 `BUSINESS_LOGIC_VIOLATION`, 2 `ERROR_HANDLING_VIOLATION`; ba ca đối chứng âm PASS. Chi tiết trong `live_validation_results.json`.

## 8. Danh sách file tạo

`experiments/stage4/environment_manifest.json`, `regression_results.json`, `live_validation_results.json`, `stage4_part1_regression_live_report.md`. Không sửa mã lõi, oracle, ground truth hay mã nguồn hệ thống đích.

## 9. Hạn chế còn tồn tại

- Baseline committed (`671cd52`) **chưa tự-chứa cho regression đầy đủ** trên host này: 9 test BShop/core phụ thuộc các sửa đổi chưa commit ngoài phạm vi. Khuyến nghị (ngoài phạm vi nhiệm vụ này): commit phần căn chỉnh BShop còn tồn, hoặc regenerate baseline và nới điều kiện test thời gian, để commit baseline chạy sạch toàn bộ regression độc lập.
- Live validation phụ thuộc Docker Desktop đang chạy; trong môi trường này daemon thỉnh thoảng dừng giữa các phiên và cần khởi động lại thủ công.

## 10. Đánh giá mức độ hoàn thành

- **Git Worktree: COMPLETED** — tạo và dùng worktree đóng băng tại tag baseline; dọn sau khi xong.
- **Xác minh container: COMPLETED** — digest/version/trạng thái khớp baseline.
- **Môi trường Python: COMPLETED** — ghi nhận phiên bản và danh sách gói.
- **Reset dữ liệu: COMPLETED** — xác minh tường minh DB bị xóa sau `docker restart`.
- **Regression Testing: COMPLETED (có hạn chế ghi nhận)** — nhóm Juice Shop/EFSM 0 regression; 9 fail BShop/core được truy nguyên là delta committed-vs-working-tree ngoài phạm vi.
- **Live Validation: COMPLETED** — 3 lần tái lập giống hệt, khớp baseline chuẩn hóa.

Với nhiệm vụ cuối này hoàn tất, **Giai đoạn 4 – Phần 1** (cố định baseline, chuẩn hóa finding, regression và live validation) được xem là **COMPLETED**, kèm một hạn chế đã ghi nhận về tính tự-chứa của commit baseline đối với bộ test BShop/core.
