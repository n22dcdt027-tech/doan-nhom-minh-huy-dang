# SmartClassroom: Hệ thống quản lý lớp học thông minh

Đồ án tốt nghiệp "Thiết kế hệ thống quản lý lớp học thông minh". Hệ thống điểm danh sinh viên bằng nhận
diện khuôn mặt, đếm sĩ số theo thời gian thực và điều khiển thiết bị phòng học (đèn, quạt, máy lạnh, còi)
qua mạch ESP32.

Kho lưu trữ gồm mã nguồn, bộ kiểm thử, kết quả kiểm thử và hồ sơ thiết kế phần cứng. Các tệp trong
`tests/results/` là bản ghi từ lần đo trên thiết bị thật, giữ nguyên số liệu gốc.

## Thông tin đồ án

| Nội dung | Chi tiết |
|---|---|
| Tên đề tài | Thiết kế hệ thống quản lý lớp học thông minh |
| Lớp | D22CQDTDT01-N |
| Giảng viên hướng dẫn | ThS. Trần Đình Đạt |
| Đơn vị | Học viện Công nghệ Bưu chính Viễn thông, Cơ sở TP. Hồ Chí Minh |
| Năm thực hiện | 2026 |

Ba thành viên thực hiện:

| STT | Họ và tên | Mã số sinh viên |
|---|---|---|
| 1 | Lê Hải Đăng | N22DCDT016 |
| 2 | Nguyễn Duy Tuấn Minh | N22DCDT036 |
| 3 | Nguyễn Minh Huy | N22DCDT027 |

## Tính năng chính

- Điểm danh bằng khuôn mặt: phát hiện bằng SCRFD, trích vector 512 chiều bằng ArcFace, so khớp cosine.
  Một lượt chỉ được ghi khi khuôn mặt khớp liên tục 3,0 giây và đạt tỷ lệ 70 % số khung hình. Hệ thống
  kiểm tra thêm kích thước mặt, góc quay và có thể bật chống giả mạo MiniFASNet.
- Đăng ký sinh viên: chụp từ webcam hoặc tải ảnh lên. Vector và ảnh chân dung được mã hóa trước khi lưu.
  Chế độ đăng ký bật thủ công hoặc theo lịch hẹn; trong thời gian đăng ký, cảnh báo người lạ tạm tắt.
- Đếm sĩ số: YOLOv8n kết hợp ByteTrack hoặc FastTrack trên camera thứ hai. Sĩ số được đẩy sang ESP32
  nhưng không ghi vào cơ sở dữ liệu.
- Webapp quản trị: máy chủ FastAPI và Uvicorn, mở được trên máy tính và điện thoại trong cùng mạng LAN.
  Dữ liệu dùng chung với ứng dụng desktop.
- Điều khiển phòng học: đọc nhiệt độ, độ ẩm từ SHT31, ánh sáng từ BH1750; đóng cắt ba kênh relay và còi
  theo ngưỡng hoặc theo lệnh thủ công.
- Quản lý lớp, ca học, sinh viên và báo cáo: chốt danh sách vắng, xuất tệp Excel có định dạng.
- Phân quyền bốn vai trò (super_admin, manager, teacher, technician). Tài khoản bị khóa tạm thời khi nhập
  sai mật khẩu nhiều lần; mọi thao tác quản trị được ghi nhật ký; vector và ảnh chân dung mã hóa AES-256-GCM.

## Kiến trúc hệ thống

Hệ thống có bốn thành phần.

| # | Thành phần | Công nghệ | Vai trò |
|---|---|---|---|
| 1 | Ứng dụng desktop | Python, PyQt6 | Giao diện chính, nhận diện khuôn mặt, đếm sĩ số, điều phối hệ thống |
| 2 | Webapp quản trị | FastAPI, Uvicorn, Jinja2 | Truy cập qua trình duyệt trong mạng LAN, đồng bộ trạng thái với ứng dụng desktop |
| 3 | Cơ sở dữ liệu | SQLite chế độ WAL | Lưu lớp, ca học, sinh viên, điểm danh, cấu hình; mã hóa dữ liệu sinh trắc học |
| 4 | Mạch điều khiển | ESP32 DevKit V1, Arduino | Đọc cảm biến, đóng cắt relay, phát còi, phục vụ HTTP API nội bộ |

