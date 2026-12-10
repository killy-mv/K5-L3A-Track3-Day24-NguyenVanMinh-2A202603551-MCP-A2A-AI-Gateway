# Architecture Record · Day 26 · Track 3

## 1. System overview

Hệ thống rule-based, xử lý tuần tự 100 case. CLI đọc input và case set, mở MCP client đã xác thực; mỗi case có một CaseContext riêng. Không đọc file dữ liệu nội bộ của evidence server từ student workflow.

```mermaid
flowchart TD
    I[Case input] --> C[Coordinator]
    C --> O[Order agent]
    O --> C
    C --> P[Payment agent]
    C --> S[Shipment agent]
    C --> R[Refund agent]
    P --> C
    S --> C
    R --> C
    C --> L[Policy agent]
    L --> C
    O --> G[Resilient Gateway]
    P --> G
    S --> G
    R --> G
    L --> G
    G --> M[MCP Evidence Server]
    C --> V[Verifier]
    V --> U[Case output]
    C -. events .-> T[Trace]
    O -. events .-> T
    P -. events .-> T
    S -. events .-> T
    R -. events .-> T
    L -. events .-> T
    V -. events .-> T
```

Các mũi tên hai chiều giữa coordinator và specialist biểu diễn task/handoff, không phải vòng lặp thực thi. CLI ghi case_received và case_finalized. Server ghi audit độc lập; lệnh package chọn audit record của những ref được trích dẫn.

## 2. Agent ownership

| Actor | Input | Tool được phép | Trách nhiệm / handoff |
|---|---|---|---|
| coordinator | case_id, referenced_order_ids, customer_message, received_at | Không | Kiểm phạm vi 1 order, chọn route, nhận kết quả và gọi verifier |
| order-agent | case_id, order_id | get_order, get_order_items, get_seller | Order status, item, seller; ORDER_FOUND hoặc ORDER_NOT_FOUND |
| payment-agent | case_id, order_id | get_payments | Lấy capture; PAYMENTS_CHECKED; phân biệt capture trùng, chênh lệch và split hợp lệ qua dữ liệu |
| shipment-agent | case_id, order_id | get_shipment | SHIPMENT_CHECKED; lấy delivery/hand-off/carrier, tính ngày trễ và đối chiếu shipping limit ở nhánh shipment |
| refund-agent | case_id, order_id | get_refunds | REFUNDS_CHECKED; trạng thái, số tiền và hạn hoàn tiền |
| policy-agent | case_id, topic | get_policy | POLICY_FOUND; các luật refund, payments, late_delivery, refund_sla, data_sources |
| verifier | output dự kiến, ref và entity đã quan sát trong case | Không | Kiểm schema, số tiền, entity/ref, confidence; PASS hoặc hạ cấp |

Tool get_customer và get_product có sẵn nhưng không cần trong workflow này. Quyền trên là ranh giới logic của hàm/actor, không phải ACL tách biệt ở server. Các specialist chạy trong cùng tiến trình Python, không phải A2A network server độc lập.

## 3. Giao tiếp giữa các agent

CaseContext chứa case_id, gateway, trace, refs và observed entity sets. Coordinator emit task_assigned (actor, target, decision_code) trước mỗi lời gọi specialist; specialist dùng case_id và tham số entity để fetch, trả dict hoặc tuple dữ liệu đã validate. Handoff chứa decision_code và refs mới thu thập. Các hàm resolve_payment, resolve_shipment và resolve_refund phối hợp policy và tạo output từ context; không gửi lời khai của khách như dữ liệu tài chính đã xác thực.

Order không tồn tại thì dừng nhánh và finalize; không gọi payment/shipment/refund. Nếu có order, chọn route bằng nhóm từ khóa, dùng evidence xác định issue. Mỗi nhánh có số bước hữu hạn, không gọi lại coordinator đệ quy, xử lý tuần tự. Mỗi lời gọi gateway có timeout 60 giây và tối đa 3 attempts. Không có prompt, nội dung suy luận hoặc dữ liệu riêng của khách trong trace.

## 4. Evidence lifecycle

MCP client gửi Bearer key và case_id kèm tool arguments; server kiểm scope. EvidenceGateway validate envelope bằng Contracts trước khi trả dữ liệu. ResilientGateway chỉ cache thành công theo hash của case_id, tool và arguments (và lỗi permanent); cache hết vòng đời case khi CLI gọi forget_case. CaseContext.fetch ghi ref một lần vào danh sách, emit tool_result_consumed, ghi nhận entity ID từ evidence (bỏ qua found=false). Handoff và output dùng ref cùng case; claim_assessments nối verdict và confidence với các ref đó. Ref không được tự tạo. found=false là bằng chứng vắng mặt, không phải lỗi retry. CLI validate output/trace; verify và package kiểm ref đã được server cấp đúng key và case theo audit/provenance.

