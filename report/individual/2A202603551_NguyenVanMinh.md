# Báo cáo Day 26 · Track 3 · Nguyen Van Minh · 2A202603551

Fork: https://github.com/killy-mv/K5-L3A-Track3-Day24-NguyenVanMinh-2A202603551-MCP-A2A-AI-Gateway

Commit workflow đã đo: `7fc05b88cd1fedd8fe127b27e2fa6857703a1cf1`.

## 0. Dự đoán trước thí nghiệm

Commit dự đoán: `7fc05b88cd1fedd8fe127b27e2fa6857703a1cf1` (2026-12-10 11:27:58 UTC+7).

Baseline phát triển CP3: 379 requests, 100 case, 0 retries, 0 gateway fallback, fault rate 0. Hai lần chạy cp2-development và cp3-development là kiểm tra phát triển, không phải ba điều kiện thí nghiệm chính thức.

Giữ nguyên code và RetryPolicy: tối đa 3 attempts (2 retries), backoff 0,5 và 1 giây, jitter 25%, timeout 60 giây. Với xác suất lỗi độc lập p, số retry kỳ vọng là 379 × (p + p²), số lần hết retry kỳ vọng là 379 × p³.

| Điều kiện | Retries dự đoán | Fallback cases dự đoán |
|---|---:|---:|
| fault=0 | 0 | 0 |
| fault=0.05 | 20 | 0 |
| fault=0.2 | 91 | 3 |

Đây là dự đoán điểm; số request có thể giảm khi một case fallback sớm. Lỗi tiêm ngẫu nhiên nên kết quả có thể lệch. Không có cache hit dự kiến; server_calls = requests + retries.

## 1. Thí nghiệm độ bền

Ba lần chạy chính thức trên 100 case, cùng workflow SHA d9bbb1b2dc61, mỗi lần khởi động lại MCP server với fault rate tương ứng, latency 0 ms. Không đổi code và không chọn lại kết quả sau khi xem số liệu. Số liệu lấy trực tiếp từ results/runs.csv.

| note | workflow_sha | requests | server_calls | retries | failures | fallback_cases |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | d9bbb1b2dc61 | 379 | 379 | 0 | 0 | 0 |
| fault=0.05 | d9bbb1b2dc61 | 379 | 396 | 17 | 0 | 0 |
| fault=0.2 | d9bbb1b2dc61 | 379 | 479 | 100 | 0 | 0 |

Thời điểm ghi kết quả (UTC): 04:28:28, 04:28:59, 04:30:30 ngày 10/12/2026, đều sau commit dự đoán lúc 04:27:58 UTC.

- Fault 0: 0 retry và 0 fallback, đúng dự đoán.
- Fault 0.05: 17 retry thay vì 20 (lệch -3), không fallback, 396 server_calls so với 379 requests (+17, +4,49%).
- Fault 0.2: 100 retry thay vì 91 (lệch +9), 479 server_calls so với 379 requests (+100, +26,39%). Không có fallback thay vì 3 case dự đoán, do lần chạy ngẫu nhiên này không gặp chuỗi 3 lỗi liên tiếp trên cùng request. Không khẳng định mọi lần chạy ở fault 0.2 đều không fallback.
- Cả ba điều kiện đều có 100 output hợp lệ, 1255 trace events, 0 failures. Không có case fallback ở fault 0.2; 9 case thiếu evidence do dữ liệu nguồn không có đơn hàng không phải gateway fallback.
- Server_calls = requests + retries do không có cache hit trong workflow hiện tại. Mỗi lỗi tạm thời được retry với exponential backoff và jitter, giới hạn 3 attempts; nếu hết retry thì CLI tạo insufficient_evidence, không suy đoán. Cache/idempotency tránh gọi trùng khi có cùng case_id, tool và arguments.
- Lần final sau thí nghiệm đã khởi động lại server fault=0 và ghi 379 requests, 379 server_calls, 0 retries, 0 failures, 0 fallback; lý do là phục hồi output dùng để đóng gói. Hai lần cp2-development và cp3-development được giữ nguyên như lịch sử phát triển.

## 2. Naive so với resilient (day26 simulate)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Trong transient_timeout, naive crash sau 2 calls, resilient hoàn thành sau 3 calls nhờ 1 retry. Trong server_503_twice, naive crash sau 1 call, resilient hoàn thành sau 4 calls nhờ 2 retries. Trong duplicate_calls, cả hai hoàn thành nhưng resilient chỉ gọi nguồn 2 lần thay vì 5 lần (giảm 3 calls, 60%) do idempotency key theo case, tool và arguments; 3 lần trùng được dedup. Full_outage cho thấy giới hạn chịu lỗi: naive crash, resilient trả fallback sau 4 calls tổng cộng và 2 retries. Not_found và bad_response không retry, trả fallback an toàn. LLM failover/rule fallback trong bảng là mô phỏng riêng; workflow chính không sử dụng LLM. 

