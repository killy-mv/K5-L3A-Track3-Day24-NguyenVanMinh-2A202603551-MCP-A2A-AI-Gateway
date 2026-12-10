# Báo cáo Day 26 · Track 3 · Nguyen Van Minh · 2A202603551

## 0. Dự đoán trước thí nghiệm

Baseline phát triển CP3: 379 requests, 100 case, 0 retries, 0 gateway fallback, fault rate 0. Hai lần chạy cp2-development và cp3-development là kiểm tra phát triển, không phải ba điều kiện thí nghiệm chính thức.

Giữ nguyên code và RetryPolicy: tối đa 3 attempts (2 retries), backoff 0,5 và 1 giây, jitter 25%, timeout 60 giây. Với xác suất lỗi độc lập p, số retry kỳ vọng là 379 × (p + p²), số lần hết retry kỳ vọng là 379 × p³.

| Điều kiện | Retries dự đoán | Fallback cases dự đoán |
|---|---:|---:|
| fault=0 | 0 | 0 |
| fault=0.05 | 20 | 0 |
| fault=0.2 | 91 | 3 |

Đây là dự đoán điểm; số request có thể giảm khi một case fallback sớm. Lỗi tiêm ngẫu nhiên nên kết quả có thể lệch. Không có cache hit dự kiến; server_calls = requests + retries.

## 1. Thí nghiệm độ bền

Chưa chạy.

## 2. Naive so với resilient

Chưa chạy.

## 5. Ghi nhận hỗ trợ

ChatGPT hỗ trợ khảo sát repository, triển khai workflow và thiết kế, thực thi thí nghiệm; tài liệu sử dụng: README, GUIDE, RULES, RUBRIC, resilience.py. Kết quả đo được sinh bởi chương trình chạy trên máy local.