```text
                                   Webcam / camera IP
                                            │
 ┌──────────────────────────────────────────▼──────────────────────────────────────────┐
 │ [1] ỨNG DỤNG DESKTOP: PyQt6 (giao diện và điều phối)                                │
 │     điểm danh: SCRFD, ArcFace, MiniFASNet                                           │
 │     đếm sĩ số: YOLOv8n, ByteTrack hoặc FastTrack                                    │
 │     webapp nhúng: FastAPI cổng 8000, mDNS .local                                    │
 └──────────────┬────────────────────────────┬────────────────────────────┬────────────┘
                │ HTTP LAN                   │ SQLite (WAL)               │ HTTP LAN
                ▼                            ▼                            ▼
   ┌────────────────────────┐   ┌────────────────────────┐   ┌────────────────────────┐
   │ [4] ESP32 DevKit V1    │   │ [3] CSDL cục bộ        │   │ [2] Webapp FastAPI     │
   │ 3 relay, còi, HTTP     │   │ data/attendance.db     │   │ Uvicorn, Jinja2        │
   │ Basic admin/admin123   │   │ lớp, ca, điểm danh     │   │ cổng 8000, mDNS        │
   └────────────────────────┘   └────────────────────────┘   └────────────────────────┘
   SHT31 (0x44), BH1750 (0x23), đèn, quạt, máy lạnh, còi
```

Luồng nghiệp vụ: sinh viên đứng trước camera cửa lớp, ứng dụng desktop xác thực khuôn mặt, ghi lượt vào
hoặc ra theo mốc giờ của ca. Webapp hiển thị dữ liệu và cho phép thao tác. Sĩ số và ngưỡng được gửi xuống
ESP32 để điều khiển thiết bị.

## Yêu cầu môi trường

- Windows 10 hoặc Windows 11. Bản thử nghiệm chạy trên Windows.
- Python 3.10 trở lên, khuyến nghị 3.13.
- Webcam USB hoặc camera IP. Có thể dùng tệp video để thử.
- Lần chạy đầu cần Internet để UniFace tải trọng số SCRFD, ArcFace, MiniFASNet về `~/.uniface/models`.
  Đổi vị trí lưu bằng biến môi trường `UNIFACE_CACHE_DIR`.
- Kiểm thử phần cứng cần mạch ESP32 đã nạp firmware và cùng mạng LAN với máy tính.
- Trọng số đếm sĩ số `models/yolov8n_scuthead.pt` có sẵn trong kho.

## Cài đặt từ mã nguồn

Chạy lệnh trong thư mục gốc của kho để các đường dẫn tương đối (`data/`, `assets/`, `configs/`,
`models/`) trỏ đúng chỗ.

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python app.py
```

Mã nguồn nằm trong `src/`. Nếu chạy `python app.py` ngay trong `src/`, cần đặt `assets/`, `configs/`,
`models/` cạnh `app.py`, vì chương trình đọc các thư mục này theo đường dẫn tương đối.

Lần chạy đầu, chương trình tạo `data/attendance.db`, hai ca học mặc định và tài khoản quản trị mặc định.
Ca 1 mở cổng 06:30, bắt đầu 07:30, kết thúc 11:30. Ca 2 mở cổng 12:30, bắt đầu 13:30, kết thúc 17:30.

## Chạy bản phát hành

Bản phát hành đóng gói bằng PyInstaller theo `src/SmartClassroom_Release.spec`.

```powershell
pyinstaller --clean -y src\SmartClassroom_Release.spec
```

Khi chạy, giữ `SmartClassroom_Release.exe` và thư mục `_internal` trong cùng một thư mục rồi nháy đúp tệp
`.exe`. Không tách tệp `.exe` ra khỏi thư mục và không đổi tên `_internal`. Bản phát hành không kèm cơ sở
dữ liệu và không kèm ảnh sinh viên.

## Tài khoản mặc định

| Vai trò | Tài khoản | Mật khẩu |
|---|---|---|
| Quản trị viên cấp cao | `admin` | `admin123` |

Đổi mật khẩu ngay sau lần đăng nhập đầu tiên, tại tab Thông tin Người Quản trị. Mật khẩu mặc định chỉ dùng
cho môi trường phát triển và trình diễn.

## Webapp quản trị

- Máy chủ webapp chạy ở cổng 8000 và tự khởi động cùng ứng dụng desktop. Bật hoặc tắt trong tab Cấu hình.
- Địa chỉ truy cập: `http://127.0.0.1:8000`, `http://webapp-smartclassroom.local:8000` hoặc
  `http://<IP-LAN-máy-trạm>:8000` từ điện thoại cùng mạng Wi-Fi.
