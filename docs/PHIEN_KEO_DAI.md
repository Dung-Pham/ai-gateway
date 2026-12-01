# Phiên kéo dài (Claude `--resume`) — thiết kế, hợp đồng, rủi ro

Ngày: 01/12/2026. Mức đạt (AGENTS.md mục 1.2): **Đã viết code** → **Test giả lập đạt** (runner 144, cổng 158 test, CLI GIẢ). **Chưa** chạy với Claude CLI thật, **chưa** deploy, **chưa** đo token thật.

## Vì sao
Mỗi lượt sửa bài trước đây là một lần gọi độc lập (`--no-session-persistence`): gửi lại toàn bộ chỉ dẫn, kho kiến thức, tài liệu và bản bài (~43.500 token vào, ~18.000 ra). Với phiên kéo dài, lượt đầu mở phiên; lượt sau chỉ gửi lỗi và mục cần vá, lịch sử (kèm bộ nhớ đệm của hãng) nằm ở phiên.

## Hợp đồng
Yêu cầu `POST /v1/chat/completions` thêm trường tùy chọn (chỉ model `claude:*`):

| `x_session` | ý nghĩa |
|---|---|
| `{"id": "<uuid>", "action": "new"}` | mở phiên; tài khoản bất kỳ theo định tuyến thường |
| `{"id": "<uuid>", "action": "resume", "runner": "<nhãn>"}` | tiếp tục; **chỉ** tài khoản giữ phiên, không đổi sang tài khoản khác |

Phản hồi thành công có `x_session: {"id", "runner"}`; bên gọi gửi lại nguyên văn ở lượt sau. Không có `x_session` trong phản hồi = cổng/runner chưa hỗ trợ: bên gọi tự gửi đầy đủ như cũ.
`DELETE /v1/sessions/<uuid>?runner=<nhãn>` đóng phiên (luôn 200, `{"closed": bool}`).
Lỗi `409 session_lost` = phiên không còn (runner khởi động lại, hết hạn, tài khoản giữ phiên không khả dụng): bên gọi gửi lại đầy đủ và mở phiên mới. Tài khoản giữ phiên bị giới hạn thì trả `429` như thường (không âm thầm đổi tài khoản vì sẽ mất lịch sử).

## Runner
- Thư mục phiên `work_root/sessions/<uuid>` (0700), cùng **tmpfs** với work_root: lịch sử hội thoại **không** ghi ra đĩa bền vững; mất khi container khởi động lại (bên gọi tự phục hồi).
- Lượt đầu: `--session-id <uuid>`, bỏ `--no-session-persistence`; lời nhắc hệ thống lưu vào `system.txt` (0600). Lượt sau: `--resume <uuid>` + đúng lời nhắc đã lưu.
- Mọi cờ cứng hóa giữ nguyên (`--tools ""`, `--strict-mcp-config`, `--disable-slash-commands`, ngắt mạch khi lộ công cụ).
- Giới hạn: `RUNNER_SESSION_MAX` (24 phiên), `RUNNER_SESSION_TTL_S` (1800 giây không dùng thì xóa; luồng dọn chạy mỗi 60 giây). Một phiên chỉ chạy một yêu cầu tại một thời điểm (`busy` nếu trùng).
- Phiên mới lỗi ở lượt đầu thì không giữ; phiên cũ gặp lỗi tạm thời (giới hạn, timeout) thì giữ để thử lại.

## Rủi ro đã biết (cần người duyệt)
1. **Nội dung bài nằm trên đĩa (tmpfs) của runner tới tối đa 30 phút (chỉ khi bên gọi chết; bình thường đóng ngay khi bài xong)** — trước đây xóa ngay sau mỗi yêu cầu (docs/CACH_LY_MAY_CHU.md). Container vẫn cô lập, không ra internet; nhưng đây là thay đổi tư thế bảo mật. Nếu không chấp nhận, đừng đặt `AGENT_SESSIONS=true` ở autoseo.
2. **Chưa đo lợi ích thật:** lịch sử dài ra theo từng lượt; lợi ích phụ thuộc bộ nhớ đệm của hãng và cách gói đăng ký tính phần đọc từ bộ nhớ đệm. Phải đo `cache_read_tokens` và `%` hạn mức trên vài bài thật trước khi coi là đạt.
3. Chưa thử `--resume` với Claude CLI thật trong container đã cứng hóa (cần `CLAUDE_CONFIG_DIR` ghi được trong thư mục phiên, cwd cố định). Test hiện dùng CLI giả.
4. Cổng tính đơn vị (units) gồm cả token đọc từ bộ nhớ đệm như token vào thường (`success()`), nên bảng đơn vị của cổng có thể KHÔNG giảm dù hạn mức thật của hãng giảm.

## Bật
1. Build lại ảnh gateway và runner-claude, khởi động lại (phiên đang chạy của bài sẽ mất, bên gọi tự phục hồi).
2. autoseo `.env`: `AGENT_SESSIONS=true`, `AGENT_SESSION_HOSTS=<tên máy của cổng, ví dụ aigw.addp.vn>`.
3. Chạy 1–2 bài; xem trong chi tiết bước viết/sửa: `session_mode` (`new`, `resume`, `lost_restarted`, `unsupported`).