## 3. Phân tích 3 case (lần final CP5, fault=0)

### 3.1 L3A_MOCK_007 — insufficient_evidence

Khách nói đã trả tiền nhưng không nhận được thông tin về đơn. Order agent truy vấn order theo referenced_order_ids; MCP trả found=false. Đây là evidence của sự vắng mặt ở hệ thống nguồn, không chứng minh khách nói sai.

- order-agent / get_order: `ev_MOCK_G1AuWgjPbroxD2JLIZZ2JQl7U4D0Wi2S`

Coordinator dừng trước khi giao các nhánh khác. Verifier xác nhận ref thuộc case; kết luận insufficient_evidence, needs_investigation, confidence 0,2, refund 0 BRL, nguyên nhân ORDER_NOT_FOUND, party unknown. Không tính case này là gateway fallback.

### 3.2 L3A_MOCK_021 — xung đột dữ liệu

Khách khiếu nại giao trễ 22 ngày. Order ghi ngày giao 08/01/2018, shipment ghi 09/01/2018; ngày dự kiến 18/12/2017. Policy data_sources chọn carrier tracking làm nguồn có thẩm quyền. Tính ngày lịch từ shipment được 22 ngày trễ. Bàn giao 29/11/2017 18:59:01 trước shipping limit 04/12/2017 03:31:44, nên trách nhiệm logistics_provider (carrier_loggi), không phải seller.

- order-agent / get_order: `ev_MOCK_jpGVENgzpiCdnfcajKngDD0edSvfXyyT`
- order-agent / get_order_items: `ev_MOCK_KSREMgYsScc09kUcQuXi0JycYfKoMz_8`
- shipment-agent / get_shipment: `ev_MOCK__HFDZKCxnd-NbV3H2pz47fABj2cyYryR`
- policy-agent / get_policy: `ev_MOCK_MG8o0GMk6JqoALDEqbm7W7G3KyjrCkUL`
- policy-agent / get_policy: `ev_MOCK_AGE45uosqiAXadlVhJBGcsGiSd-fTBka`

Hai lần get_policy lần lượt là late_delivery và data_sources. Kết luận late_delivery_logistics, action_required, confidence 0,93 (giảm 0,02 so với nhánh không xung đột), refund 14,10 BRL bằng phí vận chuyển. data_conflicts ghi field delivered_at, sources order/shipment, selected_source shipment và CARRIER_TRACKING_AUTHORITATIVE.

### 3.3 L3A_MOCK_022 — không chắc seller cụ thể

Khách nói giao trễ 11 ngày; order ghi giao 17/05/2017, shipment ghi 18/05/2017, ngày dự kiến 12/05/2017. Theo carrier tracking là 6 ngày, không phải 11 ngày. Bàn giao 04/05/2017 11:36:47 sau shipping limit 26/04/2017 21:01:54. Có 2 item từ 2 seller khác nhau nhưng chỉ có handoff toàn đơn, chưa có căn cứ phân bổ lỗi tới từng seller.

- order-agent / get_order: `ev_MOCK___jcp7JpLkhjozKJt4Q6qvfxuG5lplk6`
- order-agent / get_order_items: `ev_MOCK__FsDxLv4yigGPs2CNTCj1CMWu_qO83qV`
- shipment-agent / get_shipment: `ev_MOCK_DDqTPgbw9h_RFH3s0ZAqqCUtF2fJvHvJ`
- policy-agent / get_policy: `ev_MOCK_7zlhPtZnMTpC2O4Xsx5UZgEX1qyZVxSS`
- policy-agent / get_policy: `ev_MOCK_R71uUQSAeCCHYo9GFVfooSrlR_R2REjk`

Kết luận late_delivery_seller, action_required, confidence 0,93, refund 32,65 BRL (19,21 + 13,44). party_type=seller, party_id=null để không gán nhầm một seller cụ thể. Điểm chưa chắc là nguyên nhân ở cấp từng item và mức độ đúng của số ngày khách nói; claim verdict hiện chỉ đánh giá nội dung chính (giao trễ), chưa đánh giá riêng số ngày bị phóng đại. Cải thiện bằng cách tách claim theo số ngày và lấy handoff ở cấp item nếu contract tương lai hỗ trợ. Không suy ra lỗi của cả hai seller từ một mốc chung.

## 4. Giới hạn

Bài là mô phỏng; các kết quả chỉ diễn giải trong phạm vi case-set và policy của môn học.