- Chạy webapp độc lập, không mở giao diện desktop:

```powershell
python src\webapp_standalone\run_webapp.py --no-cameras
```

## Cấu hình ESP32

Firmware nằm ở `hardware/SmartClassroom_ESP32/SmartClassroom_ESP32.ino`, board `esp32dev`.

| Thông số | Giá trị mặc định |
|---|---|
| Điểm phát dự phòng | SSID `SmartClassroom`, mật khẩu `Classroom2026` |
| Trang cứu hộ Wi-Fi | `http://192.168.4.1` |
| Tên mDNS trong LAN | `smartclassroom.local` |
| Xác thực HTTP | Basic `admin` / `admin123` |

Quy trình kết nối: cấp nguồn, mạch thử vào Wi-Fi đã lưu. Nếu sau khoảng 12 giây vẫn chưa vào được, mạch mở
điểm phát `SmartClassroom` và phục vụ trang cứu hộ tại `192.168.4.1` để nhập Wi-Fi 2,4 GHz. Khi đã vào LAN,
mạch đăng ký tên `smartclassroom.local` và nhận lệnh từ ứng dụng desktop hoặc webapp.

Sơ đồ chân:

| Thành phần | Chân ESP32 | Ghi chú |
|---|---|---|
| Relay 1, đèn | GPIO 12 | Mức kích hoạt cao (`RELAY_ACTIVE_HIGH = true`) |
| Relay 2, quạt | GPIO 14 | Không bật đồng thời với máy lạnh ở chế độ tự động |
| Relay 3, máy lạnh | GPIO 27 | Điều khiển theo ngưỡng nhiệt độ |
| Còi | GPIO 26 | Kêu khi điểm danh hoặc có cảnh báo người lạ |
| SHT31 (0x44), BH1750 (0x23) | SDA GPIO 21, SCL GPIO 22 | Chu kỳ đọc 2 000 ms |

Ngưỡng tự động mặc định, chỉnh được trên ứng dụng hoặc webapp: đèn bật khi dưới 300 lux và tắt khi từ
400 lux; quạt bật khi từ 26 °C và tắt khi dưới 25 °C; máy lạnh bật khi từ 30 °C và tắt khi dưới 27 °C.
Phòng trống quá 300 giây thì ngắt toàn bộ thiết bị.

## Kiểm thử

Bộ kiểm thử gồm năm tệp. Hai bài đo nhận diện và hiệu năng cần dữ liệu ảnh; chạy `python tests/fetch_test_data.py` một lần để tải về `tests/data/`.

| Tệp | Phạm vi | Cách chạy |
|---|---|---|
| `tests/test_step2_esp32.py` | Tích hợp ESP32, webapp và ứng dụng desktop, không cần mạch | `python tests\test_step2_esp32.py` |
| `tests/hardware_test.py` | Đo trên mạch thật, bảy nhóm A đến G | `python tests\hardware_test.py` |
| `tests/face_accuracy_test.py` | Rank-1, FAR, FRR và độ chính xác theo từng ngưỡng cosine | `python tests\face_accuracy_test.py --data tests\data\faces` |
| `tests/perf_headcount_test.py` | FPS, độ chính xác đếm người và độ ổn định khi chạy lặp | `python tests\perf_headcount_test.py --images tests\data\headcount --labels tests\headcount_labels.json --faces tests\data\faces --minutes 3` |
| `src/webapp_standalone/test_webapp.py` | API và đồng bộ trạng thái của webapp | `python -m pytest src/webapp_standalone/test_webapp.py -v` |

`tests/hardware_test.py` chỉ chạy khi mạch ESP32 đã bật nguồn và cùng mạng LAN, truy cập được
`http://smartclassroom.local` hoặc nhận IP qua tham số. Các nhóm đo:

- A. Kết nối và mDNS, so sánh tên `.local` với địa chỉ IP.
- B. Cảm biến, lấy 30 mẫu trong 60 giây.
- C. Điều khiển từng kênh relay ở chế độ thủ công và đo độ trễ xác nhận.
- D. Đồng bộ sĩ số, gửi `n` rồi đọc lại.
- E. Ghi, đọc và khôi phục bảy ngưỡng cấu hình.
- F. Còi.
- G. Chế độ tự động và thời gian chờ phòng trống.

## Kết quả kiểm thử

