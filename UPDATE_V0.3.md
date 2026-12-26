# Muse Gateway v0.3 — nhận file thành phẩm

## Giữ kết quả của job cũ
Nếu Muse đã tạo xong trên v0.2: trước khi dừng Gateway, sử dụng nút Download gốc tại Muse để lưu file thành phẩm vào thư mục bạn quản lý. Không cần gửi lại prompt. Sau khi cập nhật, mở lịch sử job, chọn Nhập file kết quả và chọn file vừa tải. Gateway kiểm tra loại file, lưu vào data/outputs và cập nhật job Hoàn thành.

## Cập nhật
1. Tắt terminal Gateway cũ sau khi đã lưu kết quả hiện có.
2. Giải nén ZIP: sao chép nội dung MuseGateway đè vào D:\MuseGateway. Không xóa data, .venv, muse-selectors.json.
3. Chạy .\update-windows.bat.
4. Chạy .\start-windows.bat và tải lại trang quản trị.
5. Tài khoản đang theo dõi từ lần trước cần bấm Kiểm tra phiên nếu trở về Chưa xác minh. Các job đã gửi không được tự chạy lại.

## Job mới
- Gửi job như v0.2.
- Chờ Muse tạo xong trong cửa sổ mà Gateway mở.
- Bấm nút Download của đúng file thành phẩm trong cửa sổ đó. Gateway nghe sự kiện tải xuống native của trình duyệt, giữ file hợp lệ đầu tiên của job.
- Chờ trang quản trị hiển thị Hoàn thành và bấm Tải thành phẩm.
- Sau khi theo dõi xong, bấm Kết thúc theo dõi để đóng cửa sổ.
- Nếu Muse mở preview hoặc đường tải không phát sự kiện native, tải file thủ công rồi dùng Nhập file kết quả.
- Nhận PNG/JPG/WebP, MP4/WebM, ZIP chứa tên file đúng với loại job. ZIP giữ nguyên, không tự giải nén. Giới hạn max_media_mb mặc định 100 MB, nếu cần chỉnh cấu hình trên máy.
- Không tự bấm một nút Download chưa được xác định chính xác. Để tự động 100%, cần nhận diện nút/thẻ file thành phẩm thật trên giao diện Muse; ảnh chụp hoặc DOM của nó vẫn cần cung cấp.
- Không vượt hạn mức, không chuyển tài khoản để né giới hạn, không dùng token hay link tải không được phép.
- API POST /api/jobs/{id}/import-result nhận multipart field file, dành cho job đã gửi chưa có kết quả. GET /api/jobs/{id}/result chỉ trả file đã lưu.

## Kiểm thử
16 kiểm thử backend/định dạng file offline đạt; 1 kiểm thử Chromium bị bỏ qua vì browser binary không hoạt động trong môi trường phát triển. Cơ chế Download trên Muse thật cần kiểm thử ở máy của bạn.
