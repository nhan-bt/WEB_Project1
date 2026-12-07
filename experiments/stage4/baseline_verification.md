# Xác minh baseline Giai đoạn 4 – Phần 1

Tài liệu ghi lại kết quả xác minh trực tiếp (không dựa số liệu báo cáo cũ) đối với trạng thái Git và Docker image làm baseline thực nghiệm. Thời điểm xác minh: 2026-12-02.

## 1. Git

| Mục | Giá trị xác minh |
|---|---|
| Branch | `experiment/efsm-fault-injection` |
| HEAD khi khảo sát | `3161b6b92155ebbbb18fad2d4c52010482182914` |
| Commit hoàn thành Giai đoạn 3 | `3161b6b` — thông điệp "Complete Stage 3: evidence-based verdicts, state/lifecycle faults, honest ground truth" |
| Commit `b8dce9c` | "Add Vietnamese report for Juice Shop expansion parts 1, 3, 4, 5" — là commit báo cáo mở rộng, **không** phải commit hoàn thành Giai đoạn 3 (bác bỏ giả định ban đầu) |
| Working tree | Có thay đổi chưa commit **ngoài phạm vi** nhiệm vụ: `experiments/FI-*`, `experiments/after_fix*`, `test_online_shop.db`, `test_validation_results.json` (gốc BShop), `tests/test_api_test_executor.py`. Các mục này được **giữ nguyên, không stage** |

Baseline Giai đoạn 4 được tạo bằng một commit riêng chỉ chứa `experiments/stage4/` cùng cập nhật tài liệu tái lập; SHA của commit baseline tra qua tag `stage4-experimental-baseline-v1` (không ghi vào file nằm trong chính commit đó để tránh tự tham chiếu).

## 2. Docker image

| Mục | Giá trị xác minh |
|---|---|
| Repository | `bkimminich/juice-shop` |
| Tag | `latest` |
| Image ID (config digest) | `sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809` |
| Repository digest (manifest) | `bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809` |
| Juice Shop version | `20.4.0-SNAPSHOT` |
| Port | `127.0.0.1:3000->3000` |
| Reset | `docker restart juice-shop` (reset scope=suite trong `targets/juiceshop.json`) |

**Phân biệt Image ID và RepoDigest.** Trên host này, `docker images --digests` báo cột DIGEST và IMAGE ID có cùng giá trị `877fc77b…` — hiện tượng bất thường (thường khác nhau). Để xác định `877fc77b…` có phải repository digest hợp lệ (không phải chỉ là config id cục bộ), đã chạy:

```
docker pull bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809
→ Digest: sha256:877fc77b...; Status: Image is up to date
```

Lệnh resolve thành công trên `docker.io` ⇒ `877fc77b…` **là repository (manifest) digest hợp lệ**, dùng được để tái lập. Giá trị này **trùng khớp** digest ghi trong báo cáo Giai đoạn 3.

## 3. Lệnh tái lập cố định phiên bản

```powershell
docker pull bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809
docker run -d --name juice-shop -p 127.0.0.1:3000:3000 bkimminich/juice-shop@sha256:877fc77b12d72b42e486eb09b6b1711cc56514306d92006b284e7e7cf076a809
```

Container `juice-shop` đã tồn tại tại thời điểm khảo sát (ở trạng thái dừng); đã dùng `docker start` thay vì tạo mới để **không làm mất** container/volume hiện có. Lệnh `docker run @digest` ở trên dành cho môi trường chưa có container.

## 4. Checksum artifact

SHA-256 của các artifact thực nghiệm (model, rules, mapping, paths, cases, execution/validation results, ground truth, comparison, generate_cases.py, compare_challenges.py) được lưu trong `baseline_manifest.json → artifact_checksums_sha256`, cho phép phát hiện thay đổi ngoài ý muốn.