Lần đo ngày 11/12/2026, từ 17:40:54 đến 17:42:38, tổng 103,5 giây. Thiết bị gồm ESP32 DevKit, SHT31,
ba relay và còi, xác thực HTTP Basic. Kết quả: 7/7 nhóm đạt.

| Nhóm | Kết quả | Số liệu chính |
|---|---|---|
| A. Kết nối và mDNS | Đạt | 20/20 lần gọi thành công; 41,1 ms trung bình qua IP (19,8 đến 79,2 ms) |
| B. Cảm biến | Đạt | 30/30 mẫu hợp lệ; 30,87 °C; 74,06 %RH; 180,36 lux |
| C. Điều khiển relay | Đạt | Độ trễ xác nhận trung bình 82,3 ms (58,4 đến 102,1 ms) |
| D. Đồng bộ sĩ số | Đạt | 4/4 mức `n` khớp sau khi đọc lại |
| E. Cấu hình ngưỡng | Đạt | 7/7 tham số ghi và khôi phục đúng |
| F. Còi | Đạt | HTTP 200, phản hồi 47,5 ms, thiết bị vẫn hoạt động |
| G. Chế độ tự động | Đạt | Phòng trống, relay tắt hết sau 5,22 s với cấu hình `wait` bằng 5 s |

Gọi qua tên `smartclassroom.local` tốn thêm khoảng 1 041 ms mỗi lần so với gọi bằng IP: 1 082,5 ms so với
41,1 ms. Phần chênh lệch nằm ở bước phân giải tên của máy chạy kiểm thử, không phải độ trễ của mạch. Vì vậy
các nhóm B đến G được đo trực tiếp qua IP.

Tệp số liệu, giữ nguyên bản gốc:

- `tests/results/hardware_test_20261211_174054.md`: báo cáo đầy đủ, gồm bảng A đến G và trạng thái khôi phục.
- `tests/results/hardware_test_20261211_174054.json`: số liệu thô và phần tóm tắt.
- `tests/results/hardware_test_20261211_174054.csv`: 30 mẫu cảm biến.

### Đo nhận diện và hiệu năng, 12/12/2026

Chạy trên máy trạm Windows, Python 3.13.7, dùng model SCRFD 500M, ArcFace MNet và YOLOv8n có sẵn trong kho.

Bộ ảnh khuôn mặt gồm bốn người quen và một người lạ, 40 ảnh gallery, 49 ảnh probe thật và 28 ảnh probe lạ. Rank-1 đúng 49/49. FAR bằng 0 ở mọi ngưỡng từ 0,30 đến 0,90. FRR tại ngưỡng 0,55 khoảng 25 phần trăm; hạ xuống 0,40 còn 10,2 phần trăm. Thời gian trích embedding trung bình 40,24 ms.

YOLOv8n ở imgsz 1280 đạt 5,76 FPS, trung bình 173,7 ms một frame và p95 268,5 ms. Pipeline SCRFD và ArcFace đạt 17,9 FPS. Trên 15 ảnh COCO có nhãn, phép đếm người cho MAE 4,07, RMSE 5,27 và 40 phần trăm ảnh có sai số không quá 2 người. Lần chạy lặp 3 phút không phát sinh lỗi, FPS dao động 5,19 phần trăm, RAM giảm từ 557,8 MB xuống 538,7 MB.

Tệp kết quả:

- `tests/results/face_accuracy_20261212_125703.md`: bảng ngưỡng và nhận xét.
- `tests/results/face_accuracy_20261212_125703.csv`: toàn bộ 31 ngưỡng.
- `tests/results/face_accuracy_20261212_125703.json`: số liệu thô.
- `tests/results/perf_headcount_20261212_130505.md`: FPS, sai số từng ảnh và độ ổn định.
- `tests/results/perf_headcount_20261212_130505.json`: số liệu thô.

Hướng dẫn chạy lại, nguồn ảnh và giấy phép nằm ở `tests/README.md`.

## Cấu trúc thư mục

