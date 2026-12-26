# Muse Gateway v0.2 — chế độ gửi tin nhắn Muse Chat

## Cập nhật trên Windows

1. Tắt Gateway cũ bằng Ctrl+C trong terminal.
2. Giải nén ZIP và sao chép nội dung thư mục MuseGateway mới đè lên D:\MuseGateway hiện có. Không xóa thư mục data, .venv hoặc file muse-selectors.json của bản cũ.
3. Mở PowerShell ở D:\MuseGateway, chạy .\update-windows.bat.
4. Chạy .\start-windows.bat và tải lại trang http://127.0.0.1:8765.
5. Chọn tài khoản sẵn sàng (tự chọn nếu chỉ có một), loại ảnh/video, nhập prompt và bấm Gửi job.

Nếu đây là máy mới, chạy setup-windows.bat trước, sau đó update-windows.bat và start-windows.bat.

## Thay đổi

- Tự điền selector ô Message và nút Send đã được người dùng xác nhận qua Console.
- Không cần map selector kết quả trước khi gửi prompt.
- Prefix yêu cầu rõ loại ảnh hoặc video; tỷ lệ/thời lượng chưa map được đưa vào prompt.
- Dùng ô file thực tế nếu có và có chọn ảnh tham chiếu.
- Giữ cửa sổ Muse mở sau khi gửi để bạn xem phản hồi trực tiếp.
- Tài khoản đặt trạng thái Đang theo dõi; sau khi xem kết quả, bấm Kết thúc theo dõi để trả tài khoản về trạng thái sẵn sàng. Không gửi lại job tự động.
- Trạng thái Đã gửi tin nhắn chỉ xác nhận tin nhắn xuất hiện trong UI; nếu chưa xác minh được thì hiện Đã bấm gửi — cần kiểm tra. Cả hai không đồng nghĩa với việc tạo media hoàn thành.
- Chưa tự động lấy file kết quả từ thẻ file/chat. Phần tải media chỉ hoạt động khi result_selector cụ thể đã được xác minh.
- Giữ nguyên session, admin token và database cũ.
- API /api/capabilities: image/video báo khả năng gửi yêu cầu, image_result/video_result báo có cấu hình nhận media.
- Nếu gặp đăng nhập lại hoặc giới hạn, dừng; không đổi tài khoản để vượt hạn mức.

Kiểm thử backend với dữ liệu giả, không phải xác nhận tạo ảnh/video trên Muse thật.
