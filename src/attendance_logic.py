"""
Module xử lý logic nghiệp vụ điểm danh thời gian thực và quản lý trạng thái.
"""
import json
import time
from datetime import datetime, date, time as dt_time, timedelta

ADMIN_AUDIT_ACTION_MAP = {
    "LOGIN_SUCCESS": "Đăng nhập thành công",
    "LOGIN_FAILED": "Đăng nhập thất bại",
    "LOGOUT": "Đăng xuất",
    "ACCOUNT_LOCKED": "Tài khoản bị khóa",
    "PROFILE_UPDATE": "Cập nhật hồ sơ",
    "PASSWORD_CHANGE": "Đổi mật khẩu",
    "USER_CREATE": "Tạo tài khoản",
    "USER_CREATED": "Tạo tài khoản",
    "USER_LOCK": "Khóa / Mở khóa",
    "USER_TOGGLE_ACTIVE": "Khóa / Mở khóa",
    "USER_DELETE": "Xóa tài khoản",
    "USER_DELETED": "Xóa tài khoản",
    "USERNAME_CHANGE": "Đổi tên đăng nhập",
    "RESET_PASSWORD": "Cứu hộ mật khẩu",
    "CREATE_ADMIN": "Khởi tạo quản trị",
    "EMERGENCY_RESET": "Cứu hộ khẩn cấp",
    "MIGRATION": "Chuyển đổi dữ liệu",
    "USER_ASSIGN_CLASSES": "Phân công lớp giảng dạy",
    "WEB_SETTINGS_SAVE": "Lưu cấu hình trên Webapp",
    "WEB_DEBUG_TOGGLE": "Bật / tắt Chế độ Debug trên Webapp",
    "WEB_DEBUG_CLEAR": "Xóa dữ liệu thử nghiệm trên Webapp",
    "WEB_STUDENT_UPDATE": "Sửa sinh viên trên Webapp",
    "WEB_STUDENT_BATCH_UPDATE": "Sửa nhiều sinh viên trên Webapp",
    "WEB_STUDENT_DELETE": "Xóa sinh viên trên Webapp",
    "WEB_STUDENT_BATCH_DELETE": "Xóa nhiều sinh viên trên Webapp",
    "WEB_ATTENDANCE_BATCH_DELETE": "Xóa nhật ký điểm danh trên Webapp",
    "WEB_ATTENDANCE_MARK_ABSENT": "Chốt danh sách vắng trên Webapp",
    "WEB_ATTENDANCE_DATE_DELETE": "Xóa điểm danh theo ngày trên Webapp",
    "WEB_CLASS_CREATE": "Thêm lớp học trên Webapp",
    "WEB_CLASS_DELETE": "Xóa lớp học trên Webapp",
    "WEB_ESP32_MODE": "Đổi chế độ ESP32 trên Webapp",
    "WEB_ESP32_RELAY": "Điều khiển thiết bị trên Webapp",
    "WEB_ESP32_THRESHOLDS": "Lưu ngưỡng thiết bị trên Webapp",
    "WEB_ESP32_BUZZER": "Lưu cấu hình Buzzer trên Webapp",
    "WEB_ESP32_WIFI": "Lưu Wi-Fi ESP32 trên Webapp",
    "WEB_REG_SCHEDULES_SAVE": "Lưu lịch đăng ký trên Webapp",
    "REG_MODE_MANUAL_ON": "Mở đăng ký thủ công",
    "REG_MODE_MANUAL_OFF": "Tắt đăng ký thủ công",
    "REG_MODE_DEBUG_MANUAL_ON": "Mở đăng ký thủ công giả lập",
    "REG_MODE_DEBUG_MANUAL_OFF": "Tắt đăng ký thủ công giả lập",
    "REG_MODE_AUTO_OFF": "Tự tắt đăng ký thủ công",
}


def format_datetime_str(dt_str: str) -> str:
    """Chuyển đổi chuỗi ngày giờ YYYY-MM-DD HH:MM:SS sang định dạng dd/MM/yyyy HH:mm:ss."""
    if not dt_str or dt_str in ("-", "--", ""):
        return "-"
    s = str(dt_str).strip()
    try:
        sep = " " if " " in s else ("T" if "T" in s else None)
        if sep:
            d_part, t_part = s.split(sep, 1)
            parts = d_part.split("-")
            if len(parts) == 3 and len(parts[0]) == 4:
                if "." in t_part:
                    t_part = t_part.split(".")[0]
                return f"{parts[2]}/{parts[1]}/{parts[0]} {t_part}"
        elif "-" in s:
            parts = s.split("-")
            if len(parts) == 3 and len(parts[0]) == 4:
                return f"{parts[2]}/{parts[1]}/{parts[0]}"
    except Exception:
        pass
    return s