```text
github_repo/
├── README.md
├── .gitignore
├── requirements.txt
├── LICENSE_NOTE.md
├── src/                      # Mã nguồn ứng dụng
│   ├── app.py                # Ứng dụng desktop PyQt6
│   ├── attendance_logic.py   # Quy tắc ca học, vào ra, lịch hẹn đăng ký
│   ├── camera_worker.py      # Luồng camera điểm danh và đếm sĩ số
│   ├── db.py                 # SQLite, nâng cấp lược đồ, mã hóa, nhật ký
│   ├── esp32_bridge.py       # Cầu nối HTTP tới ESP32
│   ├── face_engine.py        # SCRFD, ArcFace, MiniFASNet
│   ├── rthook_chdir.py       # Hook cho bản đóng gói PyInstaller
│   ├── SmartClassroom_Release.spec
│   └── webapp_standalone/    # Webapp FastAPI: server, runtime, static, templates
├── configs/                  # Cấu hình tracker ByteTrack, FastTrack
├── assets/                   # Icon giao diện
├── models/                   # yolov8n_scuthead.pt
├── hardware/                 # Firmware ESP32 và thiết kế Altium
│   ├── SmartClassroom_ESP32/SmartClassroom_ESP32.ino
│   └── ESP32_devkit_SHT31_3Relay/   # PrjPcb, SchDoc, PcbDoc, DRC
├── tests/                    # Kiểm thử tích hợp, phần cứng và đo hiệu năng
│   ├── README.md
│   ├── test_step2_esp32.py
│   ├── hardware_test.py
│   ├── face_accuracy_test.py
│   ├── perf_headcount_test.py
│   ├── fetch_test_data.py    # Tải dữ liệu ảnh cho hai bài đo
│   └── results/              # md, json, csv của các lần đo
├── docs/                     # Danh mục linh kiện
│   └── BOM_ESP32_devkit_SHT31_3Relay.xlsx
```

## Ghi chú về font chữ

Bộ font Be Vietnam Pro chỉ có một bản tại `src/webapp_standalone/static/fonts/`. Webapp phục vụ font qua
đường dẫn `/static/fonts/`; ứng dụng desktop nạp font từ cùng thư mục này khi khởi động. Vì vậy không cần
bản sao thứ hai trong `assets/`.

## Ghi chú phần cứng

- Vi điều khiển: ESP32 DevKit V1 (ESP32-WROOM-32), nạp bằng Arduino IDE hoặc PlatformIO.
- Cảm biến: SHT31 ở địa chỉ I2C `0x44` đo nhiệt độ và độ ẩm; BH1750 ở địa chỉ `0x23` đo cường độ sáng.
- Nguồn vào 12 V qua terminal 2 chân HD2. Module LM2596 hạ xuống 5 V cấp cho ESP32 và còi; ổn áp trên DevKit tạo 3,3 V cho cảm biến. Tụ lọc 100 µF/16 V và diode 1N4007 bảo vệ nguồn.
- Relay: ba kênh SPDT 10 A loại 12 V. Mỗi kênh có transistor C1815, điện trở cực base 360 Ω, điện trở kéo
  xuống 10 kΩ, diode dập xung 1N4007 và LED chỉ thị.
- Còi: buzzer hai chân 5 V, điều khiển qua transistor C1815, mức kích hoạt cao.
- Danh mục linh kiện đầy đủ ở `docs/BOM_ESP32_devkit_SHT31_3Relay.xlsx`. Thiết kế nguyên lý và mạch in
  trong `hardware/ESP32_devkit_SHT31_3Relay/`, mở bằng Altium Designer. Kết quả kiểm tra quy tắc thiết kế
  nằm trong `Project Outputs .../Design Rule Check*.html`.

## Hạn chế đã biết

- Hệ thống chạy cục bộ trên một máy trạm, chưa có cơ chế đồng bộ nhiều máy chủ.
- Nhận diện khuôn mặt phụ thuộc ánh sáng và tư thế. Khi ngoại hình thay đổi nhiều, cần đăng ký lại.
- Cảm biến ánh sáng dao động từ 126,7 đến 188,3 lux trong 60 giây. Ngưỡng đèn cần chọn theo từng phòng để
  tránh bật tắt luân phiên.
- Đếm sĩ số bằng YOLOv8n có thể sai khi sinh viên ngồi che nhau hoặc ra vào cùng lúc.
- Trên một số máy Windows, gọi qua tên `.local` chậm hơn gọi bằng IP khoảng 1 041 ms. Nên dùng IP khi cần
  độ trễ thấp.
- Firmware chưa có HTTPS, chỉ dùng xác thực HTTP Basic. Cấu hình này phù hợp mạng nội bộ, không nên mở ra
  Internet.
- Mật khẩu mặc định và khóa AES trong mã nguồn chỉ dùng cho trình diễn. Phải thay trước khi triển khai thật.

## Miễn trừ dữ liệu sinh viên

