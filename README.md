# Muse Gateway · bản triển khai 0.3.0

**Cập nhật v0.3:** Đọc UPDATE_V0.3.md trước. Hỗ trợ nhận sự kiện Download trong cửa sổ job và nhập file thành phẩm vào job đã gửi. Chưa tự động bấm Download khi chưa có selector được xác minh.

**Cập nhật v0.2:** Chế độ gửi tin nhắn Muse Chat không cần cấu hình nhận kết quả; giữ cửa sổ mở để theo dõi. Các hướng dẫn bên dưới về result_selector chỉ áp dụng cho chế độ tự nhận file.

Gateway Python độc lập, dành cho tài khoản Muse mà người dùng quản lý và được phép tự động hóa. Chạy trên máy Windows có giao diện desktop, quản trị qua web cục bộ, cung cấp API REST để tích hợp OneShot/Affiliate.

## Quan trọng: trạng thái hiện tại

- **Đã viết và kiểm thử offline:** FastAPI, trang Admin, danh sách tài khoản, luồng mở trình duyệt, API đăng nhập/OTP tùy chọn, mã hóa session, tạo job, trạng thái job, tải media, xử lý lỗi, 429, đồng thời, idempotency, khôi phục khi restart.
- **Chưa kiểm thử live với Muse:** giao diện, selector đăng nhập, URL workspace và selector tạo ảnh/video. Không có tài khoản hoặc quyền truy cập Muse thật trong môi trường phát triển. Cấu hình mặc định để trống các selector chưa xác minh; Gateway KHÔNG báo đã kết nối hay tạo ảnh/video thành công nếu cấu hình thiếu.
- Module mô phỏng chỉ có trong tests. Không có kết quả ảnh/video giả ở runtime.
- Không tự động vượt hạn mức/khu vực, không dùng proxy/VPN, không giải CAPTCHA, không sử dụng cơ chế giả mạo trình duyệt hoặc tự động đổi tài khoản khi một job bị giới hạn.
- Chỉ sử dụng nếu được nhà cung cấp cho phép. Khi cần, ưu tiên Meta Model API chính thức. Không đem bản local này mở công khai trên internet.

## 1. Cài Windows

Yêu cầu: Python 3.11 trở lên, kết nối internet để tải package & Chromium.

1. Giải nén ZIP vào thư mục riêng, ví dụ C:\MuseGateway.
2. Chạy `setup-windows.bat` (một lần).
3. Chạy `start-windows.bat`.
4. Mở **http://127.0.0.1:8765**. Nếu trang chưa tải ngay, đợi terminal báo server đã chạy rồi tải lại.
5. Mở file `data/admin.token` trên máy của bạn, nhập token tại trang quản trị. Không copy token vào chat hoặc gửi ra ngoài.