class AttendanceLogic:
    def __init__(self, db_manager, cooldown_seconds: int = 60):
        self.db = db_manager
        self.cooldown_seconds = cooldown_seconds
        # Quản lý thời gian quét gần nhất: { (student_id, camera_type): timestamp }
        self.last_scan_times = {}
        # Quản lý số frame liên tiếp thấy người lạ: { camera_type: count }
        self.stranger_frame_counts = {"IN": 0, "OUT": 0}
        self.is_debug = False
        self.allow_multiple_debug_scans = False
        try:
            self.allow_multiple_debug_scans = self.db.get_setting("debug_allow_multiple_scans", "1") == "1"
        except Exception:
            pass

    def set_debug_mode(self, enabled: bool):
        """Kích hoạt hoặc hủy kích hoạt chế độ Debug và làm sạch bộ đếm cooldown."""
        self.is_debug = enabled
        try:
            self.allow_multiple_debug_scans = self.db.get_setting("debug_allow_multiple_scans", "1") == "1"
        except Exception:
            pass
        self.reset_cooldowns()

    def reset_cooldowns(self):
        """Làm sạch bộ đệm cooldown để kiểm thử tức thì."""
        self.last_scan_times.clear()
        self.stranger_frame_counts = {"IN": 0, "OUT": 0}

    def _parse_time(self, time_str: str):
        """Chuyển chuỗi 'HH:MM' hoặc 'HH:MM:SS' thành datetime.time."""
        parts = [int(p) for p in time_str.split(":")[:2]]
        return datetime.strptime(f"{parts[0]:02d}:{parts[1]:02d}", "%H:%M").time()

    def _check_cooldown(self, key, now_ts: float) -> bool:
        """Kiểm tra và cập nhật cooldown. Trả về True nếu còn trong cooldown, False nếu hợp lệ."""
        if len(self.last_scan_times) > 100:
            self.last_scan_times = {k: v for k, v in self.last_scan_times.items() if now_ts - v < self.cooldown_seconds * 2}
        last_time = self.last_scan_times.get(key, 0)
        if now_ts - last_time < self.cooldown_seconds:
            return True
        self.last_scan_times[key] = now_ts
        return False

    def get_active_session(self, now_time=None) -> dict | None:
        """
        Tìm ca học phù hợp nhất với mốc thời gian hiện tại:
        1. Nếu trước giờ mở ca đầu tiên: lấy ca đầu tiên (để báo Chưa tới giờ mở cổng)
        2. Trong khoảng từ checkin_open của ca i đến checkin_open của ca i+1: thuộc về ca i
        3. Sau giờ mở của ca cuối cùng: thuộc về ca cuối cùng
        """
        if now_time is None:
            now_time = datetime.now().time()
        sessions = self.db.get_all_sessions(only_active=True)
        if not sessions:
            return {
                "id": 1,
                "name": "Ca mặc định",
                "checkin_open": self.db.get_setting("checkin_open", "06:30"),
                "class_start": self.db.get_setting("class_start", "07:30"),
                "late_threshold": self.db.get_setting("late_threshold", "07:45"),
                "checkin_cutoff": self.db.get_setting("checkin_cutoff", "08:15"),
                "early_threshold": self.db.get_setting("early_threshold", "11:15"),
                "class_end": self.db.get_setting("class_end", "11:30")
            }

        sorted_sessions = sorted(sessions, key=lambda s: self._parse_time(s["checkin_open"]))

        # Nếu trước giờ mở ca đầu tiên
        first_open = self._parse_time(sorted_sessions[0]["checkin_open"])
        if now_time < first_open:
            return sorted_sessions[0]

        # Phân định giữa các ca liên tiếp
        for i in range(len(sorted_sessions) - 1):
            curr_open = self._parse_time(sorted_sessions[i]["checkin_open"])
            curr_end = self._parse_time(sorted_sessions[i]["class_end"])
            next_open = self._parse_time(sorted_sessions[i + 1]["checkin_open"])

            # Điểm chuyển giao giữa ca i và ca i+1 (ưu tiên mốc transition_cutoff cấu hình)
            if sorted_sessions[i].get("transition_cutoff"):
                split_time = self._parse_time(sorted_sessions[i]["transition_cutoff"])
            elif curr_end < next_open:
                m_end = curr_end.hour * 60 + curr_end.minute
                m_next = next_open.hour * 60 + next_open.minute
                mid_min = (m_end + m_next) // 2
                split_time = dt_time(mid_min // 60, mid_min % 60)
            else:
                split_time = next_open

            if curr_open <= now_time < split_time:
                return sorted_sessions[i]
            elif split_time <= now_time < next_open:
                return sorted_sessions[i + 1]

        return sorted_sessions[-1]

    def get_current_display_session(self, now_time=None) -> dict | None:
        """
        Trả về ca học đang diễn ra tại thời điểm now_time (trong khoảng checkin_open <= now_time <= class_end),
        hoặc None nếu thời gian hiện tại không thuộc ca nào (Ngoài giờ).
        """
        if now_time is None:
            now_time = datetime.now().time()
        sessions = self.db.get_all_sessions(only_active=True)
        if not sessions:
            s_open = self._parse_time(self.db.get_setting("checkin_open", "06:30"))
            s_end = self._parse_time(self.db.get_setting("class_end", "11:30"))
            if s_open <= now_time <= s_end:
                return {
                    "id": 1,
                    "name": "Ca mặc định",
                    "checkin_open": self.db.get_setting("checkin_open", "06:30"),
                    "class_end": self.db.get_setting("class_end", "11:30"),
                }
            return None

        for s in sorted(sessions, key=lambda x: self._parse_time(x["checkin_open"])):
            try:
                s_open = self._parse_time(s["checkin_open"])
                s_end = self._parse_time(s["class_end"])
                if s_open <= now_time <= s_end:
                    return s
            except Exception:
                continue
        return None

    def _get_next_session(self, current_session: dict) -> dict | None:
        """Tìm ca học kế tiếp trong ngày theo giờ mở cổng."""
        sessions = self.db.get_all_sessions(only_active=True)
        if not sessions or not current_session:
            return None
        sorted_sessions = sorted(sessions, key=lambda s: self._parse_time(s["checkin_open"]))
        curr_open = self._parse_time(current_session["checkin_open"])
        for s in sorted_sessions:
            if self._parse_time(s["checkin_open"]) > curr_open:
                return s
        return None

    def process_check_in(self, student: dict, current_dt: datetime = None, session_id: int = None) -> tuple[bool, str, str]:
        """
        Xử lý sự kiện nhận diện tại Cổng Vào (Camera 1).
        Trả về: (is_success, status_code, message)
        """
        if current_dt is None:
            current_dt = datetime.now()

        student_id = student["id"]
        today_str = current_dt.date().isoformat()
        current_time_str = current_dt.strftime("%H:%M:%S")
        now_time = current_dt.time()

        # Xác định ca học
        session = None
        if session_id is not None:
            session = self.db.get_session(session_id)
        if session is None:
            session = self.get_active_session(now_time)

        sess_id = session["id"] if session else 1
        sess_name = session["name"] if session else "Ca học"

        # 1. Kiểm tra Cooldown (bỏ qua khi đang ở chế độ Debug)
        if not self.is_debug:
            now_ts = time.time()
            if self._check_cooldown((student_id, "IN"), now_ts):
                return False, "COOLDOWN", "Đã điểm danh, vui lòng không đứng trước camera"

        # 2. Đọc cấu hình giờ ca học
        open_thresh = self._parse_time(session["checkin_open"])
        late_thresh = self._parse_time(session["late_threshold"])
        cutoff_thresh = self._parse_time(session["checkin_cutoff"])
        end_thresh = self._parse_time(session["class_end"])

        # 3. Phân loại theo mốc giờ
        # Khung giờ trước khi mở cổng Check-in
        if now_time < open_thresh:
            self.last_scan_times.pop((student_id, "IN"), None)
            return False, "TOO_EARLY", f"Chưa đến giờ mở cổng điểm danh (mở lúc {open_thresh.strftime('%H:%M')})"

        # Khung giờ sau khi ca học đã kết thúc buổi học (quá class_end)
        if now_time > end_thresh:
            self.last_scan_times.pop((student_id, "IN"), None)
            next_sess = self._get_next_session(session)
            if next_sess:
                next_open = self._parse_time(next_sess["checkin_open"])
                return False, "TOO_EARLY", f"Chưa đến giờ mở cổng điểm danh {next_sess['name']} (mở lúc {next_open.strftime('%H:%M')})"
            return False, "CLASS_ENDED", f"Ca học {sess_name} đã kết thúc"

        # 4. Kiểm tra bản ghi trong ngày cho ca học này (khi ca đang mở)
        rec = self.db.get_today_attendance(student_id, today_str, session_id=sess_id)
        if rec and rec.get("check_in_time"):
            if not (self.is_debug and self.allow_multiple_debug_scans):
                return False, "ALREADY_CHECKED_IN", f"Đã điểm danh {sess_name} vào lúc {rec['check_in_time']}"

        if now_time > cutoff_thresh:
            # Quá giờ đóng cổng trong buổi học -> Ghi nhận vắng
            self.db.record_check_in(student_id, current_time_str, "VANG", today_str, session_id=sess_id)
            return False, "VANG", f"Quá giờ đóng cổng {sess_name}. Hệ thống ghi nhận Vắng"

        if now_time <= late_thresh:
            status = "DUNG_GIO"
            msg = "Điểm danh thành công: Đúng giờ"
        else:
            status = "DI_TRE"
            msg = "Điểm danh thành công: Đi trễ"

        self.db.record_check_in(student_id, current_time_str, status, today_str, session_id=sess_id)
        return True, status, msg

    def process_check_out(self, student: dict, current_dt: datetime = None, session_id: int = None) -> tuple[bool, str, str]:
        """
        Xử lý sự kiện nhận diện tại Cổng Ra (Camera 2).
        Trả về: (is_success, status_code, message)
        """
        if current_dt is None:
            current_dt = datetime.now()

        student_id = student["id"]
        today_str = current_dt.date().isoformat()
        current_time_str = current_dt.strftime("%H:%M:%S")
        now_time = current_dt.time()

        # Xác định ca học
        session = None
        if session_id is not None:
            session = self.db.get_session(session_id)
        if session is None:
            # Ưu tiên tìm ca mà sinh viên này đã check-in nhưng chưa check-out trong ngày
            tbl = self.db._get_attendance_table()
            try:
                with self.db._get_connection() as conn:
                    cur = conn.cursor()
                    cur.execute(f"""
                    SELECT session_id FROM {tbl}
                    WHERE student_id = ? AND date = ? AND check_in_time IS NOT NULL AND check_out_time IS NULL
                    ORDER BY id DESC LIMIT 1
                    """, (student_id, today_str))
                    row = cur.fetchone()
                    if row and row["session_id"]:
                        session = self.db.get_session(row["session_id"])
            except Exception:
                pass

        if session is None:
            session = self.get_active_session(now_time)

        sess_id = session["id"] if session else 1
        sess_name = session["name"] if session else "Ca học"

        # 1. Kiểm tra Cooldown (bỏ qua khi đang ở chế độ Debug)
        if not self.is_debug:
            now_ts = time.time()
            if self._check_cooldown((student_id, "OUT"), now_ts):
                return False, "COOLDOWN", "Vừa check-out, vui lòng di chuyển"

        # 2. Kiểm tra bản ghi trong ngày cho ca học này
        rec = self.db.get_today_attendance(student_id, today_str, session_id=sess_id)
        if not rec or not rec.get("check_in_time"):
            self.last_scan_times.pop((student_id, "OUT"), None)
            return False, "NO_CHECK_IN", "Chưa có bản ghi điểm danh Cổng Vào hôm nay"

        # Nếu sinh viên đã bị ghi nhận VẮNG, không cho phép check-out xóa điểm vắng
        if rec.get("status") == "VANG" and not (self.is_debug and self.allow_multiple_debug_scans):
            self.last_scan_times.pop((student_id, "OUT"), None)
            return False, "ABSENT", "Sinh viên đã bị ghi nhận Vắng trong ca học này, không thể check-out"

        if rec.get("check_out_time"):
            if not (self.is_debug and self.allow_multiple_debug_scans):
                return False, "ALREADY_CHECKED_OUT", f"Đã check-out lúc {rec['check_out_time']}"

        # 3. Đọc cấu hình giờ ca học
        early_thresh = self._parse_time(session["early_threshold"])

        # Kiểm tra nếu ca học đã quá thời gian kết thúc (vượt quá transition_cutoff)
        trans_cutoff = None
        if session.get("transition_cutoff"):
            trans_cutoff = self._parse_time(session["transition_cutoff"])
        elif session.get("class_end"):
            end_t = self._parse_time(session["class_end"])
            m = min(23 * 60 + 59, end_t.hour * 60 + end_t.minute + 60)
            trans_cutoff = dt_time(m // 60, m % 60)

        if trans_cutoff and now_time > trans_cutoff and not (self.is_debug and self.allow_multiple_debug_scans):
            self.last_scan_times.pop((student_id, "OUT"), None)
            return False, "CLASS_ENDED", f"Đã quá thời gian kết thúc ca học {sess_name}"

        # 4. Phân loại trạng thái (Bảo lưu trạng thái Đi trễ / Vắng mặt, không tính thành Đúng giờ)
        prev_status = rec.get("status")
        if prev_status == "VANG":
            status = "VANG"
            msg = "Check-out ghi nhận: Sinh viên vắng mặt"
        elif prev_status == "DI_TRE":
            if now_time < early_thresh:
                status = "VE_SOM"
                msg = "Check-out ghi nhận: Đi trễ & Về sớm"
            else:
                status = "DI_TRE"
                msg = "Check-out thành công: Đi trễ (Đã hoàn thành buổi học)"
        else:
            if now_time < early_thresh:
                status = "VE_SOM"
                msg = "Check-out ghi nhận: Về sớm"
            else:
                status = "HOAN_THANH"
                msg = "Check-out thành công: Hoàn thành buổi học"

        self.db.record_check_out(student_id, current_time_str, status, today_str, session_id=sess_id)
        return True, status, msg

    def handle_stranger(self, camera_type: str) -> bool:
        """
        Đếm frame liên tiếp xuất hiện người lạ. Nếu liên tục > 10 frame -> kích hoạt cảnh báo.
        """
        self.stranger_frame_counts[camera_type] += 1
        if self.stranger_frame_counts[camera_type] == 10:
            self.db.log_alert(camera_type, f"Phát hiện người chưa đăng ký tại Cổng {camera_type}")
            return True
        return False

    def reset_stranger(self, camera_type: str):
        self.stranger_frame_counts[camera_type] = 0

    def _read_settings_dict(self) -> dict[str, str]:
        if hasattr(self.db, "get_all_settings"):
            return self.db.get_all_settings()
        keys = [
            "use_ampm",
            "reg_schedules_json",
            "reg_schedules_debug_json",
            "reg_manual_max_minutes",
            "reg_manual_idle_minutes",
            "reg_manual_active",
            "reg_manual_started_at",
            "reg_manual_last_reg_at",
            "reg_manual_debug_max_minutes",
            "reg_manual_debug_idle_minutes",
            "reg_manual_debug_active",
            "reg_manual_debug_started_at",
            "reg_manual_debug_last_reg_at",
        ]
        return {k: self.db.get_setting(k, "") for k in keys}

    def _reg_scope_keys(self, scope: str | None = None) -> tuple[bool, dict[str, str]]:
        """Trả về (use_dbg, bảng ánh xạ tên key settings) cho luồng Chính hoặc Debug."""
        if scope == "debug":
            use_dbg = True
        elif scope == "main":
            use_dbg = False
        else:
            use_dbg = bool(getattr(self.db, "is_debug", False) or getattr(self, "is_debug", False))
        if use_dbg:
            return True, {
                "sched": "reg_schedules_debug_json",
                "max": "reg_manual_debug_max_minutes",
                "idle": "reg_manual_debug_idle_minutes",
                "active": "reg_manual_debug_active",
                "started": "reg_manual_debug_started_at",
                "last": "reg_manual_debug_last_reg_at",
            }
        return False, {
            "sched": "reg_schedules_json",
            "max": "reg_manual_max_minutes",
            "idle": "reg_manual_idle_minutes",
            "active": "reg_manual_active",
            "started": "reg_manual_started_at",
            "last": "reg_manual_last_reg_at",
        }

    def evaluate_registration_mode(
        self,
        now_dt: datetime | None = None,
        auto_expire_manual: bool = True,
        scope: str | None = None,
    ) -> dict:
        """
        Đánh giá trạng thái Chế độ Đăng ký Sinh viên tại thời điểm now_dt:
        - Toàn bộ lịch hẹn và trạng thái Thủ công giữa Chính và Debug tách rời hoàn toàn.
        - Tự động bật nếu now_dt nằm trong khung ngày/giờ đã hẹn trước.
        - Bật nếu Chế độ Thủ công đang mở và chưa vượt quá giới hạn tối đa hoặc thời gian chờ sau lượt đăng ký cuối.
        - Khi Chế độ Đăng ký đang bật -> tạm tắt cảnh báo người lạ và reset bộ đếm frame người lạ.
        """
        now_dt = now_dt or datetime.now()
        settings = self._read_settings_dict()
        use_ampm = settings.get("use_ampm", "0") == "1"
        is_dbg, kmap = self._reg_scope_keys(scope)
        schedules = parse_registration_schedules(settings.get(kmap["sched"], "[]"))

        today_iso = now_dt.strftime("%Y-%m-%d")
        hm_now = now_dt.strftime("%H:%M")

        matching = [
            s for s in schedules
            if s["date"] == today_iso and s["start_time"] <= hm_now < s["end_time"]
        ]
        active_schedule = max(matching, key=lambda x: x["end_time"]) if matching else None
        next_candidates = [
            s for s in schedules
            if (s["date"], s["start_time"]) > (today_iso, hm_now)
        ]
        next_schedule = next_candidates[0] if next_candidates else None

        def _safe_int(val, default_val):
            try:
                return max(0, int(float(val if val not in (None, "") else default_val)))
            except Exception:
                return default_val

        max_mins = _safe_int(settings.get(kmap["max"], "30"), 30)
        idle_mins = _safe_int(settings.get(kmap["idle"], "5"), 5)
        manual_active = settings.get(kmap["active"], "0") == "1"
        started_dt = _parse_iso_datetime(settings.get(kmap["started"], ""))
        last_reg_dt = _parse_iso_datetime(settings.get(kmap["last"], ""))
        auto_expired_reason = None

        if manual_active and auto_expire_manual:
            if max_mins > 0 and started_dt is not None and (now_dt - started_dt).total_seconds() >= max_mins * 60:
                auto_expired_reason = f"Hết thời gian tối đa {max_mins} phút của Chế độ Đăng ký Thủ công"
            elif idle_mins > 0 and last_reg_dt is not None and (now_dt - last_reg_dt).total_seconds() >= idle_mins * 60:
                auto_expired_reason = f"Không có lượt đăng ký mới sau {idle_mins} phút kể từ lượt cuối"

            if auto_expired_reason:
                self.db.set_setting(kmap["active"], "0")
                self.db.set_setting(kmap["started"], "")
                self.db.set_setting(kmap["last"], "")
                try:
                    self.db.log_admin_audit(None, "system", "REG_MODE_AUTO_OFF", auto_expired_reason)
                except Exception:
                    pass
                manual_active = False
                started_dt = None
                last_reg_dt = None

        rem_max_sec = None
        if manual_active and max_mins > 0 and started_dt is not None and now_dt >= started_dt:
            rem_max_sec = max(0, int(max_mins * 60 - (now_dt - started_dt).total_seconds()))

        rem_idle_sec = None
        if manual_active and idle_mins > 0 and last_reg_dt is not None and now_dt >= last_reg_dt:
            rem_idle_sec = max(0, int(idle_mins * 60 - (now_dt - last_reg_dt).total_seconds()))

        rem_candidates = []
        if rem_max_sec is not None:
            rem_candidates.append((rem_max_sec, "max"))
        if rem_idle_sec is not None:
            rem_candidates.append((rem_idle_sec, "idle"))

        if rem_candidates:
            manual_rem_sec, manual_rem_reason = min(rem_candidates, key=lambda x: x[0])
        else:
            manual_rem_sec, manual_rem_reason = None, None

        scheduled_active = active_schedule is not None
        is_active = bool(scheduled_active or manual_active)

        if is_active:
            self.reset_stranger("IN")
            self.reset_stranger("OUT")

        def _fmt_sched(s: dict | None) -> dict | None:
            if not s:
                return None
            try:
                d_label = datetime.strptime(s["date"], "%Y-%m-%d").strftime("%d/%m/%Y")
            except Exception:
                d_label = s["date"]
            s_t = _format_schedule_time(s["start_time"], use_ampm)
            e_t = _format_schedule_time(s["end_time"], use_ampm)
            note = (s.get("note") or "").strip()
            display = f"{d_label} - {s_t} đến {e_t}"
            return {
                "date": s["date"],
                "date_display": d_label,
                "start_time": s["start_time"],
                "end_time": s["end_time"],
                "start_display": s_t,
                "end_display": e_t,
                "note": note,
                "display": display,
            }

        active_sched_fmt = _fmt_sched(active_schedule)
        next_sched_fmt = _fmt_sched(next_schedule)

        if is_active:
            parts = []
            if scheduled_active and active_sched_fmt:
                parts.append(f"Hẹn giờ đến {active_sched_fmt['end_display']}")
            if manual_active:
                if manual_rem_sec is not None:
                    mins_left, secs_left = divmod(manual_rem_sec, 60)
                    parts.append(f"Thủ công · Tự tắt sau {mins_left:02d}:{secs_left:02d}")
                else:
                    parts.append("Thủ công · Không giới hạn thời gian")
            source_summary = " | ".join(parts)
            next_text = next_sched_fmt["display"] if next_sched_fmt else "Chưa có lịch hẹn tiếp theo"
        else:
            source_summary = "Đang tắt"
            next_text = next_sched_fmt["display"] if next_sched_fmt else "Chưa có lịch hẹn tiếp theo"

        return {
            "active": is_active,
            "is_debug": is_dbg,
            "scheduled_active": scheduled_active,
            "manual_active": manual_active,
            "suppress_stranger_alerts": is_active,
            "active_schedule": active_sched_fmt,
            "next_schedule": next_sched_fmt,
            "next_text": next_text,
            "source_summary": source_summary,
            "schedules": schedules,
            "manual_max_minutes": max_mins,
            "manual_idle_minutes": idle_mins,
            "manual_started_at": settings.get(kmap["started"], ""),
            "manual_last_reg_at": settings.get(kmap["last"], ""),
            "manual_remaining_seconds": manual_rem_sec,
            "manual_remaining_reason": manual_rem_reason,
            "auto_expired_reason": auto_expired_reason,
        }

    def set_manual_registration_mode(
        self,
        enabled: bool,
        now_dt: datetime | None = None,
        actor_id: int | None = None,
        actor_username: str = "admin",
        scope: str | None = None,
    ) -> dict:
        """Bật hoặc tắt Chế độ Đăng ký Thủ công theo luồng Chính hoặc Debug và đồng bộ xuống CSDL dùng chung."""
        now_dt = now_dt or datetime.now()
        use_dbg, kmap = self._reg_scope_keys(scope)
        scope_label = "giả lập Debug" if use_dbg else "Chính"
        if enabled:
            self.db.set_setting(kmap["active"], "1")
            self.db.set_setting(kmap["started"], now_dt.strftime("%Y-%m-%d %H:%M:%S"))
            self.db.set_setting(kmap["last"], "")
            try:
                self.db.log_admin_audit(
                    actor_id,
                    actor_username,
                    "REG_MODE_DEBUG_MANUAL_ON" if use_dbg else "REG_MODE_MANUAL_ON",
                    f"Mở Chế độ Đăng ký Sinh viên Thủ công ({scope_label})",
                )
            except Exception:
                pass
        else:
            self.db.set_setting(kmap["active"], "0")
            self.db.set_setting(kmap["started"], "")
            self.db.set_setting(kmap["last"], "")
            try:
                self.db.log_admin_audit(
                    actor_id,
                    actor_username,
                    "REG_MODE_DEBUG_MANUAL_OFF" if use_dbg else "REG_MODE_MANUAL_OFF",
                    f"Tắt Chế độ Đăng ký Sinh viên Thủ công ({scope_label})",
                )
            except Exception:
                pass
        self.reset_stranger("IN")
        self.reset_stranger("OUT")
        return self.evaluate_registration_mode(now_dt=now_dt, auto_expire_manual=False, scope=scope)

    def mark_registration_completed(self, now_dt: datetime | None = None):
        """Ghi nhận mốc hoàn tất 1 lượt đăng ký sinh viên mới để đếm thời gian chờ tắt Thủ công."""
        now_dt = now_dt or datetime.now()
        self.reset_stranger("IN")
        self.reset_stranger("OUT")
        _, kmap = self._reg_scope_keys(None)
        if self.db.get_setting(kmap["active"], "0") == "1":
            self.db.set_setting(kmap["last"], now_dt.strftime("%Y-%m-%d %H:%M:%S"))


def _parse_iso_datetime(raw: str) -> datetime | None:
    txt = str(raw or "").strip()
    if not txt:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(txt, fmt)
        except Exception:
            pass
    try:
        return datetime.fromisoformat(txt)
    except Exception:
        return None


def parse_registration_schedules(raw_value) -> list[dict]:
    """Chuyển chuỗi JSON hoặc danh sách khung hẹn Chế độ Đăng ký thành danh sách chuẩn hóa."""
    if isinstance(raw_value, str):
        raw_str = raw_value.strip()
        if not raw_str:
            items = []
        else:
            try:
                loaded = json.loads(raw_str)
                items = loaded if isinstance(loaded, list) else []
            except Exception:
                items = []
    elif isinstance(raw_value, list):
        items = raw_value
    else:
        items = []

    normalized = []
    for item in items:
        if not isinstance(item, dict):
            continue
        d_str = str(item.get("date") or "").strip()
        s_str = str(item.get("start_time") or "").strip()
        e_str = str(item.get("end_time") or "").strip()
        note = str(item.get("note") or "").strip()[:80]
        if not (d_str and s_str and e_str):
            continue
        normalized.append({
            "date": d_str,
            "start_time": s_str[:5],
            "end_time": e_str[:5],
            "note": note,
            "is_debug": bool(item.get("is_debug", False)),
        })
    normalized.sort(key=lambda x: (x["date"], x["start_time"], x["end_time"]))
    return normalized


def validate_registration_schedules(
    schedules: list[dict] | None,
    use_ampm: bool = False,
    disallow_past: bool = False,
    reference_dt: datetime | None = None,
    existing_keys: set[tuple[str, str, str]] | None = None,
) -> tuple[bool, list[dict] | None, str | None]:
    """Kiểm tra tính hợp lệ danh sách khung hẹn theo ngày cụ thể cho Chế độ Đăng ký."""
    if not schedules:
        return True, [], None
    if not isinstance(schedules, list):
        return False, None, "Danh sách lịch hẹn Chế độ Đăng ký không hợp lệ."

    def _parse_hm(val: str, desc: str) -> tuple[int, str]:
        txt = str(val or "").strip()
        parts = txt.split(":")
        if len(parts) < 2:
            raise ValueError(f"{desc} '{txt}' phải có định dạng HH:MM.")
        h, m = int(parts[0]), int(parts[1])
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError(f"{desc} '{txt}' không nằm trong khoảng giờ hợp lệ.")
        return h * 60 + m, f"{h:02d}:{m:02d}"

    _fmt = lambda val: _format_schedule_time(val, use_ampm)
    ref_dt = reference_dt or datetime.now()
    ref_date_iso = ref_dt.strftime("%Y-%m-%d")
    ref_hm = ref_dt.strftime("%H:%M")

    cleaned = []
    seen = set()
    for idx, raw in enumerate(schedules):
        if not isinstance(raw, dict):
            return False, None, f"Mục lịch hẹn thứ {idx + 1} không hợp lệ."
        d_str = str(raw.get("date") or "").strip()
        try:
            d_obj = datetime.strptime(d_str, "%Y-%m-%d")
            d_norm = d_obj.strftime("%Y-%m-%d")
            d_label = d_obj.strftime("%d/%m/%Y")
        except Exception:
            return False, None, f"Lịch hẹn thứ {idx + 1}: Ngày '{d_str}' không đúng định dạng YYYY-MM-DD."

        try:
            m_start, s_norm = _parse_hm(raw.get("start_time", ""), f"Giờ bắt đầu ngày {d_label}")
            m_end, e_norm = _parse_hm(raw.get("end_time", ""), f"Giờ kết thúc ngày {d_label}")
        except ValueError as e:
            return False, None, str(e)

        if m_start >= m_end:
            return False, None, f"Lịch hẹn ngày {d_label}: Giờ kết thúc {_fmt(e_norm)} phải muộn hơn giờ bắt đầu {_fmt(s_norm)}."

        key = (d_norm, s_norm, e_norm)
        if key in seen:
            return False, None, f"Lịch hẹn ngày {d_label} từ {_fmt(s_norm)} đến {_fmt(e_norm)} bị trùng lặp."
        seen.add(key)

        if disallow_past and (existing_keys is None or key not in existing_keys):
            if d_norm < ref_date_iso:
                return False, None, f"Không thể thêm lịch hẹn ngày {d_label} vì đã ở trong quá khứ."
            if d_norm == ref_date_iso and e_norm <= ref_hm:
                return False, None, f"Không thể thêm lịch hẹn ngày {d_label} từ {_fmt(s_norm)} đến {_fmt(e_norm)} vì khung giờ đã kết thúc."

        cleaned.append({
            "date": d_norm,
            "start_time": s_norm,
            "end_time": e_norm,
            "note": str(raw.get("note") or "").strip()[:80],
            "is_debug": bool(raw.get("is_debug", False)),
        })

    cleaned.sort(key=lambda x: (x["date"], x["start_time"], x["end_time"]))
    return True, cleaned, None


def _format_schedule_time(time_str: str, use_ampm: bool = False) -> str:
    """Định dạng chuỗi giờ (HH:mm) sang 12h (hh:mm AP) nếu use_ampm=True."""
    if not time_str or not use_ampm:
        return time_str or ""
    try:
        parts = str(time_str).strip().split(":")
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
        ap = "AM" if h < 12 else "PM"
        h12 = h % 12
        if h12 == 0:
            h12 = 12
        return f"{h12:02d}:{m:02d} {ap}"
    except Exception:
        return time_str


def validate_schedule_chronology(sessions: list[dict], use_ampm: bool = False) -> str | None:
    """
    Kiểm tra tính logic thực tế của danh sách ca học.
    Thứ tự logic bắt buộc cho từng ca học:
    checkin_open < class_start <= late_threshold <= checkin_cutoff <= early_threshold <= class_end <= transition_cutoff

    Thứ tự logic bắt buộc giữa các ca học liên tiếp (nếu có):
    - Ca sau phải mở cổng sau ca trước (curr_open < next_open)
    - Ca trước phải kết thúc trước khi ca sau mở cổng (curr_end <= next_open)
    - Giờ chuyển ca trước không được muộn hơn giờ mở cổng ca sau (curr_trans <= next_open)

    Trả về chuỗi thông báo lỗi tiếng Việt nếu vi phạm, hoặc None nếu hoàn toàn hợp lệ.
    Hỗ trợ định dạng hiển thị giờ 12h (AM/PM) khi use_ampm=True.
    """
    if not sessions:
        return "Hệ thống phải có ít nhất 1 ca học."

    _fmt = lambda val: _format_schedule_time(val, use_ampm)

    def _to_min(val: str, field_desc: str) -> int:
        try:
            parts = str(val).strip().split(":")
            h, m = int(parts[0]), int(parts[1])
            if not (0 <= h <= 23 and 0 <= m <= 59):
                raise ValueError()
            return h * 60 + m
        except Exception:
            raise ValueError(f"Định dạng {field_desc} '{val}' không hợp lệ (phải là HH:mm).")

    parsed = []
    for idx, s in enumerate(sessions):
        name = s.get("name") or f"Ca {idx + 1}"
        try:
            m_open = _to_min(s.get("checkin_open", ""), f"Giờ mở cổng của '{name}'")
            m_start = _to_min(s.get("class_start", ""), f"Giờ bắt đầu của '{name}'")
            m_late = _to_min(s.get("late_threshold", ""), f"Hạn chót đúng giờ của '{name}'")
            m_cutoff = _to_min(s.get("checkin_cutoff", ""), f"Giờ đóng cổng của '{name}'")
            m_early = _to_min(s.get("early_threshold", ""), f"Hạn chót về sớm của '{name}'")
            m_end = _to_min(s.get("class_end", ""), f"Giờ kết thúc của '{name}'")
            m_trans = _to_min(s.get("transition_cutoff", s.get("class_end", "")), f"Giờ chuyển ca của '{name}'")
        except ValueError as e:
            return str(e)

        # 1. Kiểm tra logic trong cùng một ca học (Intra-session)
        if m_open >= m_start:
            return f"Ca học '{name}': Giờ mở cổng ({_fmt(s.get('checkin_open'))}) phải sớm hơn giờ bắt đầu ca học ({_fmt(s.get('class_start'))})."

        if m_start > m_late:
            return f"Ca học '{name}': Hạn chót tính đúng giờ ({_fmt(s.get('late_threshold'))}) không được sớm hơn giờ bắt đầu ca học ({_fmt(s.get('class_start'))})."

        if m_late > m_cutoff:
            return f"Ca học '{name}': Giờ đóng cổng tính vắng ({_fmt(s.get('checkin_cutoff'))}) không được sớm hơn hạn chót đúng giờ ({_fmt(s.get('late_threshold'))})."

        if m_cutoff > m_early:
            return f"Ca học '{name}': Hạn chót tính về sớm ({_fmt(s.get('early_threshold'))}) không được sớm hơn giờ đóng cổng ({_fmt(s.get('checkin_cutoff'))})."

        if m_early > m_end:
            return f"Ca học '{name}': Giờ kết thúc buổi học ({_fmt(s.get('class_end'))}) không được sớm hơn hạn chót tính về sớm ({_fmt(s.get('early_threshold'))})."

        if m_end > m_trans:
            return f"Ca học '{name}': Giờ chuyển sang ca sau ({_fmt(s.get('transition_cutoff'))}) không được sớm hơn giờ kết thúc buổi học ({_fmt(s.get('class_end'))})."

        parsed.append({
            "name": name,
            "raw": s,
            "open": m_open,
            "start": m_start,
            "late": m_late,
            "cutoff": m_cutoff,
            "early": m_early,
            "end": m_end,
            "trans": m_trans
        })

    # 2. Kiểm tra logic giữa các ca học liên tiếp (Inter-session)
    for i in range(len(parsed) - 1):
        curr_p = parsed[i]
        next_p = parsed[i + 1]

        if curr_p["open"] >= next_p["open"]:
            return f"Thứ tự ca học không hợp lệ: '{next_p['name']}' (mở cổng lúc {_fmt(next_p['raw'].get('checkin_open'))}) không được mở trước hoặc cùng lúc với '{curr_p['name']}' (mở cổng lúc {_fmt(curr_p['raw'].get('checkin_open'))})."

        if curr_p["end"] > next_p["open"]:
            return f"'{curr_p['name']}' kết thúc ({_fmt(curr_p['raw'].get('class_end'))}) sau khi '{next_p['name']}' mở cổng ({_fmt(next_p['raw'].get('checkin_open'))}). Các ca học không được chồng lấn nhau."

        if curr_p["trans"] > next_p["open"]:
            return f"Giờ chuyển ca của '{curr_p['name']}' ({_fmt(curr_p['raw'].get('transition_cutoff'))}) không được muộn hơn giờ mở cổng của '{next_p['name']}' ({_fmt(next_p['raw'].get('checkin_open'))})."

    return None