Kho lưu trữ không chứa cơ sở dữ liệu thật, ảnh chân dung, vector khuôn mặt hay thông tin cá nhân của sinh
viên. Các thư mục `data/`, `uploads/` và mọi tệp `*.db` bị loại trừ trong `.gitignore` và không được đưa
lên kho. Khi chạy thử, chương trình tự sinh cơ sở dữ liệu trống trên máy người dùng.

## Giấy phép và trích dẫn

Đây là sản phẩm học tập của nhóm sinh viên. Mã nguồn được chia sẻ cho mục đích học thuật và tham khảo.
Các thư viện bên thứ ba giữ nguyên bản quyền của chúng. Chi tiết ở `LICENSE_NOTE.md`.

## Danh mục linh kiện

Bảng dưới liệt kê linh kiện trên bo mạch theo ký hiệu mạch đã lắp. Tệp BOM xuất từ Altium nằm ở
`docs/BOM_ESP32_devkit_SHT31_3Relay.xlsx`.

| Nhóm | Ký hiệu | Linh kiện | Thông số | Chức năng | SL |
|---|---|---|---|---|---|
| Xử lý trung tâm | U1 | ESP32 DevKit V1 | ESP32-WROOM-32, Wi-Fi 2,4 GHz | Chạy firmware, đọc cảm biến, điều khiển relay và còi, phục vụ HTTP API nội bộ | 1 |
| Nguồn | PS1 | Module LM2596 | Hạ áp 12 V xuống 5 V, dòng ra định mức 2 A | Cấp 5 V cho ESP32 và còi; cảm biến lấy 3,3 V từ DevKit | 1 |
| Nguồn | C1 | Tụ hóa | 100 µF / 16 V | Lọc đầu ra rail 5 V | 1 |
| Nguồn | C2 | Tụ hóa | 100 µF / 16 V | Lọc đầu ra rail 5 V | 1 |
| Nguồn | C3 | Tụ hóa | 220 µF / 25 V | Lọc đầu vào nguồn 12 V | 1 |
| Cảm biến | U2 | Module SHT31 | I2C địa chỉ 0x44, đo nhiệt độ và độ ẩm | Cung cấp số liệu nhiệt độ, độ ẩm cho logic điều khiển quạt và máy lạnh | 1 |
| Cảm biến | U3 | Module BH1750 | I2C địa chỉ 0x23, đo cường độ sáng | Cung cấp số liệu lux cho ngưỡng bật tắt đèn | 1 |
| Kết nối cảm biến | J1, J2 | Jumper 4 chân | 3V3, GND, SCL, SDA | Cho phép tháo hoặc thay module cảm biến | 2 |
| Điều khiển tải | RL1, RL2, RL3 | Relay Songle SRD-12VDC-SL-C | SPDT, tiếp điểm 10 A, cuộn 12 V | Đóng cắt đèn, quạt, máy lạnh | 3 |
| Điều khiển tải | Q1, Q2, Q3, Q4 | Transistor C1815 | NPN, 600 mW, chân ECB | Khuếch đại dòng từ chân GPIO: ba transistor cho ba kênh relay, một cho còi | 4 |
| Điều khiển tải | R2, R5, R7, R10 | Điện trở | 360 Ω | Hạn dòng cực base của C1815 | 4 |
| Điều khiển tải | R1, R3, R4, R6, R8, R9, R11 | Điện trở | 10 kΩ | Bốn điện trở kéo cực base xuống đất; ba điện trở hạn dòng cho LED chỉ thị | 7 |
| Bảo vệ | D1, D2, D3 | Diode 1N4007 | 1 A, 1 000 V | Dập xung cảm ứng khi cuộn relay ngắt | 3 |
| Chỉ thị | LED1, LED2, LED3 | LED 3 mm | Đỏ hoặc xanh | Báo trạng thái đóng cắt của từng kênh relay | 3 |
| Còi | LS1 | Buzzer 2 chân | 5 V, mức kích hoạt cao | Kêu khi điểm danh hoặc cảnh báo người lạ | 1 |
| Nguồn vào | HD2 | Terminal 2 chân | 12 V và GND | Nhận nguồn 12 V cho bo | 1 |
| Đầu ra tải | HD1, HD3, HD4 | Header 3 chân | Bố trí chân COM, NO, NC | Đưa tiếp điểm relay ra ngoài để đấu tải | 3 |

Hai module cảm biến lắp ngoài qua jumper nên không có trong BOM xuất từ Altium. Bo thực tế hàn
360 Ω cho bốn vị trí base và 10 kΩ cho ba vị trí LED; các giá trị này khớp với mạch đã lắp.