## 5. Failure policy

| Failure | Retry? | Fallback / xử lý | Trace |
|---|---|---|---|
| Timeout, network, 503, 429, 5xx | Tối đa 3 attempts; backoff 0,5 s rồi 1 s, jitter 25%, timeout 60 s | Hết retry: GatewayError transient, CLI tạo insufficient_evidence, confidence 0,2, refund 0 | verification_completed / FALLBACK_TOOL_TRANSIENT |
| Entity found=false | Không | Nếu thiếu order thì ORDER_NOT_FOUND, không suy đoán | tool_result_consumed, handoff, verification_completed |
| Tool báo not_found hoặc invalid_request | Không, cache lỗi permanent | CLI fallback, không dùng dữ liệu ngoài case | FALLBACK_TOOL_NOT_FOUND / FALLBACK_TOOL_INVALID_REQUEST |
| Evidence sai contract | Không | CLI fallback invalid_response | FALLBACK_TOOL_INVALID_RESPONSE |
| Xung đột ngày giao order/shipment | Không retry vì không phải lỗi truyền tải | Lấy policy data_sources, ưu tiên shipment khi được xác định authoritative, ghi data_conflicts; confidence 0,93. Thiếu policy thì insufficient_evidence | task_assigned, tool_result_consumed, handoff, verification_completed |
| Specialist data thiếu/sai hoặc output vi phạm invariant | Không | Hạ cấp insufficient_evidence, refund 0; không bịa ref/entity | verification_completed / DOWNGRADE_INVALID_RESULT nếu verifier phát hiện output sai |
| LLM | Không dùng trong workflow chính | Rule-based; day26 simulate kiểm thử failover/circuit breaker của LLM gateway riêng | Không ghi prompt |

Retry bounded, cache theo idempotency key và chia sẻ in-flight request trong ResilientGateway. Các lỗi permanent không retry; fallback không đồng nghĩa khách khiếu nại sai.

## 6. Verification invariants

- Validate output schema và case_id; tập ref duy nhất và thuộc refs đã nhận trong case; kết luận nghiệp vụ phải có evidence.
- Affected order/item/seller/payment/shipment IDs và party_id khác null phải có trong observed evidence đúng loại. Refund entity_id phải thuộc order, payment hoặc refund ID đã quan sát.
- Tiền không âm; dùng Decimal làm tròn 2 chữ số; tổng refund_lines bằng recommended_refund_brl. no_action phải có refund 0; action_required phải có action.
- confidence trong [0,1]; insufficient_evidence có confidence <= 0,3 và refund 0. Nhánh có xung đột giảm confidence từ 0,95 xuống 0,93. Claim verdict và ref lấy từ output đã kiểm; trace verification_completed ghi kết quả.
- CLI kiểm schema một lần nữa, và verify kiểm trace, audit provenance ngoài workflow. Verifier không tự gọi tool. Nếu kết quả sai invariant, hạ cấp an toàn thay vì thay evidence để đạt schema.

## 7. Reproducibility

Python 3.12, MCP 2.3.0, httpx2 2.18.1, pytest 8.4.2, ruff 0.17.6, Kaggle 2.2.5 tại môi trường Windows đo thí nghiệm. Cài theo phạm vi version trong pyproject.toml; không thay dependency contract. Olist v2, 100 cases, local MCP endpoint http://127.0.0.1:56616/mcp (cổng mặc định 8001 bị chiếm). LLM_PROVIDER rỗng, rule-based, concurrency 1 case, 0 ms latency; server fault injection và jitter không cố định seed. Không đưa API key vào Git. Dữ liệu và .env ở local.

Chạy từ root repo trong môi trường .venv:
```bash
python -m pip install -e ".[dev]"
sh scripts/download_data.sh
day26 validate-inputs
# Terminal 1; mỗi lần đổi fault rate phải restart server
day26 mock-server --port 56616 --fault-rate 0
# Terminal 2
day26 mcp-tools
day26 run --note "fault=0"
# Lặp với server --fault-rate 0.05 và 0.2, note tương ứng
day26 simulate
# Restart server fault=0
day26 run --note "final"
day26 validate
day26 package
day26 verify --mssv 2A202603551
python -m pytest -q
```

Windows dùng PYTHONUTF8=1 khi test; có thể chạy pytest trên Linux để tránh lỗi khác biệt dấu phân cách đường dẫn của bộ test gốc. Không dùng điểm schema như điểm scorer nghiệp vụ.