PowerShell tương đương:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
Copy-Item muse-selectors.example.json muse-selectors.json
python run.py
```

Linux desktop: chạy `./setup-linux.sh`, sau đó `.venv/bin/python run.py`. Phần login cần cửa sổ trình duyệt hiển thị trên máy admin; Linux server không có desktop cần thiết kế luồng xác thực được hỗ trợ riêng.

## 2. Cấu hình Muse thật

Mở `muse-selectors.json`. Đây là **file cấu hình bắt buộc** để có thể xác minh phiên và tạo media bằng browser adapter.

Chỉ cấu hình URL/domain chính thức được xác nhận, đồng thời xác minh nhà cung cấp cho phép luồng tự động hóa. Không thêm host không rõ nguồn gốc. Không nhúng bí mật trong file cấu hình.

| Trường | Giá trị cần xác minh |
|---|---|
| auth_url | Trang xác thực chính thức của tài khoản (mặc định muse.ai) |
| provider_hosts | Host chính thức chính xác được phép điều khiển, bao gồm host xác thực nếu được xác minh |
| workspace_url | Trang sau đăng nhập để kiểm tra phiên |
| ready_selector | CSS selector của phần tử chỉ xuất hiện khi đã đăng nhập, ví dụ nút tài khoản riêng tư; không dùng phần tử công khai |
| login_required_selector | Phần tử cho biết cần đăng nhập lại |
| security_challenge_selector | Dấu hiệu xác minh bảo mật khiến Gateway dừng |
| limit_selector | Dấu hiệu giới hạn khiến Gateway dừng |
| media_hosts | Host chính thức lưu media kết quả được phép tải |
| image.page_url / video.page_url | Trang tạo ảnh / video thực tế |
| prompt_selector | Ô nhập prompt thực tế |
| submit_selector | Nút gửi yêu cầu tạo media |
| reference_selector | input[type=file] tương ứng nếu có |
| result_selector | Chỉ phần tử media kết quả đã tạo, KHÔNG chọn ảnh input, thumbnail chung, quảng cáo hay ảnh hồ sơ |
| result_attribute | Thuộc tính URL kết quả thường là src |
| ratio_selector / duration_selector | Chỉ map nếu UI thực sự có select native; để trống nếu không |
| error_selector / limit_selector | Dấu hiệu lỗi và hết hạn mức riêng cho màn hình tạo |
| seconds | Thời gian chờ kết quả |

Cách xác minh: mở Muse theo phương thức đăng nhập được cung cấp chính thức. Dùng công cụ phát triển của trình duyệt kiểm tra tên phần tử ở giao diện hiện hành, ưu tiên selector dựa trên ID hoặc thuộc tính truy cập ổn định. Khi không có selector phù hợp, cần chỉnh adapter `gateway/browser.py`; không tự đoán đường dẫn RPC hoặc website nội bộ. Khởi động lại Gateway khi đổi config.

### Đăng nhập một lần

- Thêm email định danh ở trang Admin. Nút **Mở Muse** sẽ mở cửa sổ Chromium thật.
- Admin hoàn thành đăng nhập và OTP trên trang xác thực chính thức.
- Bấm **Xác nhận đăng nhập** trên Gateway. Nếu selector xác nhận đúng, trạng thái sẽ thành Sẵn sàng. Nếu chưa map selector, phiên chỉ lưu với trạng thái Chưa xác minh.
- Phiên được mã hóa Fernet trước khi lưu SQLite.
- Bấm Kiểm tra để mở phiên đã lưu và kiểm tra lại.
- Khi hết phiên, cần xác thực lại.

### Tùy chọn tự động điền mật khẩu / OTP

Mặc định tắt vì chưa xác minh giao diện đăng nhập. Chỉ bật bằng cách điền selector sau khi xác minh chính thức: email_selector, email_next_selector, password_selector, password_submit_selector; có thể map login_button_selector nếu bước đầu cần bấm Login. OTP dùng otp_selector và otp_submit_selector.

Luồng hiện tại hỗ trợ dạng email → Next → password → Submit. Nếu trang dùng form chung hoặc luồng khác, sửa adapter phù hợp. Mỗi phiên chỉ có một lần điền mật khẩu và một lần gửi OTP tự động theo thao tác của admin; nếu cần xác minh thêm, hoàn tất trên trang chính thức. Không tự động đọc email người dùng; không tự gửi hàng loạt thông tin đăng nhập.

Mật khẩu và OTP không lưu database hay file; truyền tạm thời qua loopback đến trình duyệt chính thức. Cửa sổ trình duyệt trực tiếp là phương thức mặc định an toàn hơn.

## 3. Tạo ảnh/video

Sau khi account có trạng thái Sẵn sàng và các selector được map, chọn tài khoản, loại media, prompt, ảnh tham chiếu và tùy chọn. Gửi job. Worker mở context từ phiên đã lưu, thao tác trên UI bình thường, chờ một media mới xuất hiện, kiểm tra định dạng, lưu file vào data/outputs.

Không chuyển sang tài khoản khác nếu gặp limit. Gateway tạm dừng tài khoản và job; chỉ sau khi admin kiểm tra nhà cung cấp đã gỡ giới hạn mới xác nhận và kiểm tra lại phiên. Các job bị pause không tự gửi lại.

Browser adapter xuất PNG/JPEG/WebP, MP4/WebM theo định dạng thực nhận. Không tự upscale hoặc đổi định dạng. Nếu Muse hiển thị kết quả dạng gallery không có media URL trực tiếp, cần tích hợp riêng nút tải file chính thức vào adapter. Tỷ lệ và thời lượng chỉ hỗ trợ nếu selector map vào native select đúng cấu hình. Phiên đăng nhập sử dụng cookie/local storage/IndexedDB tiêu chuẩn của Playwright; nếu nhà cung cấp yêu cầu trạng thái hệ thống khác, có thể cần đăng nhập lại.

## 4. REST API cục bộ

Địa chỉ mặc định: http://127.0.0.1:8765

Swagger: http://127.0.0.1:8765/docs

Mọi route /api yêu cầu header Authorization: Bearer <token đọc từ data/admin.token>. Bảo mật API key phía server.

| Method | Route | Mục đích |
|---|---|---|
| GET | /health | Kiểm tra server local |
| GET | /api/capabilities | Các khả năng đã cấu hình |
| GET/POST | /api/accounts | Danh sách/thêm email |
| POST | /api/accounts/import | Import mỗi dòng một email |
| POST | /api/accounts/{id}/connect | Mở giao diện đăng nhập |
| POST | /api/accounts/{id}/credentials | Điền MK khi luồng được map, không lưu |
| POST | /api/accounts/{id}/otp | Điền OTP khi được yêu cầu và map |
| POST | /api/accounts/{id}/confirm | Xác nhận đăng nhập và lưu phiên |
| POST | /api/accounts/{id}/check | Kiểm tra phiên |
| POST | /api/accounts/{id}/disconnect | Ngắt phiên cục bộ |
| POST | /api/accounts/{id}/ack-limit-reset | Chỉ sau khi nhà cung cấp xác nhận gỡ limit |
| POST | /api/jobs | Tạo job ảnh/video |
| GET | /api/jobs | Danh sách job |
| GET | /api/jobs/{id} | Trạng thái |
| GET | /api/jobs/{id}/result | Tải kết quả đã tạo |
| POST | /api/jobs/{id}/cancel | Hủy job chưa chạy/đang pause |

POST /api/jobs: multipart/form-data với account_id, kind (image hoặc video), prompt, ratio (tùy chọn), duration (tùy chọn nếu video), images (tùy chọn, nhiều file). Header Idempotency-Key có thể là UUID riêng từng yêu cầu.

Ví dụ client tích hợp backend nằm trong `example_client.py`. Chỉ gọi khi tài khoản đã sẵn sàng và capability được cấu hình.

## 5. Nối vào website OneShot/Affiliate

Không đặt token Gateway trong frontend. Backend website gọi Gateway ở localhost (nếu cùng máy), ghi job ID vào database của website, poll trạng thái cho tới khi hoàn thành và tải artifact về nơi lưu trữ media của ứng dụng.

- OneShot: gửi một job video theo prompt và ảnh tham chiếu.
- Affiliate: dùng module hiện có tạo kịch bản/ảnh; gửi job riêng từng phân cảnh hợp lệ; chờ hoàn thành; chạy CIT Voice Studio và FFmpeg của dự án hiện có để ghép.
- Gateway này CHỈ bao gồm phần kết nối/tạo media; chưa bao gồm OneShot, Affiliate, CIT và FFmpeg vì source dự án cũ chưa được cung cấp.
- Khi tích hợp production, thêm xác thực server-to-server, HTTPS, bảo vệ admin, secret store, giới hạn upload và khách hàng, queue durable chuyên dụng và kiểm thử thật.
- API mặc định local, một worker; không triển khai public/container server headless vô điều kiện.

## 6. Dữ liệu & bảo mật

- data/admin.token: bí mật admin cục bộ.
- data/session.key: khóa mã hóa phiên (bảo vệ cùng thư mục, không chia sẻ hoặc commit).
- data/gateway.sqlite3: tài khoản, session mã hóa, job.
- data/uploads: ảnh tạm của job.
- data/outputs: media đầu ra.
- Gateway chạy loopback. Không tắt host/origin/token guard.
- Khóa mã hóa cùng máy bảo vệ tránh đọc trộm DB đơn lẻ nhưng không thay thế ACL hệ điều hành. Đặt quyền thư mục chỉ cho tài khoản máy tính của bạn.
- Khi sử dụng trên Windows, bảo vệ thư mục bằng NTFS ACL, không lưu vào thư mục cloud sync công khai.
- File đầu ra không tự xóa; bạn cần chính sách dọn dẹp theo dung lượng/tuổi file khi tích hợp.
- Không đưa dữ liệu thật hoặc credentials vào test.

## 7. Kiểm thử offline

```bash
python -m unittest discover -s tests -v
python -m compileall gateway run.py example_client.py
```

Các bài kiểm tra offline dùng Fake Provider ở tests để kiểm tra API, mã hóa, queue, xử lý 429 và không gửi lại khi restart. Không phải bằng chứng đăng nhập/tạo ảnh/video với Muse thật.

**Kết quả kiểm thử tại máy phát triển:** 9/9 bài kiểm thử API/SQLite offline đạt. Smoke test Chromium dùng HTML fixture bị bỏ qua vì môi trường phát triển không có browser binary hoạt động; chạy lại sau khi cài Chromium trên máy Windows.
