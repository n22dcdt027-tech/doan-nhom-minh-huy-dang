"""Quản lý runtime headless (DB, AI camera workers, bộ đệm khung hình JPEG, Debug Mode) cho Webapp độc lập."""
from __future__ import annotations

import json
import os
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")
os.environ.setdefault("OPENCV_VIDEOIO_DEBUG", "0")
import re
import socket
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta

import cv2
try:
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
except Exception:
    pass
import numpy as np
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QObject, pyqtSignal

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from attendance_logic import (
    ADMIN_AUDIT_ACTION_MAP,
    AttendanceLogic,
    format_datetime_str,
    parse_registration_schedules,
    validate_registration_schedules,
    validate_schedule_chronology,
)
from camera_worker import CameraWorker, PersonCountWorker
from db import DatabaseManager
from esp32_bridge import Esp32Bridge
from face_engine import FaceEngine

STATUS_DISPLAY_MAP = {
    "DUNG_GIO": ("Đúng giờ", "#16a34a"),
    "DI_TRE": ("Đi trễ", "#d97706"),
    "VE_SOM": ("Về sớm", "#2563eb"),
    "HOAN_THANH": ("Hoàn thành", "#16a34a"),
    "VANG": ("Vắng mặt", "#dc2626"),
    "CANH_BAO": ("Cảnh báo Người lạ", "#dc2626"),
    "COOLDOWN": ("Chờ quét lại", "#6b7280"),
    "TOO_EARLY": ("Chưa mở cổng", "#d97706"),
    "ALREADY_CHECKED_IN": ("Đã điểm danh", "#4b5563"),
    "ALREADY_CHECKED_OUT": ("Đã check-out", "#4b5563"),
    "NO_CHECK_IN": ("Chưa check-in", "#d97706"),
    "CLASS_ENDED": ("Ca đã kết thúc", "#6b7280"),
    "ABSENT": ("Đã ghi nhận vắng", "#dc2626"),
    "TU_CHOI": ("Từ chối", "#dc2626"),
}

ROLE_LABELS = {
    "super_admin": "Quản trị viên cấp cao",
    "manager": "Giáo vụ",
    "teacher": "Giáo viên",
    "technician": "Kỹ thuật viên",
}


def get_status_display(status: str) -> tuple[str, str]:
    """Trả về (nhãn hiển thị tiếng Việt, mã màu hex)."""
    return STATUS_DISPLAY_MAP.get(status, (status or "--", "#111827"))


def format_time_str(time_str: str, use_ampm: bool = False) -> str:
    """Định dạng chuỗi giờ HH:MM[:SS] sang 24h hoặc 12h AM/PM."""
    s = (time_str or "").strip()
    if not s:
        return ""
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%I:%M:%S %p" if use_ampm else "%H:%M:%S")
        except ValueError:
            continue
    return s


