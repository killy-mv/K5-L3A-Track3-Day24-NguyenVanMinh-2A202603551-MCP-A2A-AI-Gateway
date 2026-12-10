# Bonus Day 26 · MCP Apps và AG-UI

Hai demo độc lập với submission chính. Chạy từ root repo, trong virtual environment:

```bash
python -m pip install -e ".[dev,advanced]"
python -m pytest -q advanced
```

## MCP Apps: case-review

Yêu cầu đã chạy day26 run, có outputs và trace. Server review chỉ đọc các artifact này, không gọi Evidence Gateway.

```bash
python -m advanced.mcp_apps.server --stdio
# Hoặc server MCP qua HTTP:
python -m advanced.mcp_apps.server --port 8765
```

Để dùng host demo riêng (không chạy đồng thời lệnh HTTP trên cùng cổng):

```bash
python -m uvicorn advanced.mcp_apps.host:app --host 127.0.0.1 --port 8765
```

Mở http://127.0.0.1:8765, chọn case 001, 007, 021. Case 021 có data conflict; chọn DATA_CONFLICT, bấm Flag case hai lần. Chỉ một dòng được lưu tại review/flags.jsonl. Tool review_case và resource đăng ký bằng MCP Apps extension chính thức, host dùng MCP Client in-process, iframe sandbox và JSON-RPC postMessage protocol 2026-01-26. Flag tool quảng bá visibility app; demo host chỉ cho iframe gọi flag trên case đang mở. Host tự viết, không phải ChatGPT hoặc ext-apps basic-host. Đây là demo localhost, không phải dịch vụ xác thực production.

Test in-process kiểm metadata, MIME, evidence linkage/unlinked, traversal, reason code, list tools, idempotency và output bất biến. Không commit review/flags.jsonl.

Ảnh thực tế: [001](screenshots/mcp-review-001.png), [007](screenshots/mcp-review-007.png), [021 và flag](screenshots/mcp-review-021.png).

## AG-UI: điều tra và chat

Cấu hình MCP_ENDPOINT trong .env phù hợp với cổng Evidence Gateway. Ví dụ máy này dùng 56616; có thể đổi theo môi trường:

```bash
# Terminal 1, dừng server cũ trước
day26 mock-server --port 56616 --fault-rate 0.05
# Terminal 2
python -m uvicorn advanced.ag_ui.server:app --host 127.0.0.1 --port 8766
```

Mở http://127.0.0.1:8766. Chọn case, Investigate; quan sát timeline, tool calls và retries. Chọn câu hỏi Hoàn bao nhiêu?, Ai chịu trách nhiệm? hoặc Bằng chứng nào? rồi Ask. Chat trả lời từ output của thread, không gọi MCP lại. Nếu chưa thấy retry, thử case khác vì fault injection ngẫu nhiên. Demo ghi traces/agui-trace.jsonl, không sửa trace/output nộp bài.

Server dùng ag-ui-protocol EventEncoder, POST RunAgentInput, SSE, queue, ObservingGateway và ObservingTrace. Tool result chỉ gửi domain, ref, found và số retry; không gửi payload nguồn. Frontend parse SSE và áp dụng các JSON Patch add timeline/replace output/status. Task được hủy nếu client ngắt stream. Thread state lưu RAM; demo local xử lý tuần tự, không có authentication hoặc persistence production.

Test chạy workflow thật với mock transport xác định, kiểm thứ tự tool/step/text/run, replay patch, chat và lỗi solver; fixture nằm trong thư mục tạm, không dùng ref test cho submission.

Ảnh demo [timeline + chat + retry](screenshots/agui-retry-chat.png). Case 021 chạy trên Evidence Gateway fault=0.05, 5 logical calls, 1 retry và trả kết quả 14,10 BRL; không thay đổi kết quả đo CP4.

Sau demo, restart Evidence Gateway fault=0 nếu tiếp tục bài chính.
