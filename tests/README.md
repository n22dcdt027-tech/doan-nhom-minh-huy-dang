# Kiểm thử

Thư mục này chứa các bài kiểm thử của hệ thống. Kết quả mỗi lần chạy được ghi vào `tests/results/` dưới dạng JSON, Markdown và CSV.

## Các bài kiểm thử

| Tệp | Phạm vi | Cách chạy |
|---|---|---|
| `test_step2_esp32.py` | Tích hợp ESP32, webapp và ứng dụng desktop, không cần mạch thật | `python tests/test_step2_esp32.py` |
| `hardware_test.py` | Đo trên mạch ESP32 thật, bảy nhóm A đến G | `python tests/hardware_test.py` |
| `face_accuracy_test.py` | Rank-1, FAR, FRR và độ chính xác theo từng ngưỡng cosine | `python tests/face_accuracy_test.py --data tests/data/faces` |
| `perf_headcount_test.py` | FPS, độ chính xác đếm người và độ ổn định khi chạy lặp | `python tests/perf_headcount_test.py --images tests/data/headcount --labels tests/headcount_labels.json --faces tests/data/faces --minutes 3` |
| `src/webapp_standalone/test_webapp.py` | API và đồng bộ trạng thái của webapp | `python -m pytest src/webapp_standalone/test_webapp.py -v` |

`hardware_test.py` cần mạch ESP32 đã nạp firmware và cùng mạng LAN với máy tính. Các bài còn lại chạy trên máy trạm.

## Dữ liệu ảnh

Dữ liệu ảnh không nằm trong kho vì dung lượng và điều kiện sử dụng. Chạy một lần để tải:

```powershell
python tests/fetch_test_data.py
```

Script tải hai bộ:

- `tests/data/faces/`: 5 người, 123 ảnh, lấy từ bộ 5-celebrity-faces-dataset trong repo `udacity/CN-Face-Recognition`. Ảnh dùng cho bài đo nhận diện.
- `tests/data/headcount/`: 15 ảnh COCO val2017. Nhãn số người nằm ở `tests/headcount_labels.json`, tệp này có trong kho.

Có thể trỏ `--data` hoặc `--images` sang thư mục khác nếu nhóm có bộ ảnh lớp học riêng. Với bài đếm người, tệp nhãn có dạng `{"tên_ảnh.jpg": số_người_thật}`.

## Nguồn ảnh và giấy phép

Kho không phân phối lại ảnh. Script `fetch_test_data.py` tải ảnh về máy người dùng, còn kho chỉ lưu nhãn và đường dẫn.

| Bộ ảnh | Giấy phép | Nguồn | Trong kho |
|---|---|---|---|
| 5-celebrity-faces-dataset | Repo không khai báo giấy phép; ảnh được thu thập từ nhiều trang web | https://github.com/udacity/CN-Face-Recognition | Không có ảnh |
| COCO val2017 | Phần annotations theo CC BY 4.0; từng ảnh giữ giấy phép Flickr riêng | https://cocodataset.org/#termsofuse | Không có ảnh, chỉ có nhãn và đường dẫn |
| Ảnh lớp học Wikimedia Commons | CC BY, CC BY-SA hoặc public domain theo từng tệp | https://commons.wikimedia.org | Không có ảnh, không dùng trong kết quả đã công bố |

Khi dùng lại ảnh từ các nguồn này cho mục đích khác, cần kiểm tra giấy phép của từng ảnh và ghi công tác giả. Giấy phép của annotations COCO không áp dụng cho ảnh gốc.

## Kết quả đã chạy

### Kiểm thử phần cứng, 11/12/2026

Bảy nhóm A đến G đều đạt. Thời gian phản hồi HTTP qua IP trung bình 41,1 ms; độ trễ xác nhận relay 82,3 ms; phòng trống tắt hết thiết bị sau 5,22 giây. Số liệu đầy đủ ở `tests/results/hardware_test_20261211_174054.md`.

### Độ chính xác nhận diện, 12/12/2026

Bộ thử gồm 4 người quen và 1 người lạ, 40 ảnh gallery, 49 ảnh probe thật và 28 ảnh probe lạ. Rank-1 đúng 49/49. FAR bằng 0 ở mọi ngưỡng từ 0,30 đến 0,90. FRR tại ngưỡng mặc định 0,55 là 24,5 phần trăm; tại ngưỡng 0,40 còn 10,2 phần trăm. Thời gian trích embedding trung bình 40,24 ms.

Chi tiết ở `tests/results/face_accuracy_20261212_125703.md` và bảng đầy đủ trong tệp CSV cùng tên.

### Hiệu năng, đếm người và độ ổn định, 12/12/2026

YOLOv8n ở imgsz 1280 đạt 5,76 FPS, trung bình 173,7 ms một frame. Pipeline SCRFD và ArcFace đạt 17,9 FPS. Trên 15 ảnh COCO có nhãn, sai số tuyệt đối trung bình của phép đếm là 4,07 người và 40 phần trăm ảnh có sai số không quá 2 người. Lần chạy lặp 3 phút không phát sinh lỗi, FPS dao động 5,19 phần trăm.

Chi tiết ở `tests/results/perf_headcount_20261212_130505.md`.

## Lưu ý khi đọc kết quả

- Số đo phụ thuộc cấu hình máy và phiên bản thư viện. Khi chạy lại, ghi kèm tên máy và phiên bản Python.
- Bộ ảnh khuôn mặt là ảnh công khai của người nổi tiếng, không phải sinh viên trong lớp. Kết quả dùng để kiểm tra ngưỡng và so sánh các mức ngưỡng.
- Model đếm người huấn luyện trên SCUT-HEAD nên sai số cao khi chạy ảnh COCO ngoài miền. Con số MAE 4,07 chỉ dùng tham chiếu.
- Bài đo nhận diện giữ một người làm người lạ để đo FAR. Nếu muốn đo trên danh bạ lớn hơn, thay thư mục `tests/data/faces` bằng bộ ảnh có nhiều người hơn.