| Phần mô phỏng | Hệ quả cụ thể |
|---|---|
| Olist là dữ liệu lịch sử, tình huống thanh toán và refund được bổ sung tổng hợp | Không suy ra tỷ lệ lỗi thanh toán, hoàn tiền hay giao trễ thật của một sàn thương mại điện tử. |
| Lời khiếu nại tiếng Anh từ mẫu câu | Rule routing đủ cho các mẫu đã quan sát; chưa chứng minh xử lý đúng tiếng Việt, câu đa ý, lỗi chính tả hoặc khiếu nại tự do. |
| Gateway local và lỗi tiêm theo xác suất | 0 gateway fallback trong 100 case ở fault 20% là một lần đo; không đảm bảo SLA production có lỗi tương quan, mất mạng dài hoặc tải đồng thời. |
| Chấm scorer bằng đáp án có sẵn | PASS schema/provenance không phải điểm chính xác nghiệp vụ; không thay thế đánh giá của chuyên viên khi chính sách thay đổi. |

## 5. Ghi nhận hỗ trợ

ChatGPT hỗ trợ khảo sát repository, triển khai workflow và thiết kế, thực thi thí nghiệm; tài liệu sử dụng: README, GUIDE, RULES, RUBRIC, resilience.py. Kết quả đo được sinh bởi chương trình chạy trên máy local.

## 6. Bonus

### 6.1 MCP Apps — case-review

Code: advanced/mcp_apps; cách chạy: [advanced/README.md](../../advanced/README.md).
Tool review_case gắn UI resource ui://case-review/review.html; flag_case visibility app, list_cases và list_flagged. Host local dùng Client in-process và iframe sandbox, JSON-RPC postMessage; UI hiển thị assessment, refund, parties, conflicts, timeline, evidence linkage. Không gọi Evidence Gateway từ review server. Test kiểm metadata, MIME, ref không liên kết, traversal và idempotency; output không đổi.

Demo Chrome: duyệt 001 (canceled_order_paid), 007 (insufficient_evidence), 021 (late_delivery_logistics), đánh dấu 021 với DATA_CONFLICT hai lần; review/flags.jsonl có đúng một dòng, không thay đổi outputs. Host demo tự viết, không thử trên host bên thứ ba.

![Case 001](../../advanced/screenshots/mcp-review-001.png)
![Case 007](../../advanced/screenshots/mcp-review-007.png)
![Case 021 và flag](../../advanced/screenshots/mcp-review-021.png)

### 6.2 AG-UI — timeline và chat

Code: advanced/ag_ui; cách chạy trong [advanced/README.md](../../advanced/README.md). ObservingGateway/ObservingTrace bọc workflow không sửa solve_case, stream EventEncoder SSE, state snapshot/delta, tool, step và text events. Chat theo threadId chỉ dùng output, không gọi tool. Test kiểm event ordering, replay patch status done, case_id, timeline, chat không gọi tool và RUN_ERROR khi solver lỗi.

Demo Chrome với MCP server fault=0.05: case 021 có 5 logical tool calls, 1 retry, run hoàn tất, chat trả 14,10 BRL khi hỏi số tiền hoàn. Đây là demo riêng, không ghi thêm runs.csv; trace demo nằm ở traces/agui-trace.jsonl.

![AG-UI timeline và chat](../../advanced/screenshots/agui-retry-chat.png)

Hai bài bonus: 2 test functions PASS (nhiều assertion protocol và nghiệp vụ); Ruff PASS. Ảnh chụp trình duyệt thật, không dựng ảnh. Không thay đổi workflow SHA hoặc submission ZIP của CP5. Điểm bonus cuối cùng do coach chấm.

## 7. Kiểm tra và đóng gói

Lần final CP5 chạy lại sau khi khởi động server fault=0 để tạo bộ artifact cuối cho nộp bài; giữ cả lần final CP4 trong runs.csv. Không đổi workflow giữa hai lần.

- Lần chạy cuối: 2026-12-10T04:35:12Z; workflow SHA d9bbb1b2dc61; 379 requests, 379 server calls, 0 retries, 0 failures, 0 fallback.
- Validate: 100 outputs, 1255 trace events.
- Pytest trên Ubuntu 24.04 WSL, Python 3.12.3: 65/65 PASS. Trên Windows với PYTHONUTF8=1: 64 PASS, 1 FAIL do regex thông báo lỗi kỳ vọng dấu / thay vì dấu phân cách đường dẫn Windows; không sửa test hoặc starter.
- ZIP do day26 package sinh: 100 outputs, manifest.json, trace.jsonl, audit.jsonl. SHA-256: `b448d7becc9fb218319afaeacf9b6a902d2b91312e8c7c83467ca7ec79ad27eb`.
- Thông tin commit nộp: git log -1 -- submission/submission.zip (commit chứa gói nộp).
