# Ghi chú giấy phép: SmartClassroom

## 1. Thông tin đồ án

Đây là đồ án tốt nghiệp của nhóm sinh viên lớp D22CQDTDT01-N, Học viện Công nghệ Bưu chính Viễn thông,
Cơ sở TP. Hồ Chí Minh, năm 2026:

- Lê Hải Đăng (N22DCDT016)
- Nguyễn Duy Tuấn Minh (N22DCDT036)
- Nguyễn Minh Huy (N22DCDT027)

Giảng viên hướng dẫn: ThS. Trần Đình Đạt.

Mã nguồn, tài liệu, sơ đồ và số liệu kiểm thử trong kho được công bố cho mục đích học tập và tham khảo học
thuật. Khi dùng lại, ghi rõ nguồn và tên nhóm tác giả. Nhóm không bảo đảm tính phù hợp cho mục đích thương
mại hay vận hành thực tế.

## 2. Thành phần bên thứ ba

Các thành phần dưới đây thuộc bản quyền của tác giả gốc và giữ nguyên điều khoản giấy phép của họ.

| Thành phần | Vai trò trong đồ án | Ghi chú bản quyền |
|---|---|---|
| PyQt6 | Giao diện ứng dụng desktop | GPL v3 hoặc giấy phép thương mại của Riverbank Computing |
| FastAPI, Uvicorn, Jinja2, Starlette | Máy chủ webapp LAN | MIT hoặc BSD |
| ultralytics (YOLOv8) | Mô hình và quy trình đếm sĩ số | AGPL-3.0 |
| UniFace, InsightFace | SCRFD, ArcFace, MiniFASNet | Theo giấy phép của từng dự án gốc |
| OpenCV | Đọc luồng camera, xử lý ảnh | Apache License 2.0 |
| NumPy, pandas, XlsxWriter | Xử lý số liệu, xuất báo cáo Excel | BSD hoặc MIT |
| cryptography | Mã hóa AES-256-GCM | Apache License 2.0 hoặc BSD |
| zeroconf | Quảng bá và phân giải mDNS | LGPL-2.1 |
| PyTorch | Nền tảng suy luận cho YOLOv8 | BSD-3-Clause |
| Font Be Vietnam Pro | Font giao diện | SIL Open Font License 1.1 |
| Arduino core cho ESP32, Wire, WebServer, ESPmDNS | Firmware mạch điều khiển | LGPL-2.1 hoặc Apache License 2.0 |

Trọng số `models/yolov8n_scuthead.pt` dùng cho mục đích nghiên cứu và học tập. Người dùng cần kiểm tra điều
kiện sử dụng của bộ dữ liệu huấn luyện gốc trước khi triển khai ngoài phạm vi đồ án.

## 3. Dữ liệu sinh viên

Kho không kèm cơ sở dữ liệu điểm danh, ảnh chân dung, vector khuôn mặt hay thông tin cá nhân của sinh viên.
Các thư mục `data/`, `uploads/` và tệp `*.db` bị loại trừ trong `.gitignore`.

Khi chạy thử với người thật, cần có sự đồng ý của người tham gia và tuân thủ quy định về bảo vệ dữ liệu cá
nhân. Dữ liệu sinh trắc học là dữ liệu nhạy cảm, không được công khai hoặc chia sẻ ngoài phạm vi đồ án.

## 4. Ghi chú bảo mật

Các giá trị mặc định trong mã nguồn gồm tài khoản `admin` với mật khẩu `admin123`, khóa
`LOCAL_SECRET_KEY` trong `db.py` và `AP_PASS` trong firmware ESP32. Các giá trị này chỉ dùng cho môi
trường phát triển và trình diễn. Phải thay toàn bộ trước khi triển khai thật.
