# Báo cáo nghiệm thu baseline — Giai đoạn 4, Phần 1

Tài liệu nghiệm thu baseline thực nghiệm của Giai đoạn 4 (Phần 1), đối chiếu trực tiếp với danh mục tiêu chí. Mọi kết quả lấy từ lần chạy thực tế ngày 2026-12-07 trên hệ thống đích đã cố định phiên bản; không dùng số liệu báo cáo cũ. Baseline: commit `671cd52`, tag `stage4-experimental-baseline-v1`.

## Bảng nghiệm thu

| # | Tiêu chí | Trạng thái | Bằng chứng |
|---|---|---|---|
| 1 | Tạo Git Worktree thực nghiệm sạch | ĐẠT | `git worktree add --detach <path> stage4-experimental-baseline-v1^{commit}` → HEAD `671cd52`, working tree sạch; regression + live chạy từ worktree; dọn bằng `git worktree remove --force`. Xem `environment_manifest.json/git_worktree`. |
| 2 | Xác minh container dùng đúng image | ĐẠT | Container `juice-shop` chạy với repo digest `sha256:877fc77b…`, version `20.4.0-SNAPSHOT`, Docker 29.9.1; digest trùng baseline đã xác minh (pull-by-digest). Xem `environment_manifest.json/container`, `baseline_verification.md`. |
| 3 | Ghi nhận môi trường và phiên bản thư viện | ĐẠT | Python 3.14.3; pytest 9.2.0, httpx 0.28.1, fastapi 0.165.0, starlette 1.10.0, SQLAlchemy 2.1.9, pydantic 2.14.4, uvicorn 0.54.0, anyio 4.16.0 (29 gói). Xem `environment_manifest.json/python`. |
| 4 | Kiểm chứng cơ chế reset Juice Shop | ĐẠT | `docker restart juice-shop` → đăng ký lại email marker trả HTTP 201 ⇒ DB xóa về seed (`RESET_VERIFIED=True`). Xem `environment_manifest.json/data_reset`. |
| 5 | Chạy toàn bộ regression test | ĐẠT (có hạn chế ghi nhận) | Worktree đóng băng: 835 passed / 9 failed / 4 skipped; nhóm Juice Shop/EFSM 84/84 PASS (0 regression). 9 fail đều BShop/core do delta chưa commit ngoài phạm vi (main tree 844 passed). Xem `regression_results.json`. |
| 6 | Chạy 4 live test | ĐẠT | `JUICE_SHOP_URL=… pytest tests/test_juiceshop_live.py` → **4 passed / 0 failed** (dựng phiên actor, probe, IDOR quan sát được, không rò rỉ bí mật). Xem `live_integration_tests.json`. |
| 7 | Chạy lại pipeline và đối chiếu 37 test case | ĐẠT | Chạy lại pipeline trên worktree đóng băng, đối chiếu từng test_case_id với baseline đã committed: **37/37 khớp, 0 sai khác** (8 FAIL / 29 PASS). Xem `test_case_reconciliation.json`. |
| 8 | Tạo báo cáo nghiệm thu baseline | ĐẠT | Chính tài liệu này, cùng `stage4_part1_report.md` và `stage4_part1_regression_live_report.md`. |

## Tổng hợp kết quả phát hiện lỗi tại baseline

- 37 test case tự sinh: 8 FAIL, 29 PASS, 0 INCONCLUSIVE (tái lập giống hệt qua nhiều lần chạy và qua đối chiếu 37/37 ca).
- Phân loại 8 FAIL: 5 `SECURITY_PROPERTY_VIOLATION`, 1 `BUSINESS_LOGIC_VIOLATION`, 2 `ERROR_HANDLING_VIOLATION`; 3 ca đối chứng âm PASS.
- Nguyên nhân gốc: 8 giả thuyết giữ riêng từng vector ở mức `BEHAVIOR_SUPPORTED` (0 `SOURCE_CONFIRMED`); 8 FAIL không đồng nghĩa 8 lỗ hổng độc lập.

## Kết luận nghiệm thu

Tám trên tám tiêu chí **ĐẠT**. Một hạn chế được ghi nhận ở tiêu chí 5: commit baseline chưa tự-chứa cho toàn bộ bộ test BShop/core trên host này (9 test phụ thuộc sửa đổi chưa commit ngoài phạm vi; không ảnh hưởng phạm vi Juice Shop/EFSM, vốn 0 regression). Baseline thực nghiệm Giai đoạn 4 – Phần 1 được **nghiệm thu**; quy trình tái lập (worktree đóng băng, image cố định bằng digest, môi trường Python ghi nhận, reset xác minh) đầy đủ cho các phần đánh giá định lượng tiếp theo.

## Danh sách artifact nghiệm thu (`experiments/stage4/`)

`baseline_manifest.json`, `environment_manifest.json`, `normalized_findings.json`, `finding_classification_summary.json`, `severity_assessment.json`, `root_cause_analysis.json`, `regression_results.json`, `live_integration_tests.json`, `test_case_reconciliation.json`, `live_validation_results.json`, `baseline_verification.md`, `stage4_part1_report.md`, `stage4_part1_regression_live_report.md`, `baseline_acceptance_report.md`.