def encode_placeholder_jpeg(title: str, subtitle: str) -> bytes:
    """Tạo ảnh JPEG giữ chỗ khi camera chưa có tín hiệu hoặc chạy ở chế độ không camera."""
    blank = np.zeros((360, 640, 3), dtype=np.uint8)
    blank[:] = (22, 24, 29)
    cv2.rectangle(blank, (8, 8), (631, 351), (75, 85, 99), 2)
    cv2.putText(blank, title, (36, 155), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (243, 244, 246), 2)
    cv2.putText(blank, subtitle, (36, 200), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (156, 163, 175), 1)
    ok, buf = cv2.imencode(".jpg", blank, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
    return buf.tobytes() if ok else b""


def normalize_web_host(raw_host: str | None) -> tuple[bool, str, str]:
    """Chuẩn hóa và kiểm tra địa chỉ Host/mDNS cho Webapp LAN."""
    clean = (raw_host or "").strip().lower()
    if "://" in clean:
        clean = clean.split("://", 1)[1]
    clean = clean.split("/", 1)[0].strip()
    if ":" in clean:
        host_part, port_part = clean.rsplit(":", 1)
        if port_part.isdigit():
            clean = host_part.strip()
    if not clean:
        return True, "webapp-smartclassroom.local", ""
    if "." not in clean:
        clean = f"{clean}.local"
    if clean.endswith(".local"):
        stem = clean[:-6]
        if not stem or "." in stem or not re.match(r"^[a-z0-9-]+$", stem):
            return False, "", "Tên miền .local chỉ hỗ trợ 1 nhãn chữ cái, số hoặc gạch ngang, ví dụ: webapp-smartclassroom.local."
    return True, clean, ""


def _is_virtual_adapter_name(name: str) -> bool:
    low = (name or "").lower()
    keywords = (
        "virtualbox",
        "host-only",
        "vmware",
        "hyper-v",
        "vethernet",
        "wsl",
        "docker",
        "loopback",
        "wi-fi direct",
        "bluetooth",
        "teredo",
        "isatap",
        "tap-",
        "tun",
        "vpn",
    )
    return any(kw in low for kw in keywords)


def get_lan_ips() -> list[str]:
    """Lấy danh sách IP mạng nội bộ (Wi-Fi/LAN thật) của máy hiện tại."""
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith(("127.", "169.254.")):
            ips.append(ip)
    except Exception:
        pass
    try:
        import ifaddr

        for adapter in ifaddr.get_adapters():
            adapter_label = f"{getattr(adapter, 'nice_name', '')} {getattr(adapter, 'name', '')}"
            if _is_virtual_adapter_name(adapter_label):
                continue
            for ip_obj in getattr(adapter, "ips", []):
                ip = getattr(ip_obj, "ip", None)
                if (
                    isinstance(ip, str)
                    and not ip.startswith(("127.", "169.254."))
                    and ip not in ips
                ):
                    ips.append(ip)
    except Exception:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if ip and not ip.startswith(("127.", "169.254.")) and ip not in ips:
                    ips.append(ip)
        except Exception:
            pass
    return ips


class WebappRuntime(QObject):
    """Điều phối dữ liệu dùng chung giữa SQLite, các luồng AI camera và FastAPI."""

    sig_reload_cache = pyqtSignal()
    sig_settings_saved = pyqtSignal()
    sig_debug_mode_changed = pyqtSignal(bool, object, bool)
    sig_debug_time_changed = pyqtSignal(object, object)
    sig_multiple_scans_changed = pyqtSignal(bool)
    sig_mock_data_changed = pyqtSignal()
    sig_scan_simulated = pyqtSignal(dict, str, bool, str, str, object)
    sig_stranger_simulated = pyqtSignal(str)
    sig_attendance_changed = pyqtSignal()
    sig_registration_mode_changed = pyqtSignal()
    sig_admin_users_changed = pyqtSignal(int)

    def __init__(
        self,
        db_path: str = "data/attendance.db",
        start_cameras: bool = True,
        enable_esp32: bool = True,
        db: DatabaseManager | None = None,
        attendance_logic: AttendanceLogic | None = None,
        esp32: Esp32Bridge | None = None,
        debug_mgr=None,
        parent=None,
    ):
        super().__init__(parent)
        self._own_db = db is None
        self.db = db if db is not None else DatabaseManager(db_path=db_path)
        if self._own_db:
            self.db.reload_cache_cb = self.reload_student_cache

        self.start_cameras_enabled = bool(start_cameras)
        self.face_engine = None
        self.attendance_logic = attendance_logic if attendance_logic is not None else AttendanceLogic(self.db, cooldown_seconds=60)
        self.student_cache = self.db.load_cached_embeddings()
        self.external_debug_mgr = debug_mgr

        self.worker_in: CameraWorker | None = None
        self.worker_out: PersonCountWorker | None = None
        self._own_esp32 = esp32 is None
        self.esp32 = esp32 if esp32 is not None else Esp32Bridge(self.db, auto_start=bool(enable_esp32), parent=self)

        self._lock = threading.RLock()
        self._frames: dict[str, bytes] = {
            "IN": encode_placeholder_jpeg("CAMERA CUA LOP", "Dang khoi tao hoac chua co tin hieu..."),
            "COUNT": encode_placeholder_jpeg("CAMERA GAN TUONG", "Dang khoi tao hoac chua co tin hieu..."),
        }
        self._frame_seq: dict[str, int] = {"IN": 0, "COUNT": 0}
        self._frame_ts: dict[str, float] = {"IN": 0.0, "COUNT": 0.0}

        self._headcount: int = 0
        self._headcount_delta: str = "Ổn định"
        self._headcount_stats: dict = {
            "count": 0,
            "raw_count": 0,
            "delta": "Ổn định",
            "entered": 0,
            "exited": 0,
            "fps": 0.0,
            "infer_ms": 0.0,
        }
        self._last_card: dict = {
            "name": "Chưa có lượt quét",
            "student_code": "--",
            "status": "--",
            "status_label": "--",
            "status_color": "#6b7280",
            "time_str": "--",
            "source": "none",
        }
        self._live_alerts: deque[dict] = deque(maxlen=30)
        self._stranger_last_logged_ts: float = 0.0

        # Đồng hồ giả lập cho Chế độ Debug (tương đương DebugManager trong app.py)
        self._debug_frozen: bool = False
        self._debug_base_dt: datetime = datetime.now()
        self._debug_base_wall_time: float = time.time()

        if self.start_cameras_enabled:
            self.start_workers()

    def reload_student_cache(self):
        cache = self.db.load_cached_embeddings()
        with self._lock:
            self.student_cache = cache
        self.sig_reload_cache.emit()

    def attach_external_workers(self, worker_in, worker_out):
        """Gắn tham chiếu worker của MainWindow (app.py) để Webapp đọc đúng FPS/latency."""
        with self._lock:
            self.worker_in = worker_in
            self.worker_out = worker_out

    def push_qimage(self, qimg, camera_type: str):
        """Nhận khung hình từ MainWindow để phát ra luồng MJPEG của Webapp."""
        self._on_frame_ready(qimg, camera_type)

    def push_headcount_snapshot(self, count: int, delta_text: str, stats: dict):
        """Đồng bộ nhanh sĩ số từ MainWindow vào telemetry Webapp (không gửi trùng lệnh ESP32)."""
        with self._lock:
            self._headcount = int(count)
            self._headcount_delta = str(delta_text or "Ổn định")
            self._headcount_stats = dict(stats or {})

    def push_card_snapshot(
        self,
        name: str,
        student_code: str,
        status: str,
        status_label: str,
        status_color: str,
        time_str: str,
        source: str = "main",
    ):
        """Đồng bộ thẻ sinh viên/cảnh báo mới nhất từ app desktop lên Webapp."""
        with self._lock:
            self._last_card = {
                "name": name,
                "student_code": student_code,
                "status": status,
                "status_label": status_label,
                "status_color": status_color,
                "time_str": time_str,
                "source": source,
            }

    def push_alert_snapshot(self, time_str: str, status_label: str, description: str, camera: str = "Cửa Điểm Danh"):
        """Đồng bộ cảnh báo người lạ mới nhất từ app desktop lên Webapp."""
        with self._lock:
            self._live_alerts.appendleft({
                "time": time_str,
                "camera": camera,
                "status_label": status_label,
                "description": description,
            })

    def push_attendance_changed(self):
        """Thông báo MainWindow làm mới bảng điểm danh/sinh viên khi có thay đổi từ Webapp."""
        self.sig_attendance_changed.emit()

    def push_admin_users_changed(self, target_uid: int = 0):
        """Thông báo MainWindow làm mới hồ sơ, danh sách tài khoản và nhật ký quản trị."""
        self.sig_admin_users_changed.emit(int(target_uid or 0))

    def capture_avatar_from_camera(self, camera_key: str = "IN") -> np.ndarray | None:
        """Lấy khung hình camera trực tiếp mới nhất và cắt vuông ở giữa làm ảnh đại diện."""
        keys = ["IN", "COUNT"] if camera_key == "IN" else ["COUNT", "IN"]
        jpg_bytes = None
        now_ts = time.time()
        with self._lock:
            for k in keys:
                if self._frame_ts.get(k, 0.0) > 0 and (now_ts - self._frame_ts[k]) < 15.0:
                    jpg_bytes = self._frames.get(k)
                    if jpg_bytes:
                        break
        if not jpg_bytes:
            return None
        img = cv2.imdecode(np.frombuffer(jpg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        h, w = img.shape[:2]
        size = min(h, w)
        if size <= 0:
            return None
        y0 = (h - size) // 2
        x0 = (w - size) // 2
        return img[y0:y0 + size, x0:x0 + size].copy()

    def get_avatar_dir(self) -> str:
        """Thư mục lưu ảnh đại diện mã hóa theo vị trí CSDL hiện tại."""
        base_dir = os.path.dirname(str(getattr(self.db, "db_path", "data/attendance.db") or "data/attendance.db"))
        avatar_dir = os.path.join(base_dir or "data", "avatars")
        os.makedirs(avatar_dir, exist_ok=True)
        return avatar_dir

    def cleanup_old_avatar(self, old_avatar: str, uname: str, keep_path: str = ""):
        """Xóa các tệp ảnh đại diện cũ/di sản để tránh rác đĩa."""
        if old_avatar and os.path.exists(old_avatar):
            if not keep_path or os.path.abspath(old_avatar) != os.path.abspath(keep_path):
                try:
                    os.remove(old_avatar)
                except Exception:
                    pass
        if uname:
            avatar_dir = self.get_avatar_dir()
            for ext in [".enc", ".jpg", ".jpeg", ".png", ".bmp", ".webp"]:
                legacy = os.path.join(avatar_dir, f"{uname}_avatar{ext}")
                if os.path.exists(legacy) and (not keep_path or os.path.abspath(legacy) != os.path.abspath(keep_path)):
                    try:
                        os.remove(legacy)
                    except Exception:
                        pass

    def get_student_cache(self):
        with self._lock:
            return self.student_cache

    def start_workers(self):
        """Khởi động luồng Camera Cửa Lớp và Camera Đếm Sĩ Số."""
        if self.face_engine is None:
            face_threshold = float(self.db.get_setting("face_threshold", "0.55") or "0.55")
            self.face_engine = FaceEngine(threshold=face_threshold)

        self.stop_workers()

        cam_in_src = self.db.get_setting("camera_in", "0")
        cam_out_src = self.db.get_setting("camera_out", "1")
        hc_conf = float(self.db.get_setting("headcount_conf", "0.25") or "0.25")

        self.worker_in = CameraWorker(
            cam_in_src,
            "IN",
            self.face_engine,
            self.get_student_cache,
            self.db,
            parent=self,
        )
        self.worker_in.frame_ready.connect(self._on_frame_ready)
        self.worker_in.student_detected.connect(self._on_student_detected)
        self.worker_in.stranger_detected.connect(self._on_stranger_detected)
        self.worker_in.no_face_detected.connect(self._on_no_face_detected)
        self.worker_in.start()

        model_path = os.path.join(ROOT_DIR, "models", "yolov8n_scuthead.pt")
        self.worker_out = PersonCountWorker(
            cam_out_src,
            conf_threshold=hc_conf,
            model_name=model_path,
            parent=self,
        )
        self.worker_out.frame_ready.connect(self._on_frame_ready)
        self.worker_out.count_updated.connect(self._on_headcount_updated)
        self.worker_out.start()

    def stop_workers(self):
        """Dừng an toàn các luồng camera."""
        if self.worker_in is not None:
            self.worker_in.stop()
            self.worker_in = None
        if self.worker_out is not None:
            self.worker_out.stop()
            self.worker_out = None

    def shutdown(self):
        """Dọn dẹp khi tắt máy chủ Webapp."""
        if self._own_db:
            if getattr(self.db, "is_debug", False):
                try:
                    self.db.clear_mock_students_and_classes()
                    self.db.clear_debug_registration_schedules()
                    self.db.clear_debug_manual_registration_mode()
                except Exception:
                    pass
            if self.db.get_setting("reg_manual_debug_active", "0") == "1":
                try:
                    self.db.clear_debug_manual_registration_mode()
                except Exception:
                    pass
            if self.db.get_setting("reg_manual_active", "0") == "1":
                try:
                    self.attendance_logic.set_manual_registration_mode(
                        False, now_dt=self.get_current_datetime(), actor_username="system", scope="main"
                    )
                except Exception:
                    pass
        if self.start_cameras_enabled:
            self.stop_workers()
        if self._own_esp32:
            self.esp32.stop()

    def _on_frame_ready(self, qimg, camera_type: str):
        key = "IN" if camera_type == "IN" else "COUNT"
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        qimg.save(buf, "JPEG", 75)
        buf.close()
        jpg_bytes = bytes(ba.data())
        if not jpg_bytes:
            return
        with self._lock:
            self._frames[key] = jpg_bytes
            self._frame_seq[key] += 1
            self._frame_ts[key] = time.time()

    def _on_headcount_updated(self, count: int, delta_text: str, stats: dict):
        with self._lock:
            self._headcount = int(count)
            self._headcount_delta = str(delta_text or "Ổn định")
            self._headcount_stats = dict(stats or {})
        self.esp32.set_headcount(int(count))

    def _on_student_detected(self, student: dict, camera_type: str):
        self.attendance_logic.reset_stranger(camera_type)
        now_str = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._last_card = {
                "name": student.get("full_name", "--"),
                "student_code": student.get("student_code", "--"),
                "status": "DETECTED",
                "status_label": "Nhận diện trực tiếp",
                "status_color": "#16a34a",
                "time_str": now_str,
                "source": "live",
            }

    def _on_no_face_detected(self, camera_type: str):
        self.attendance_logic.reset_stranger(camera_type)

    def _on_stranger_detected(self, camera_type: str):
        if self.worker_in is not None and getattr(self.worker_in, "pause_attendance", False) is True:
            self.attendance_logic.reset_stranger(camera_type)
            return
        reg_state = self.attendance_logic.evaluate_registration_mode(self.get_current_datetime())
        if reg_state.get("suppress_stranger_alerts"):
            self.attendance_logic.reset_stranger(camera_type)
            return
        triggered = self.attendance_logic.handle_stranger(camera_type)
        now_ts = time.time()
        if triggered and (now_ts - self._stranger_last_logged_ts >= 5.0):
            self._stranger_last_logged_ts = now_ts
            now_str = datetime.now().strftime("%H:%M:%S")
            lbl, color = get_status_display("CANH_BAO")
            with self._lock:
                self._last_card = {
                    "name": "NGƯỜI LẠ",
                    "student_code": "Chưa đăng ký",
                    "status": "CANH_BAO",
                    "status_label": lbl,
                    "status_color": color,
                    "time_str": now_str,
                    "source": "alert",
                }
                self._live_alerts.appendleft({
                    "time": now_str,
                    "camera": "Cửa Điểm Danh",
                    "status_label": lbl,
                    "description": "Phát hiện người chưa đăng ký liên tục trước camera",
                })
            self.esp32.trigger_stranger_beep()

    def get_frame(self, camera_key: str) -> tuple[bytes, int]:
        key = "IN" if camera_key == "IN" else "COUNT"
        with self._lock:
            return self._frames[key], self._frame_seq[key]

    def get_current_datetime(self) -> datetime:
        """Trả về thời gian hiện tại (giả lập nếu Debug đang bật, ngược lại dùng giờ hệ thống)."""
        if self.external_debug_mgr is not None:
            return self.external_debug_mgr.get_current_datetime()
        with self._lock:
            if not self.db.is_debug:
                return datetime.now()
            if self._debug_frozen:
                return self._debug_base_dt
            elapsed = time.time() - self._debug_base_wall_time
            return self._debug_base_dt + timedelta(seconds=elapsed)

    def set_debug_mode(
        self,
        enabled: bool,
        actor_username: str = "admin",
        actor_id: int | None = None,
        custom_dt: datetime | None = None,
        frozen: bool = False,
    ) -> bool:
        """Bật/tắt Chế độ Debug dùng bảng attendance_debug tách biệt và đồng hồ giả lập."""
        with self._lock:
            self.db.set_debug_mode(bool(enabled))
            self.attendance_logic.set_debug_mode(bool(enabled))
            if enabled:
                self._debug_frozen = bool(frozen)
                self._debug_base_dt = custom_dt if custom_dt is not None else datetime.now()
                self._debug_base_wall_time = time.time()
            else:
                self._debug_frozen = False
                self._debug_base_dt = datetime.now()
                self._debug_base_wall_time = time.time()
                self.db.clear_mock_students_and_classes()
                self.db.clear_debug_registration_schedules()
                self.db.clear_debug_manual_registration_mode()
                if self._last_card.get("source") == "debug":
                    self._last_card = {
                        "name": "Chưa có lượt quét",
                        "student_code": "--",
                        "status": "--",
                        "status_label": "--",
                        "status_color": "#6b7280",
                        "time_str": "--",
                        "source": "none",
                    }
            self.reload_student_cache()
            self.db.log_admin_audit(
                actor_id,
                actor_username,
                "WEB_DEBUG_TOGGLE",
                f"{'Bật' if enabled else 'Tắt'} Chế độ Debug từ Webapp",
            )
            self.sig_debug_mode_changed.emit(bool(enabled), custom_dt, bool(frozen))
            res_debug = bool(self.db.is_debug)
        if not enabled and self.esp32.enabled:
            self.esp32.set_mode(True)
        return res_debug

    def set_debug_time(self, new_dt: datetime, frozen: bool | None = None) -> datetime:
        """Cập nhật mốc thời gian giả lập."""
        with self._lock:
            self._debug_base_dt = new_dt
            self._debug_base_wall_time = time.time()
            if frozen is not None:
                self._debug_frozen = bool(frozen)
            self.sig_debug_time_changed.emit(new_dt, frozen)
            return self.get_current_datetime()

    def adjust_debug_time(self, hours: int = 0, minutes: int = 0, seconds: int = 0) -> datetime:
        """Dịch chuyển đồng hồ giả lập theo bước giờ/phút/giây."""
        with self._lock:
            curr = self.get_current_datetime()
            new_dt = curr + timedelta(hours=hours, minutes=minutes, seconds=seconds)
            self._debug_base_dt = new_dt
            self._debug_base_wall_time = time.time()
            self.sig_debug_time_changed.emit(new_dt, None)
            return self.get_current_datetime()

    def set_allow_multiple_debug_scans(self, enabled: bool) -> bool:
        """Bật/tắt cho phép quét nhiều lần trong một ca khi Debug (lưu chung vào settings)."""
        val = "1" if enabled else "0"
        self.db.set_setting("debug_allow_multiple_scans", val)
        self.attendance_logic.allow_multiple_debug_scans = bool(enabled)
        self.sig_multiple_scans_changed.emit(bool(enabled))
        return bool(enabled)

    def get_debug_state(self) -> dict:
        """Lấy đầy đủ trạng thái công cụ giả lập cho tab Debug."""
        curr_dt = self.get_current_datetime()
        sessions = self.db.get_all_sessions(only_active=True)
        mock_students = self.db.get_mock_students()
        mock_classes = self.db.get_all_classes(is_mock=1)
        is_frozen = bool(self.external_debug_mgr.is_frozen) if self.external_debug_mgr is not None else bool(self._debug_frozen)
        return {
            "debug_active": bool(self.db.is_debug),
            "frozen": is_frozen,
            "allow_multiple_scans": self.db.get_setting("debug_allow_multiple_scans", "1") == "1",
            "virtual_date": curr_dt.strftime("%Y-%m-%d"),
            "virtual_time": curr_dt.strftime("%H:%M:%S"),
            "virtual_display": curr_dt.strftime("%H:%M:%S - %d/%m/%Y"),
            "mock_students": mock_students,
            "mock_classes": mock_classes,
            "sessions": sessions,
            "debug_reg_schedules": parse_registration_schedules(self.db.get_setting("reg_schedules_debug_json", "[]")),
            "debug_reg_manual": self.get_registration_mode_state(scope="debug"),
            "registration_mode": self.get_registration_mode_state(),
            "esp32": self.esp32.get_state(),
        }

    def create_mock_data(self, class_names: list[str] | None = None, num_per_class: int = 3) -> tuple[int, int]:
        """Tạo lớp học và sinh viên ảo (is_mock = 1)."""
        clean_classes = [c.strip() for c in (class_names or []) if c and c.strip()]
        if not clean_classes:
            clean_classes = ["LỚP_TEST_A", "LỚP_TEST_B"]
        count_per = max(1, min(20, int(num_per_class)))
        created_stus, created_cls = self.db.create_mock_students_and_classes(
            class_names=clean_classes,
            num_students_per_class=count_per,
        )
        self.reload_student_cache()
        self.sig_mock_data_changed.emit()
        return created_stus, created_cls

    def clear_mock_data(self) -> int:
        """Xóa sạch sinh viên ảo, lớp ảo và điểm danh thử nghiệm liên quan."""
        deleted = self.db.clear_mock_students_and_classes()
        with self._lock:
            if self._last_card.get("source") == "debug":
                self._last_card = {
                    "name": "Chưa có lượt quét",
                    "student_code": "--",
                    "status": "--",
                    "status_label": "--",
                    "status_color": "#6b7280",
                    "time_str": "--",
                    "source": "none",
                }
        self.reload_student_cache()
        self.sig_mock_data_changed.emit()
        return int(deleted)

    def simulate_scan(self, student_id: int, gate: str) -> dict:
        """Giả lập quét Check-in (IN) hoặc Check-out (OUT) trong Chế độ Debug."""
        if not self.db.is_debug:
            raise ValueError("Vui lòng bật Chế độ Debug trước.")
        mock_students = self.db.get_mock_students()
        student = next((s for s in mock_students if int(s["id"]) == int(student_id)), None)
        if not student:
            raise ValueError("Không tìm thấy sinh viên ảo đã chọn.")

        gate_norm = "OUT" if str(gate).upper() == "OUT" else "IN"
        now = self.get_current_datetime()
        if gate_norm == "IN":
            ok, st_code, msg = self.attendance_logic.process_check_in(student, now)
        else:
            ok, st_code, msg = self.attendance_logic.process_check_out(student, now)

        if ok:
            self.esp32.trigger_attendance_beep()
        st_label, st_color = get_status_display(st_code)
        time_str = now.strftime("%H:%M:%S")
        gate_label = "Cổng Vào" if gate_norm == "IN" else "Cổng Ra"
        with self._lock:
            self._last_card = {
                "name": student["full_name"],
                "student_code": student["student_code"],
                "status": st_code,
                "status_label": st_label,
                "status_color": st_color,
                "time_str": f"{time_str} ({gate_label} [Debug])",
                "source": "debug",
            }
        self.sig_scan_simulated.emit(student, gate_norm, bool(ok), st_code, msg, now)
        return {
            "ok": bool(ok),
            "status": st_code,
            "status_label": st_label,
            "status_color": st_color,
            "message": msg,
            "student_code": student["student_code"],
            "full_name": student["full_name"],
            "time_str": time_str,
        }

    def simulate_stranger(self) -> dict:
        """Giả lập cảnh báo người lạ trong Chế độ Debug."""
        if not self.db.is_debug:
            raise ValueError("Vui lòng bật Chế độ Debug trước.")
        now = self.get_current_datetime()
        time_str = now.strftime("%H:%M:%S")
        lbl, color = get_status_display("CANH_BAO")
        self.db.log_alert("IN (Debug)", "Giả lập cảnh báo người lạ từ Webapp Debug")
        with self._lock:
            self._last_card = {
                "name": "NGƯỜI LẠ",
                "student_code": "Chưa đăng ký",
                "status": "CANH_BAO",
                "status_label": lbl,
                "status_color": color,
                "time_str": f"{time_str} (Debug)",
                "source": "debug",
            }
            self._live_alerts.appendleft({
                "time": time_str,
                "camera": "Cửa Điểm Danh (Debug)",
                "status_label": lbl,
                "description": "Giả lập cảnh báo người lạ",
            })
        self.esp32.trigger_stranger_beep()
        self.sig_stranger_simulated.emit(time_str)
        return {"time_str": time_str, "status_label": lbl}

    def get_registration_mode_state(self, scope: str | None = None) -> dict:
        """Đánh giá trạng thái Chế độ Đăng ký Sinh viên (Hẹn giờ & Thủ công)."""
        now_dt = datetime.now() if scope == "main" else self.get_current_datetime()
        return self.attendance_logic.evaluate_registration_mode(now_dt, scope=scope)

    def set_manual_registration_mode(self, enabled: bool, actor_id: int | None = None, actor_username: str = "admin") -> dict:
        """Bật/tắt Chế độ Đăng ký Thủ công (bản Chính) và đồng bộ với App gốc."""
        state = self.attendance_logic.set_manual_registration_mode(
            bool(enabled),
            now_dt=datetime.now(),
            actor_id=actor_id,
            actor_username=actor_username,
            scope="main",
        )
        self.sig_registration_mode_changed.emit()
        return state

    def set_debug_manual_registration_mode(
        self,
        enabled: bool | None = None,
        max_minutes: int | None = None,
        idle_minutes: int | None = None,
        actor_id: int | None = None,
        actor_username: str = "admin",
    ) -> tuple[bool, str, dict | None]:
        """Cập nhật/bật/tắt Chế độ Đăng ký Thủ công giả lập trong Chế độ Debug."""
        if not self.db.is_debug:
            return False, "Vui lòng bật Chế độ Debug trước.", None
        if max_minutes is not None:
            self.db.set_setting("reg_manual_debug_max_minutes", str(max(0, min(1440, int(max_minutes)))))
        if idle_minutes is not None:
            self.db.set_setting("reg_manual_debug_idle_minutes", str(max(0, min(1440, int(idle_minutes)))))
        if enabled is not None:
            state = self.attendance_logic.set_manual_registration_mode(
                bool(enabled),
                now_dt=self.get_current_datetime(),
                actor_id=actor_id,
                actor_username=actor_username,
                scope="debug",
            )
            msg = "Đã bật Chế độ Đăng ký Thủ công giả lập." if enabled else "Đã tắt Chế độ Đăng ký Thủ công giả lập."
        else:
            state = self.attendance_logic.evaluate_registration_mode(self.get_current_datetime(), scope="debug")
            msg = "Đã cập nhật thời gian Chế độ Đăng ký Thủ công giả lập."
        self.sig_registration_mode_changed.emit()
        return True, msg, state

    def save_registration_schedules(
        self,
        schedules: list[dict],
        actor_id: int | None = None,
        actor_username: str = "admin",
    ) -> tuple[bool, str, dict | None]:
        """Kiểm tra, lưu ngay lịch hẹn Chế độ Đăng ký CHÍNH THỨC và đồng bộ giữa Webapp với App gốc."""
        use_ampm = self.db.get_setting("use_ampm", "0") == "1"
        existing_keys = {
            (x["date"], x["start_time"], x["end_time"])
            for x in parse_registration_schedules(self.db.get_setting("reg_schedules_json", "[]"))
        }
        ok_rs, cleaned, err_rs = validate_registration_schedules(
            schedules,
            use_ampm=use_ampm,
            disallow_past=True,
            reference_dt=datetime.now(),
            existing_keys=existing_keys,
        )
        if not ok_rs:
            return False, err_rs or "Lịch hẹn không hợp lệ.", None
        self.db.set_setting("reg_schedules_json", json.dumps(cleaned or [], ensure_ascii=False))
        try:
            self.db.log_admin_audit(
                actor_id,
                actor_username,
                "WEB_REG_SCHEDULES_SAVE",
                f"Cập nhật {len(cleaned or [])} lịch hẹn Chế độ Đăng ký từ Webapp",
            )
        except Exception:
            pass
        self.sig_registration_mode_changed.emit()
        return True, "Đã lưu lịch hẹn Chế độ Đăng ký.", self.get_registration_mode_state()

    def save_debug_registration_schedules(
        self,
        schedules: list[dict],
        actor_id: int | None = None,
        actor_username: str = "admin",
    ) -> tuple[bool, str, dict | None]:
        """Lưu danh sách lịch hẹn giả lập dành riêng cho Chế độ Debug."""
        if not self.db.is_debug:
            return False, "Vui lòng bật Chế độ Debug trước.", None
        use_ampm = self.db.get_setting("use_ampm", "0") == "1"
        ok_rs, cleaned, err_rs = validate_registration_schedules(
            schedules,
            use_ampm=use_ampm,
            disallow_past=False,
        )
        if not ok_rs:
            return False, err_rs or "Lịch hẹn giả lập không hợp lệ.", None
        self.db.set_setting("reg_schedules_debug_json", json.dumps(cleaned or [], ensure_ascii=False))
        self.sig_registration_mode_changed.emit()
        return True, "Đã cập nhật lịch hẹn giả lập Chế độ Debug.", self.get_registration_mode_state()

    def get_settings_payload(self) -> dict:
        """Đọc toàn bộ cấu hình hệ thống và danh sách ca học từ SQLite."""
        sessions = self.db.get_all_sessions(only_active=False)
        reg_schedules = parse_registration_schedules(self.db.get_setting("reg_schedules_json", "[]"))
        return {
            "sessions": sessions,
            "reg_mode": self.get_registration_mode_state(scope="main"),
            "settings": {
                "camera_in": self.db.get_setting("camera_in", "0"),
                "camera_out": self.db.get_setting("camera_out", "1"),
                "use_ampm": self.db.get_setting("use_ampm", "0") == "1",
                "face_threshold": float(self.db.get_setting("face_threshold", "0.55") or "0.55"),
                "verification_duration": float(self.db.get_setting("verification_duration", "3.0") or "3.0"),
                "verification_ratio": int(float(self.db.get_setting("verification_ratio", "70") or "70")),
                "anti_spoofing_enabled": self.db.get_setting("anti_spoofing_enabled", "0") == "1",
                "spoof_threshold": float(self.db.get_setting("spoof_threshold", "0.85") or "0.85"),
                "headcount_conf": float(self.db.get_setting("headcount_conf", "0.25") or "0.25"),
                "min_face_size_pct": int(float(self.db.get_setting("min_face_size_pct", "18") or "18")),
                "strictness_preset": self.db.get_setting("strictness_preset", "standard") or "standard",
                "max_roll_deg": int(float(self.db.get_setting("max_roll_deg", "15") or "15")),
                "max_yaw_pct": int(float(self.db.get_setting("max_yaw_pct", "30") or "30")),
                "esp32_enabled": self.db.get_setting("esp32_enabled", "1") == "1",
                "esp32_host": self.db.get_setting("esp32_host", "smartclassroom.local"),
                "esp32_user": self.db.get_setting("esp32_user", "admin"),
                "esp32_pass": self.db.get_setting("esp32_pass", "admin123"),
                "esp32_beep_attendance": self.db.get_setting("esp32_beep_attendance", "1") == "1",
                "esp32_beep_stranger": self.db.get_setting("esp32_beep_stranger", "1") == "1",
                "web_enabled": self.db.get_setting("web_enabled", "1") == "1",
                "web_host": self.db.get_setting("web_host", "webapp-smartclassroom.local") or "webapp-smartclassroom.local",
                "web_port": int(float(self.db.get_setting("web_port", "8000") or "8000")),
                "reg_manual_max_minutes": int(float(self.db.get_setting("reg_manual_max_minutes", "30") or "30")),
                "reg_manual_idle_minutes": int(float(self.db.get_setting("reg_manual_idle_minutes", "5") or "5")),
                "reg_schedules": reg_schedules,
            },
        }

    def save_settings_payload(self, sessions: list[dict], cfg: dict, actor_id: int | None = None, actor_username: str = "admin") -> tuple[bool, str]:
        """Kiểm tra và lưu cấu hình ca học + thông số hệ thống vào SQLite dùng chung với app gốc."""
        use_ampm = bool(cfg.get("use_ampm", False))
        err_msg = validate_schedule_chronology(sessions, use_ampm=use_ampm)
        if err_msg:
            return False, err_msg

        # Kiểm tra giới hạn giá trị các trường số giống app.py
        face_threshold = float(cfg.get("face_threshold", 0.55))
        verification_duration = float(cfg.get("verification_duration", 3.0))
        verification_ratio = int(cfg.get("verification_ratio", 70))
        spoof_threshold = float(cfg.get("spoof_threshold", 0.85))
        headcount_conf = float(cfg.get("headcount_conf", 0.25))
        min_face_size_pct = int(cfg.get("min_face_size_pct", 18))
        max_roll_deg = int(cfg.get("max_roll_deg", 15))
        max_yaw_pct = int(cfg.get("max_yaw_pct", 30))

        if not (0.3 <= face_threshold <= 0.9):
            return False, "Ngưỡng nhận diện khuôn mặt phải trong khoảng 0.30 - 0.90."
        if not (1.0 <= verification_duration <= 10.0):
            return False, "Thời gian xác thực phải trong khoảng 1.0 - 10.0 giây."
        if not (10 <= verification_ratio <= 100):
            return False, "Tỷ lệ frame hợp lệ phải trong khoảng 10 - 100%."
        if not (0.5 <= spoof_threshold <= 0.99):
            return False, "Ngưỡng chống giả mạo phải trong khoảng 0.50 - 0.99."
        if not (0.10 <= headcount_conf <= 0.70):
            return False, "Ngưỡng tin cậy đếm người phải trong khoảng 0.10 - 0.70."
        if not (5 <= min_face_size_pct <= 50):
            return False, "Kích thước mặt tối thiểu phải trong khoảng 5 - 50%."
        if not (5 <= max_roll_deg <= 45):
            return False, "Góc nghiêng đầu tối đa phải trong khoảng 5 - 45 độ."
        if not (10 <= max_yaw_pct <= 60):
            return False, "Độ lệch xoay mặt tối đa phải trong khoảng 10 - 60%."
        web_port = int(cfg.get("web_port", int(float(self.db.get_setting("web_port", "8000") or "8000"))))
        if not (1024 <= web_port <= 65535):
            return False, "Cổng Web LAN phải trong khoảng 1024 - 65535."
        raw_web_host = cfg.get("web_host", self.db.get_setting("web_host", "webapp-smartclassroom.local"))
        ok_wh, clean_web_host, err_wh = normalize_web_host(str(raw_web_host or ""))
        if not ok_wh:
            return False, err_wh

        reg_max_mins = int(float(cfg.get("reg_manual_max_minutes", self.db.get_setting("reg_manual_max_minutes", "30") or "30")))
        if not (0 <= reg_max_mins <= 1440):
            return False, "Thời gian tắt Chế độ Đăng ký Thủ công sau khi bật phải từ 0 - 1440 phút."
        reg_idle_mins = int(float(cfg.get("reg_manual_idle_minutes", self.db.get_setting("reg_manual_idle_minutes", "5") or "5")))
        if not (0 <= reg_idle_mins <= 1440):
            return False, "Thời gian tắt sau lượt đăng ký cuối phải từ 0 - 1440 phút."

        reg_schedules_cleaned = None
        if "reg_schedules" in cfg:
            existing_keys = {
                (x["date"], x["start_time"], x["end_time"])
                for x in parse_registration_schedules(self.db.get_setting("reg_schedules_json", "[]"))
            }
            ok_rs, reg_schedules_cleaned, err_rs = validate_registration_schedules(
                cfg.get("reg_schedules"),
                use_ampm=use_ampm,
                disallow_past=True,
                reference_dt=datetime.now(),
                existing_keys=existing_keys,
            )
            if not ok_rs:
                return False, err_rs

        # Đồng bộ preset giống _on_detail_changed của app.py
        if max_roll_deg == 25 and max_yaw_pct == 40:
            preset = "lenient"
        elif max_roll_deg == 15 and max_yaw_pct == 30:
            preset = "standard"
        elif max_roll_deg == 10 and max_yaw_pct == 20:
            preset = "strict"
        else:
            preset = "custom"

        # 1. Lưu bảng sessions
        db_sessions = {s["id"]: s for s in self.db.get_all_sessions(only_active=False)}
        keep_ids = set()
        for i, s in enumerate(sessions):
            s_id = s.get("id")
            name = (s.get("name") or f"Ca {i + 1}").strip()
            trans = s.get("transition_cutoff") or s.get("class_end") or "12:00"
            is_act = int(s.get("is_active", 1))
            if s_id and int(s_id) in db_sessions:
                self.db.update_session(
                    int(s_id), name, s["checkin_open"], s["class_start"],
                    s["late_threshold"], s["checkin_cutoff"], s["early_threshold"],
                    s["class_end"], trans, is_act, i,
                )
                keep_ids.add(int(s_id))
            else:
                new_id = self.db.add_session(
                    name, s["checkin_open"], s["class_start"],
                    s["late_threshold"], s["checkin_cutoff"], s["early_threshold"],
                    s["class_end"], trans, is_act, i,
                )
                keep_ids.add(int(new_id))
        for old_id in db_sessions:
            if old_id not in keep_ids:
                try:
                    self.db.delete_session(old_id)
                except Exception:
                    pass

        first_s = sessions[0]
        for k in ["checkin_open", "class_start", "late_threshold", "checkin_cutoff", "early_threshold", "class_end", "transition_cutoff"]:
            if k in first_s and first_s[k]:
                self.db.set_setting(k, str(first_s[k]))

        # 2. Lưu bảng settings
        cam_in = str(cfg.get("camera_in", "0")).strip() or "0"
        cam_out = str(cfg.get("camera_out", "1")).strip() or "1"
        self.db.set_setting("camera_in", cam_in)
        self.db.set_setting("camera_out", cam_out)
        self.db.set_setting("use_ampm", "1" if use_ampm else "0")
        self.db.set_setting("face_threshold", str(round(face_threshold, 2)))
        self.db.set_setting("verification_duration", str(round(verification_duration, 1)))
        self.db.set_setting("verification_ratio", str(verification_ratio))
        self.db.set_setting("anti_spoofing_enabled", "1" if cfg.get("anti_spoofing_enabled", False) else "0")
        self.db.set_setting("spoof_threshold", str(round(spoof_threshold, 2)))
        self.db.set_setting("headcount_conf", str(round(headcount_conf, 2)))
        self.db.set_setting("min_face_size_pct", str(min_face_size_pct))
        self.db.set_setting("strictness_preset", preset)
        self.db.set_setting("max_roll_deg", str(max_roll_deg))
        self.db.set_setting("max_yaw_pct", str(max_yaw_pct))
        if "esp32_enabled" in cfg:
            self.db.set_setting("esp32_enabled", "1" if cfg.get("esp32_enabled") else "0")
        if "esp32_host" in cfg:
            host_val = str(cfg.get("esp32_host") or "").strip() or "smartclassroom.local"
            self.db.set_setting("esp32_host", host_val)
        if "esp32_user" in cfg:
            self.db.set_setting("esp32_user", str(cfg.get("esp32_user") or "").strip() or "admin")
        if "esp32_pass" in cfg:
            self.db.set_setting("esp32_pass", str(cfg.get("esp32_pass") or ""))
        if "esp32_beep_attendance" in cfg:
            self.db.set_setting("esp32_beep_attendance", "1" if cfg.get("esp32_beep_attendance") else "0")
        if "esp32_beep_stranger" in cfg:
            self.db.set_setting("esp32_beep_stranger", "1" if cfg.get("esp32_beep_stranger") else "0")
        if "web_enabled" in cfg:
            self.db.set_setting("web_enabled", "1" if cfg.get("web_enabled") else "0")
        if "web_host" in cfg:
            self.db.set_setting("web_host", clean_web_host)
        if "web_port" in cfg:
            self.db.set_setting("web_port", str(web_port))
        if "reg_manual_max_minutes" in cfg:
            self.db.set_setting("reg_manual_max_minutes", str(reg_max_mins))
        if "reg_manual_idle_minutes" in cfg:
            self.db.set_setting("reg_manual_idle_minutes", str(reg_idle_mins))
        if reg_schedules_cleaned is not None:
            self.db.set_setting("reg_schedules_json", json.dumps(reg_schedules_cleaned, ensure_ascii=False))
        self.esp32.reload_config()

        # 3. Áp dụng nóng cho runtime Webapp
        if self.face_engine is not None:
            self.face_engine.threshold = face_threshold
            if hasattr(self.face_engine, "anti_spoofing_enabled"):
                self.face_engine.anti_spoofing_enabled = bool(cfg.get("anti_spoofing_enabled", False))
            if hasattr(self.face_engine, "spoof_threshold"):
                self.face_engine.spoof_threshold = spoof_threshold

        if self.start_cameras_enabled:
            self.start_workers()

        self.db.log_admin_audit(
            actor_id,
            actor_username,
            "WEB_SETTINGS_SAVE",
            "Lưu cấu hình hệ thống và ca học từ Webapp",
        )
        self.sig_settings_saved.emit()
        return True, "Đã lưu cấu hình hệ thống vào CSDL dùng chung."

    def get_telemetry(self) -> dict:
        """Lấy thông số kỹ thuật camera & sĩ số hiện tại."""
        with self._lock:
            fps_in = float(getattr(self.worker_in, "current_fps", 0.0) or 0.0) if self.worker_in else 0.0
            ms_in = float(getattr(self.worker_in, "current_infer_ms", 0.0) or 0.0) if self.worker_in else 0.0
            fps_out = float(getattr(self.worker_out, "current_fps", 0.0) or 0.0) if self.worker_out else 0.0
            ms_out = float(getattr(self.worker_out, "current_infer_ms", 0.0) or 0.0) if self.worker_out else 0.0
            in_active = bool(self.worker_in and getattr(self.worker_in, "running", False) and (time.time() - self._frame_ts["IN"] < 5.0))
            out_active = bool(self.worker_out and getattr(self.worker_out, "running", False) and (time.time() - self._frame_ts["COUNT"] < 5.0))
            is_frozen = bool(self.external_debug_mgr.is_frozen) if self.external_debug_mgr is not None else bool(self._debug_frozen)
            return {
                "headcount": self._headcount,
                "headcount_delta": self._headcount_delta,
                "headcount_stats": dict(self._headcount_stats),
                "last_card": dict(self._last_card),
                "alerts": list(self._live_alerts),
                "debug_active": bool(self.db.is_debug),
                "debug_frozen": is_frozen,
                "registration_mode": self.get_registration_mode_state(),
                "esp32": self.esp32.get_state(),
                "cameras": {
                    "in": {
                        "source": self.db.get_setting("camera_in", "0"),
                        "online": in_active,
                        "fps": round(fps_in, 1),
                        "infer_ms": round(ms_in, 1),
                    },
                    "count": {
                        "source": self.db.get_setting("camera_out", "1"),
                        "online": out_active,
                        "fps": round(fps_out, 1),
                        "infer_ms": round(ms_out, 1),
                    },
                },
            }
