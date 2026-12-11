"""Kiểm thử tự động cho Webapp độc lập (Bước 1 & Bước 1.5)."""
from __future__ import annotations

import os
import sys
from datetime import date

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtGui import QImage

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from attendance_logic import AttendanceLogic
from db import DatabaseManager
from webapp_standalone.runtime import WebappRuntime
from webapp_standalone.server import create_app


@pytest.fixture(scope="module")
def qt_core():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


@pytest.fixture()
def test_env(tmp_path, qt_core):
    db_path = str(tmp_path / "test_attendance.db")
    runtime = WebappRuntime(db_path=db_path, start_cameras=False, enable_esp32=False)

    # Tạo lớp học & sinh viên thuộc 2 lớp khác nhau
    runtime.db.add_class("D22CQCN01")
    runtime.db.add_class("D22CQCN02")

    emb = np.ones(512, dtype=np.float32)
    emb /= np.linalg.norm(emb)
    sid1 = runtime.db.add_student("SV001", "Nguyễn Văn An", "D22CQCN01", emb)
    sid2 = runtime.db.add_student("SV002", "Trần Thị Bình", "D22CQCN02", emb)

    today = date.today().isoformat()
    runtime.db.record_check_in(sid1, "07:20:00", "DUNG_GIO", today_str=today, session_id=1)
    runtime.db.record_check_in(sid2, "07:55:00", "DI_TRE", today_str=today, session_id=1)

    # Tạo thêm tài khoản manager, teacher (chỉ D22CQCN01), technician
    runtime.db.create_admin_user("mgr1", "Giáo vụ A", "Pass1234!", role="manager", actor_username="admin")
    runtime.db.create_admin_user("gv1", "Giáo viên B", "Pass1234!", role="teacher", actor_username="admin")
    gv = runtime.db.get_admin_user_by_username("gv1")
    runtime.db.set_admin_user_classes(gv["id"], ["D22CQCN01"], actor_username="admin")
    runtime.db.create_admin_user("tech1", "Kỹ thuật C", "Pass1234!", role="technician", actor_username="admin")

    app = create_app(runtime, session_secret="test-secret-key")
    client = TestClient(app)
    yield client, runtime, db_path
    runtime.shutdown()


def _login(client: TestClient, username: str, password: str):
    return client.post("/api/login", json={"username": username, "password": password})


def test_unauthenticated_access_blocked(test_env):
    client, _, _ = test_env
    res_root = client.get("/", follow_redirects=False)
    assert res_root.status_code == 302
    assert res_root.headers["location"] == "/login"

    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/reports").status_code == 401
    assert client.get("/api/reports/export").status_code == 401
    assert client.get("/api/settings").status_code == 401
    assert client.get("/api/debug/state").status_code == 401


def test_qimage_frame_conversion_and_snapshot(test_env):
    client, runtime, _ = test_env
    img = QImage(320, 180, QImage.Format.Format_RGB888)
    img.fill(0x224466)
    runtime._on_frame_ready(img, "IN")
    jpg, seq = runtime.get_frame("IN")
    assert seq >= 1
    assert jpg[:2] == b"\xff\xd8"

    res = _login(client, "admin", "admin123")
    assert res.status_code == 200
    snap = client.get("/api/snapshot/in")
    assert snap.status_code == 200
    assert snap.content[:2] == b"\xff\xd8"


def test_super_admin_dashboard_reports_excel_and_debug(test_env):
    client, runtime, _ = test_env
    assert _login(client, "admin", "admin123").status_code == 200

    dash = client.get("/api/dashboard").json()
    assert dash["attendance_allowed"] is True
    assert dash["stats"]["total"] == 2
    assert dash["stats"]["ontime"] == 1
    assert dash["stats"]["late"] == 1
    assert len(dash["logs"]) == 2

    today = date.today().isoformat()
    rep = client.get(f"/api/reports?date={today}&class_name=D22CQCN01").json()
    assert rep["summary"]["total_records"] == 1
    assert rep["logs"][0]["student_code"] == "SV001"

    xlsx = client.get(f"/api/reports/export?date={today}")
    assert xlsx.status_code == 200
    assert xlsx.content[:2] == b"PK"

    # Debug mode isolation
    dbg_on = client.post("/api/debug/toggle", json={"enabled": True})
    assert dbg_on.status_code == 200
    assert dbg_on.json()["debug_active"] is True
    assert runtime.db.is_debug is True

    dash_dbg = client.get("/api/dashboard").json()
    assert dash_dbg["debug_active"] is True
    assert len(dash_dbg["logs"]) == 0

    dbg_off = client.post("/api/debug/toggle", json={"enabled": False})
    assert dbg_off.status_code == 200
    assert dbg_off.json()["debug_active"] is False
    assert len(client.get("/api/dashboard").json()["logs"]) == 2


def test_teacher_rbac_class_scoping(test_env):
    client, _, _ = test_env
    assert _login(client, "gv1", "Pass1234!").status_code == 200

    dash = client.get("/api/dashboard").json()
    assert dash["attendance_allowed"] is True
    assert dash["stats"]["total"] == 1
    assert len(dash["logs"]) == 1
    assert dash["logs"][0]["class_name"] == "D22CQCN01"

    # Cố lọc lớp không được phân công -> rỗng
    today = date.today().isoformat()
    rep_other = client.get(f"/api/reports?date={today}&class_name=D22CQCN02").json()
    assert rep_other["summary"]["total_records"] == 0

    # Không có quyền vào Cấu hình hoặc Debug Mode
    assert client.get("/api/settings").status_code == 403
    assert client.post("/api/debug/toggle", json={"enabled": True}).status_code == 403


def test_technician_privacy_and_manager_denied(test_env):
    client, _, _ = test_env
    assert _login(client, "mgr1", "Pass1234!").status_code == 200
    assert client.get("/api/settings").status_code == 403
    assert client.post("/api/debug/toggle", json={"enabled": True}).status_code == 403

    assert _login(client, "tech1", "Pass1234!").status_code == 200
    dash = client.get("/api/dashboard").json()
    assert dash["attendance_allowed"] is False
    assert dash["stats"] is None
    assert dash["logs"] == []
    assert dash["last_card"] is None

    # Technician được phép xem Cấu hình nhưng bị chặn Báo cáo & Debug
    assert client.get("/api/settings").status_code == 200
    assert client.get("/api/reports").status_code == 403
    assert client.get("/api/reports/export").status_code == 403
    assert client.post("/api/debug/toggle", json={"enabled": True}).status_code == 403
    assert client.get("/api/snapshot/count").status_code == 200


def test_webapp_settings_sync_to_original_desktop_app(test_env):
    """Kiểm chứng thay đổi Cấu hình & tùy chọn Debug trên Webapp được ghi xuống SQLite và app gốc đọc được ngay."""
    client, _, db_path = test_env
    assert _login(client, "admin", "admin123").status_code == 200

    # 1. Kiểm tra validate logic ca học sai (giờ mở cổng >= giờ bắt đầu)
    cur_cfg = client.get("/api/settings").json()
    bad_sessions = [dict(s) for s in cur_cfg["sessions"]]
    bad_sessions[0]["checkin_open"] = "08:00"
    bad_sessions[0]["class_start"] = "07:30"
    bad_res = client.post("/api/settings", json={"sessions": bad_sessions, "settings": cur_cfg["settings"]})
    assert bad_res.status_code == 400

    # 2. Lưu cấu hình mới từ Webapp
    good_sessions = [dict(s) for s in cur_cfg["sessions"]]
    good_sessions[0]["late_threshold"] = "07:50"
    new_settings = {
        "camera_in": "2",
        "camera_out": "3",
        "use_ampm": True,
        "face_threshold": 0.65,
        "verification_duration": 4.5,
        "verification_ratio": 80,
        "anti_spoofing_enabled": True,
        "spoof_threshold": 0.90,
        "headcount_conf": 0.35,
        "min_face_size_pct": 22,
        "strictness_preset": "custom",
        "max_roll_deg": 10,
        "max_yaw_pct": 20,
    }
    save_res = client.post("/api/settings", json={"sessions": good_sessions, "settings": new_settings})
    assert save_res.status_code == 200

    # Đổi tùy chọn debug_allow_multiple_scans từ Webapp
    assert client.post("/api/debug/multiple-scans", json={"enabled": False}).status_code == 200

    # 3. Khởi tạo DatabaseManager + AttendanceLogic độc lập như app gốc (app.py) để kiểm chứng đồng bộ
    desktop_db = DatabaseManager(db_path=db_path)
    desktop_logic = AttendanceLogic(desktop_db)

    assert desktop_db.get_setting("camera_in") == "2"
    assert desktop_db.get_setting("camera_out") == "3"
    assert desktop_db.get_setting("use_ampm") == "1"
    assert desktop_db.get_setting("face_threshold") == "0.65"
    assert desktop_db.get_setting("verification_duration") == "4.5"
    assert desktop_db.get_setting("verification_ratio") == "80"
    assert desktop_db.get_setting("anti_spoofing_enabled") == "1"
    assert desktop_db.get_setting("spoof_threshold") == "0.9"
    assert desktop_db.get_setting("headcount_conf") == "0.35"
    assert desktop_db.get_setting("min_face_size_pct") == "22"
    assert desktop_db.get_setting("max_roll_deg") == "10"
    assert desktop_db.get_setting("max_yaw_pct") == "20"
    assert desktop_db.get_setting("strictness_preset") == "strict"
    assert desktop_db.get_setting("debug_allow_multiple_scans") == "0"
    assert desktop_logic.allow_multiple_debug_scans is False

    desktop_sessions = desktop_db.get_all_sessions(only_active=False)
    assert desktop_sessions[0]["late_threshold"] == "07:50"
    assert desktop_db.get_setting("late_threshold") == "07:50"

    # 4. Kiểm tra tải lên tệp video nguồn camera từ Webapp (chỉ cho phép .mp4/.avi/.mkv/.mov)
    bad_up = client.post("/api/settings/upload-video", files={"file": ("evil.txt", b"hello", "text/plain")})
    assert bad_up.status_code == 400
    good_up = client.post("/api/settings/upload-video", files={"file": ("test_cam_sync.mp4", b"fake-mp4-data", "video/mp4")})
    assert good_up.status_code == 200
    uploaded_path = good_up.json()["path"]
    assert uploaded_path.endswith(".mp4") and os.path.exists(uploaded_path)
    try:
        good_settings = dict(new_settings, camera_in="rtsp://192.168.1.50:554/ch0", camera_out=uploaded_path)
        res_cam = client.post("/api/settings", json={"sessions": good_sessions, "settings": good_settings})
        assert res_cam.status_code == 200
        assert desktop_db.get_setting("camera_in") == "rtsp://192.168.1.50:554/ch0"
        assert desktop_db.get_setting("camera_out") == uploaded_path
    finally:
        if os.path.exists(uploaded_path):
            os.remove(uploaded_path)


def test_debug_virtual_clock_mock_and_simulation_tools(test_env):
    client, runtime, db_path = test_env
    assert _login(client, "admin", "admin123").status_code == 200

    # Bật Debug với đồng hồ đóng băng ở 07:48:00 (sau late_threshold 07:45 -> Đi trễ)
    res_on = client.post(
        "/api/debug/toggle",
        json={"enabled": True, "date": "2099-01-15", "time": "07:48:00", "frozen": True},
    )
    assert res_on.status_code == 200
    assert res_on.json()["state"]["virtual_date"] == "2099-01-15"

    # Tạo sinh viên ảo
    mock_res = client.post(
        "/api/debug/mock/create",
        json={"class_names": ["LỚP_TEST_A"], "num_per_class": 2},
    )
    assert mock_res.status_code == 200
    assert mock_res.json()["created_students"] == 2
    mock_students = mock_res.json()["state"]["mock_students"]
    stu_id = mock_students[0]["id"]

    # Giả lập quét Cổng Vào -> Đi trễ
    sim_in = client.post("/api/debug/simulate-scan", json={"student_id": stu_id, "gate": "IN"})
    assert sim_in.status_code == 200
    assert sim_in.json()["ok"] is True
    assert sim_in.json()["status"] == "DI_TRE"

    # Kiểm tra dashboard hiển thị bản ghi Debug nhưng bảng thật (app gốc is_debug=False) vẫn không bị ảnh hưởng
    dash = client.get("/api/dashboard").json()
    assert len(dash["logs"]) == 1
    assert dash["logs"][0]["status"] == "DI_TRE"

    desktop_real_db = DatabaseManager(db_path=db_path)
    assert desktop_real_db.get_attendance_logs("2099-01-15") == []

    # Điều chỉnh giờ tới 11:20:00 (sau early_threshold 11:15) rồi quét Cổng Ra
    clk_res = client.post(
        "/api/debug/clock",
        json={"action": "set", "date": "2099-01-15", "time": "11:20:00", "frozen": True},
    )
    assert clk_res.status_code == 200
    sim_out = client.post("/api/debug/simulate-scan", json={"student_id": stu_id, "gate": "OUT"})
    assert sim_out.status_code == 200
    assert sim_out.json()["ok"] is True

    # Giả lập người lạ
    stranger_res = client.post("/api/debug/simulate-stranger")
    assert stranger_res.status_code == 200
    assert len(client.get("/api/dashboard").json()["alerts"]) >= 1

    # Chuyển giờ ra ngoài ca (23:18:00) -> active_session phải là None (Ngoài giờ)
    client.post("/api/debug/clock", json={"action": "set", "date": "2099-01-15", "time": "23:18:00", "frozen": True})
    assert client.get("/api/dashboard").json()["active_session"] is None

    # Chuyển giờ vào trong Ca 1 (08:00:00) -> active_session là Ca 1
    client.post("/api/debug/clock", json={"action": "set", "date": "2099-01-15", "time": "08:00:00", "frozen": True})
    assert client.get("/api/dashboard").json()["active_session"]["name"] == "Ca 1"

    # Xóa điểm danh ngày giả lập
    clr_date = client.post("/api/debug/clear-date")
    assert clr_date.status_code == 200
    assert clr_date.json()["deleted"] == 1

    # Tắt Debug -> tự động dọn sạch sinh viên ảo
    assert client.post("/api/debug/toggle", json={"enabled": False}).status_code == 200
    assert runtime.db.get_mock_students() == []


def test_students_and_classes_rbac_and_crud(test_env):
    client, runtime, _ = test_env

    # 1. Technician bị chặn hoàn toàn
    assert _login(client, "tech1", "Pass1234!").status_code == 200
    assert client.get("/api/students").status_code == 403
    assert client.post("/api/classes", json={"name": "NEW_CLS"}).status_code == 403

    # 2. Teacher chỉ xem được sinh viên thuộc lớp được phân công (chỉ đọc)
    assert _login(client, "gv1", "Pass1234!").status_code == 200
    stu_t = client.get("/api/students").json()
    assert stu_t["can_edit"] is False
    assert len(stu_t["students"]) == 1
    assert stu_t["students"][0]["student_code"] == "SV001"
    stu_id = stu_t["students"][0]["id"]
    assert client.put(f"/api/students/{stu_id}", json={"student_code": "SV001", "full_name": "X", "class_name": "D22CQCN01"}).status_code == 403
    assert client.delete(f"/api/students/{stu_id}").status_code == 403
    assert client.post("/api/classes", json={"name": "NEW_CLS"}).status_code == 403

    # 3. Manager & super_admin có quyền xem, tìm kiếm, thêm lớp, sửa, xóa sinh viên
    assert _login(client, "mgr1", "Pass1234!").status_code == 200
    stu_m = client.get("/api/students?q=Bình").json()
    assert stu_m["can_edit"] is True
    assert len(stu_m["students"]) == 1
    assert stu_m["students"][0]["student_code"] == "SV002"

    # Thêm lớp mới
    cls_add = client.post("/api/classes", json={"name": "D22CQCN03"})
    assert cls_add.status_code == 200
    assert "D22CQCN03" in cls_add.json()["classes"]

    # Chặn chuyển sang lớp chưa tồn tại và chặn trùng MSSV
    assert client.put(f"/api/students/{stu_id}", json={"student_code": "SV001", "full_name": "An", "class_name": "NO_CLASS"}).status_code == 400
    assert client.put(f"/api/students/{stu_id}", json={"student_code": "SV002", "full_name": "An", "class_name": "D22CQCN01"}).status_code == 400

    # Cập nhật hợp lệ -> phản ánh xuống SQLite
    upd = client.put(f"/api/students/{stu_id}", json={"student_code": "SV001", "full_name": "Nguyễn Văn An Updated", "class_name": "D22CQCN03"})
    assert upd.status_code == 200
    assert runtime.db.get_student_by_code("SV001")["full_name"] == "Nguyễn Văn An Updated"
    assert runtime.db.get_student_by_code("SV001")["class_name"] == "D22CQCN03"

    # Không cho xóa lớp đang có SV; sau khi xóa SV thì xóa được lớp
    assert client.delete("/api/classes/D22CQCN03").status_code == 400
    assert client.delete(f"/api/students/{stu_id}").status_code == 200
    assert client.delete("/api/classes/D22CQCN03").status_code == 200


def test_batch_delete_students_and_attendance_rbac(test_env):
    client, runtime, _ = test_env
    today = date.today().isoformat()

    # Tạo thêm 1 sinh viên lớp D22CQCN01 để test xóa hàng loạt
    emb = np.ones(512, dtype=np.float32)
    emb /= np.linalg.norm(emb)
    sid3 = runtime.db.add_student("SV003", "Lê Văn Cường", "D22CQCN01", emb)
    runtime.db.record_check_in(sid3, "07:25:00", "DUNG_GIO", today_str=today, session_id=1)

    # 1. Teacher chỉ được xóa điểm danh thuộc lớp phụ trách (D22CQCN01), không được xóa SV hay điểm danh lớp D22CQCN02
    assert _login(client, "gv1", "Pass1234!").status_code == 200
    assert client.post("/api/students/batch-delete", json={"ids": [sid3]}).status_code == 403

    all_logs = runtime.db.get_attendance_logs(today)
    log_c1 = [r["id"] for r in all_logs if r["class_name"] == "D22CQCN01"]
    log_c2 = [r["id"] for r in all_logs if r["class_name"] == "D22CQCN02"]
    assert client.post("/api/reports/batch-delete", json={"ids": log_c2}).status_code == 403
    del_t = client.post("/api/reports/batch-delete", json={"ids": log_c1})
    assert del_t.status_code == 200
    assert del_t.json()["deleted"] == len(log_c1)

    # 2. Technician bị chặn cả 2
    assert _login(client, "tech1", "Pass1234!").status_code == 200
    assert client.post("/api/students/batch-delete", json={"ids": [sid3]}).status_code == 403
    assert client.post("/api/reports/batch-delete", json={"ids": log_c2}).status_code == 403

    # 3. Manager xóa hàng loạt sinh viên & điểm danh còn lại
    assert _login(client, "mgr1", "Pass1234!").status_code == 200
    del_att = client.post("/api/reports/batch-delete", json={"ids": log_c2})
    assert del_att.status_code == 200
    assert del_att.json()["deleted"] == len(log_c2)
    assert runtime.db.get_attendance_logs(today) == []

    all_stu_ids = [s["id"] for s in runtime.db.get_all_active_students()]
    del_stu = client.post("/api/students/batch-delete", json={"ids": all_stu_ids})
    assert del_stu.status_code == 200
    assert del_stu.json()["deleted"] == len(all_stu_ids)
    assert runtime.db.get_all_active_students() == []


def test_registration_mode_schedules_manual_expiry_and_rbac(test_env):
    from datetime import datetime, timedelta
    client, runtime, _ = test_env

    # 1. Phân quyền bật/tắt Chế độ Đăng ký Thủ công: technician -> 403; teacher / manager / super_admin -> 200
    assert _login(client, "tech1", "Pass1234!").status_code == 200
    assert client.post("/api/registration-mode/manual", json={"enabled": True}).status_code == 403

    assert _login(client, "gv1", "Pass1234!").status_code == 200
    r_gv = client.post("/api/registration-mode/manual", json={"enabled": True})
    assert r_gv.status_code == 200
    assert r_gv.json()["registration_mode"]["manual_active"] is True
    assert r_gv.json()["registration_mode"]["suppress_stranger_alerts"] is True

    # Trong khi Chế độ Đăng ký đang bật -> _on_stranger_detected 15 lần không kích hoạt cảnh báo
    alerts_before = len(runtime._live_alerts)
    for _ in range(15):
        runtime._on_stranger_detected("IN")
    assert len(runtime._live_alerts) == alerts_before
    assert runtime.attendance_logic.stranger_frame_counts["IN"] == 0

    assert _login(client, "mgr1", "Pass1234!").status_code == 200
    r_mgr = client.post("/api/registration-mode/manual", json={"enabled": False})
    assert r_mgr.status_code == 200
    assert r_mgr.json()["registration_mode"]["active"] is False

    # Kiểm tra _on_no_face_detected reset bộ đếm người lạ để chống cộng dồn
    for _ in range(6):
        runtime._on_stranger_detected("IN")
    assert runtime.attendance_logic.stranger_frame_counts["IN"] == 6
    runtime._on_no_face_detected("IN")
    assert runtime.attendance_logic.stranger_frame_counts["IN"] == 0

    # 2. Lưu cấu hình lịch hẹn ngày cụ thể & 2 ngưỡng tự tắt qua /api/settings
    assert _login(client, "admin", "admin123").status_code == 200
    cur_settings = client.get("/api/settings").json()
    bad_cfg = dict(cur_settings["settings"])
    bad_cfg["reg_schedules"] = [{"date": "2026-12-15", "start_time": "10:00", "end_time": "09:00", "note": "Lỗi"}]
    assert client.post("/api/settings", json={"sessions": cur_settings["sessions"], "settings": bad_cfg}).status_code == 400

    good_cfg = dict(cur_settings["settings"])
    good_cfg["reg_manual_max_minutes"] = 10
    good_cfg["reg_manual_idle_minutes"] = 3
    good_cfg["reg_schedules"] = [
        {"date": "2026-12-15", "start_time": "08:00", "end_time": "09:00", "note": "Ca đăng ký sáng"}
    ]
    assert client.post("/api/settings", json={"sessions": cur_settings["sessions"], "settings": good_cfg}).status_code == 200

    # Kiểm chứng lưu lịch hẹn trực tiếp qua /api/registration-mode/schedules và RBAC
    assert _login(client, "gv1", "Pass1234!").status_code == 200
    assert client.post("/api/registration-mode/schedules", json={"schedules": good_cfg["reg_schedules"]}).status_code == 403
    assert _login(client, "admin", "admin123").status_code == 200
    # Ngoài chế độ Debug: không cho phép thêm ngày trong quá khứ
    past_sched = [{"date": "2020-01-01", "start_time": "08:00", "end_time": "09:00", "note": "Quá khứ"}]
    assert client.post("/api/registration-mode/schedules", json={"schedules": past_sched}).status_code == 400
    r_sched = client.post("/api/registration-mode/schedules", json={"schedules": good_cfg["reg_schedules"]})
    assert r_sched.status_code == 200
    assert "Ca đăng ký sáng" not in r_sched.json()["registration_mode"]["next_text"]

    # 3. Kiểm chứng tách rời hoàn toàn lịch hẹn chính và lịch hẹn Debug:
    # - Khi Debug đang tắt: /api/debug/reg-schedules bị từ chối (400)
    assert client.post("/api/debug/reg-schedules", json={"schedules": past_sched}).status_code == 400
    # - Khi Debug đang bật:
    #   + /api/registration-mode/schedules (lịch chính) VẪN từ chối ngày quá khứ (400)
    #   + /api/debug/reg-schedules (tab Debug) cho phép lưu ngày quá khứ + lịch giả lập theo đồng hồ Debug
    assert client.post(
        "/api/debug/toggle",
        json={"enabled": True, "date": "2026-12-15", "time": "07:55:00", "frozen": True},
    ).status_code == 200
    assert client.post("/api/registration-mode/schedules", json={"schedules": past_sched}).status_code == 400
    dbg_scheds = good_cfg["reg_schedules"] + past_sched
    r_dbg_sched = client.post("/api/debug/reg-schedules", json={"schedules": dbg_scheds})
    assert r_dbg_sched.status_code == 200
    assert len(r_dbg_sched.json()["state"]["debug_reg_schedules"]) == 2
    assert len(client.get("/api/settings").json()["settings"]["reg_schedules"]) == 1
    dash_before = client.get("/api/dashboard").json()
    assert dash_before["registration_mode"]["is_debug"] is True
    assert dash_before["registration_mode"]["active"] is False
    assert "15/12/2026" in dash_before["registration_mode"]["next_text"]

    assert client.post(
        "/api/debug/clock",
        json={"action": "set", "date": "2026-12-15", "time": "08:30:00", "frozen": True},
    ).status_code == 200
    dash_inside = client.get("/api/dashboard").json()
    assert dash_inside["registration_mode"]["active"] is True
    assert dash_inside["registration_mode"]["scheduled_active"] is True

    # Hết giờ hẹn -> OFF
    assert client.post(
        "/api/debug/clock",
        json={"action": "set", "date": "2026-12-15", "time": "09:00:00", "frozen": True},
    ).status_code == 200
    assert client.get("/api/dashboard").json()["registration_mode"]["active"] is False

    # 4. Kiểm chứng tách rời Thủ công Debug vs Thủ công Chính + tự tắt theo idle/max trên đồng hồ Debug
    # Bật Thủ công Chính trong lúc Debug bật -> không bật chế độ đang chạy của Debug
    assert client.post("/api/registration-mode/manual", json={"enabled": True}).status_code == 200
    assert client.get("/api/dashboard").json()["registration_mode"]["manual_active"] is False
    assert client.get("/api/settings").json()["reg_mode"]["manual_active"] is True
    assert client.post("/api/registration-mode/manual", json={"enabled": False}).status_code == 200
    assert client.get("/api/settings").json()["reg_mode"]["manual_active"] is False

    # Cấu hình & bật Thủ công giả lập Debug (max=10, idle=3) -> tự tắt theo đồng hồ ảo
    r_dbg_man = client.post(
        "/api/debug/reg-manual",
        json={"enabled": True, "max_minutes": 10, "idle_minutes": 3},
    )
    assert r_dbg_man.status_code == 200
    assert r_dbg_man.json()["registration_mode"]["manual_active"] is True
    assert r_dbg_man.json()["registration_mode"]["is_debug"] is True
    assert client.get("/api/settings").json()["reg_mode"]["manual_active"] is False

    t0 = datetime(2026, 12, 15, 9, 0, 0)
    runtime.attendance_logic.mark_registration_completed(t0 + timedelta(minutes=1))
    # Sau lượt đăng ký cuối 2 phút (tổng 3 phút) -> vẫn ON
    st_alive = runtime.attendance_logic.evaluate_registration_mode(t0 + timedelta(minutes=3))
    assert st_alive["manual_active"] is True
    # Sau lượt đăng ký cuối 3 phút (tổng 4 phút) -> tự tắt theo idle timeout
    st_idle_exp = runtime.attendance_logic.evaluate_registration_mode(t0 + timedelta(minutes=4))
    assert st_idle_exp["manual_active"] is False

    # Bật lại Thủ công Debug và kiểm chứng hết 10 phút tối đa (không có lượt đăng ký nào)
    runtime.attendance_logic.set_manual_registration_mode(True, now_dt=t0, scope="debug")
    assert runtime.attendance_logic.evaluate_registration_mode(t0 + timedelta(minutes=9))["manual_active"] is True
    assert runtime.attendance_logic.evaluate_registration_mode(t0 + timedelta(minutes=10))["manual_active"] is False

    # Đặt cả 2 giới hạn Debug = 0 -> không tự tắt theo thời gian (độc lập với Cấu hình Chính)
    assert client.post(
        "/api/debug/reg-manual",
        json={"enabled": True, "max_minutes": 0, "idle_minutes": 0},
    ).status_code == 200
    runtime.attendance_logic.mark_registration_completed(t0)
    assert runtime.attendance_logic.evaluate_registration_mode(t0 + timedelta(hours=5))["manual_active"] is True

    # Khi tắt Debug: cả lịch hẹn giả lập & Thủ công giả lập tự xóa/tắt, bản Chính vẫn giữ nguyên
    assert len(client.get("/api/debug/state").json()["debug_reg_schedules"]) == 2
    assert client.post("/api/debug/toggle", json={"enabled": False}).status_code == 200
    dbg_after = client.get("/api/debug/state").json()
    assert dbg_after["debug_reg_schedules"] == []
    assert dbg_after["debug_reg_manual"]["manual_active"] is False
    assert dbg_after["debug_reg_manual"]["manual_max_minutes"] == 30
    assert dbg_after["debug_reg_manual"]["manual_idle_minutes"] == 5
    # Ngoài chế độ Debug không cho gọi /api/debug/reg-manual
    assert client.post("/api/debug/reg-manual", json={"enabled": True}).status_code == 400
    remaining_scheds = client.get("/api/settings").json()["settings"]["reg_schedules"]
    assert len(remaining_scheds) == 1
    assert remaining_scheds[0]["date"] == "2026-12-15"


def test_profile_and_avatar_across_roles(test_env):
    import cv2

    client, runtime, _ = test_env

    # Chưa đăng nhập -> 401
    assert client.get("/api/profile").status_code == 401
    assert client.get("/api/admin/users").status_code == 401
    assert client.get("/api/admin/audit-logs").status_code == 401

    # Kỹ thuật viên (tech1) vẫn xem & sửa hồ sơ cá nhân, avatar, mật khẩu nhưng bị chặn quản trị user
    assert _login(client, "tech1", "Pass1234!").status_code == 200
    me = client.get("/api/me").json()
    assert me["permissions"]["can_profile"] is True
    assert me["permissions"]["can_manage_users"] is False
    assert me["permissions"]["can_assign_teachers"] is False

    prof = client.get("/api/profile").json()["profile"]
    assert prof["class_scope"] == "Không truy cập"
    assert prof["can_edit_username"] is True
    assert prof["has_avatar"] is False
    assert client.get("/api/profile/avatar").status_code == 404

    # Đổi tên hiển thị & username
    r_upd = client.put("/api/profile", json={"full_name": "Kỹ thuật Mới", "username": "tech1_new"})
    assert r_upd.status_code == 200
    assert r_upd.json()["profile"]["username"] == "tech1_new"
    assert r_upd.json()["profile"]["full_name"] == "Kỹ thuật Mới"
    assert client.get("/api/me").json()["user"]["username"] == "tech1_new"

    # Upload avatar PNG -> mã hóa .enc và trả về JPEG hợp lệ
    img_bgr = np.zeros((120, 160, 3), dtype=np.uint8)
    img_bgr[:, :] = (40, 140, 220)
    ok_enc, raw_png = cv2.imencode(".png", img_bgr)
    assert ok_enc
    r_av = client.post("/api/profile/avatar", files={"file": ("avatar.png", raw_png.tobytes(), "image/png")})
    assert r_av.status_code == 200
    assert r_av.json()["profile"]["has_avatar"] is True
    r_av_get = client.get("/api/profile/avatar")
    assert r_av_get.status_code == 200
    assert r_av_get.headers["content-type"].startswith("image/jpeg")

    # Chụp từ camera live buffer -> cắt vuông 90x90
    qimg = QImage(160, 90, QImage.Format.Format_RGB888)
    qimg.fill(0x2266AA)
    runtime._on_frame_ready(qimg, "IN")
    r_cam_av = client.post("/api/profile/avatar/webcam")
    assert r_cam_av.status_code == 200
    cam_jpg = client.get("/api/profile/avatar").content
    decoded = cv2.imdecode(np.frombuffer(cam_jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None and decoded.shape[0] == decoded.shape[1] == 90

    # Xóa ảnh đại diện
    r_del_av = client.delete("/api/profile/avatar")
    assert r_del_av.status_code == 200
    assert r_del_av.json()["profile"]["has_avatar"] is False
    assert client.get("/api/profile/avatar").status_code == 404

    # Đổi mật khẩu cá nhân
    assert client.post(
        "/api/profile/password",
        json={"old_password": "Pass1234!", "new_password": "123", "confirm_password": "123"},
    ).status_code == 400
    assert client.post(
        "/api/profile/password",
        json={"old_password": "WrongPwd", "new_password": "NewPass123!", "confirm_password": "NewPass123!"},
    ).status_code == 400
    assert client.post(
        "/api/profile/password",
        json={"old_password": "Pass1234!", "new_password": "NewPass123!", "confirm_password": "NewPass123!"},
    ).status_code == 200

    # Kỹ thuật viên & Giáo viên bị chặn danh sách user và audit log
    assert client.get("/api/admin/users").status_code == 403
    assert client.get("/api/admin/audit-logs").status_code == 403

    client.post("/api/logout")
    assert _login(client, "tech1_new", "NewPass123!").status_code == 200

    # Tài khoản admin gốc không cho đổi tên đăng nhập
    client.post("/api/logout")
    assert _login(client, "admin", "admin123").status_code == 200
    admin_prof = client.get("/api/profile").json()["profile"]
    assert admin_prof["can_edit_username"] is False
    assert admin_prof["class_scope"] == "Toàn quyền hệ thống"
    assert client.put("/api/profile", json={"full_name": "Admin Root", "username": "other_root"}).status_code == 400


def test_admin_user_management_and_rbac(test_env):
    client, runtime, _ = test_env
    gv = runtime.db.get_admin_user_by_username("gv1")
    mgr = runtime.db.get_admin_user_by_username("mgr1")
    assert gv is not None and mgr is not None

    # 1. Giáo vụ (manager): xem được bảng giáo viên và phân công lớp, nhưng bị chặn tạo/xóa user & audit log
    assert _login(client, "mgr1", "Pass1234!").status_code == 200
    res_mgr_users = client.get("/api/admin/users")
    assert res_mgr_users.status_code == 200
    assert res_mgr_users.json()["users"] == []
    assert any(t["username"] == "gv1" for t in res_mgr_users.json()["teachers"])

    res_assign = client.put(
        f"/api/admin/users/{gv['id']}/classes",
        json={"class_names": ["D22CQCN01", "D22CQCN02", "KHONG_TON_TAI"]},
    )
    assert res_assign.status_code == 200
    assert res_assign.json()["classes"] == ["D22CQCN01", "D22CQCN02"]

    assert client.post(
        "/api/admin/users",
        json={"username": "gv2", "full_name": "GV Hai", "password": "Pass1234!", "role": "teacher"},
    ).status_code == 403
    assert client.get("/api/admin/audit-logs").status_code == 403
    assert client.delete(f"/api/admin/users/{gv['id']}").status_code == 403

    # 2. Quản trị viên cấp cao (admin): toàn quyền CRUD tài khoản, khóa/mở, reset mật khẩu, audit logs
    client.post("/api/logout")
    assert _login(client, "admin", "admin123").status_code == 200

    assert client.post(
        "/api/admin/users",
        json={"username": "gv2", "full_name": "Giáo viên Hai", "password": "Pass1234!", "role": "teacher"},
    ).status_code == 200
    gv2 = runtime.db.get_admin_user_by_username("gv2")
    assert gv2 is not None

    # Chỉ cho phân công lớp đối với tài khoản teacher
    assert client.put(f"/api/admin/users/{mgr['id']}/classes", json={"class_names": ["D22CQCN01"]}).status_code == 400
    assert client.put(f"/api/admin/users/{gv2['id']}/classes", json={"class_names": ["D22CQCN02"]}).status_code == 200

    # Đổi tên đăng nhập & bảo vệ admin gốc
    assert client.put(f"/api/admin/users/{gv2['id']}/username", json={"username": "gv2_renamed"}).status_code == 200
    admin_row = runtime.db.get_admin_user_by_username("admin")
    assert client.put(f"/api/admin/users/{admin_row['id']}/username", json={"username": "admin_x"}).status_code == 400

    # Khóa / Mở khóa tài khoản (chặn tự khóa & chặn khóa admin gốc)
    assert client.post(f"/api/admin/users/{admin_row['id']}/toggle-active").status_code == 400
    r_lock = client.post(f"/api/admin/users/{gv2['id']}/toggle-active")
    assert r_lock.status_code == 200
    listed = client.get("/api/admin/users").json()["users"]
    gv2_item = next(u for u in listed if u["id"] == gv2["id"])
    assert gv2_item["is_active"] is False
    assert gv2_item["status_text"] == "Đã khóa"

    r_unlock = client.post(f"/api/admin/users/{gv2['id']}/toggle-active")
    assert r_unlock.status_code == 200
    listed2 = client.get("/api/admin/users").json()["users"]
    assert next(u for u in listed2 if u["id"] == gv2["id"])["is_active"] is True

    # Đặt lại mật khẩu cho gv2_renamed & Xóa tài khoản
    assert client.post(f"/api/admin/users/{gv2['id']}/reset-password", json={"new_password": "Reset999!"}).status_code == 200
    assert client.delete(f"/api/admin/users/{gv2['id']}").status_code == 200
    assert runtime.db.get_admin_user_by_id(gv2["id"]) is None
    assert client.delete(f"/api/admin/users/{admin_row['id']}").status_code == 400

    # Nhật ký kiểm toán có nhãn tiếng Việt
    logs_res = client.get("/api/admin/audit-logs?limit=50")
    assert logs_res.status_code == 200
    logs = logs_res.json()["logs"]
    action_labels = {l["action_label"] for l in logs}
    assert "Tạo tài khoản" in action_labels
    assert "Phân công lớp giảng dạy" in action_labels
    assert "Xóa tài khoản" in action_labels

    # Kiểm thử chọn nhiều tài khoản (batch khóa/mở khóa và batch xóa)
    assert client.post(
        "/api/admin/users",
        json={"username": "gv_b1", "full_name": "GV Batch 1", "password": "Pass1234!", "role": "teacher"},
    ).status_code == 200
    assert client.post(
        "/api/admin/users",
        json={"username": "gv_b2", "full_name": "GV Batch 2", "password": "Pass1234!", "role": "teacher"},
    ).status_code == 200
    b1 = runtime.db.get_admin_user_by_username("gv_b1")
    b2 = runtime.db.get_admin_user_by_username("gv_b2")
    assert b1 is not None and b2 is not None

    # Batch toggle kèm ID admin gốc -> khóa được 2 tài khoản thường, bỏ qua admin gốc
    r_btog = client.post("/api/admin/users/batch-toggle-active", json={"ids": [admin_row["id"], b1["id"], b2["id"]]})
    assert r_btog.status_code == 200
    assert r_btog.json()["updated"] == 2
    assert len(r_btog.json()["skipped"]) == 1
    assert runtime.db.get_admin_user_by_id(b1["id"])["is_active"] == 0
    assert runtime.db.get_admin_user_by_id(b2["id"])["is_active"] == 0
    assert runtime.db.get_admin_user_by_id(admin_row["id"])["is_active"] == 1

    # Batch toggle lại -> mở khóa 2 tài khoản
    r_btog2 = client.post("/api/admin/users/batch-toggle-active", json={"ids": [b1["id"], b2["id"]]})
    assert r_btog2.status_code == 200
    assert r_btog2.json()["updated"] == 2
    assert runtime.db.get_admin_user_by_id(b1["id"])["is_active"] == 1

    # Batch delete kèm ID admin gốc -> xóa 2 tài khoản thường, bỏ qua admin gốc
    r_bdel = client.post("/api/admin/users/batch-delete", json={"ids": [admin_row["id"], b1["id"], b2["id"]]})
    assert r_bdel.status_code == 200
    assert r_bdel.json()["deleted"] == 2
    assert len(r_bdel.json()["skipped"]) == 1
    assert runtime.db.get_admin_user_by_id(b1["id"]) is None
    assert runtime.db.get_admin_user_by_id(b2["id"]) is None
    assert runtime.db.get_admin_user_by_id(admin_row["id"]) is not None

    # Chọn mỗi admin gốc -> 400
    assert client.post("/api/admin/users/batch-delete", json={"ids": [admin_row["id"]]}).status_code == 400


def test_students_batch_update_and_reports_absent_delete_parity(test_env):
    client, runtime, _ = test_env
    today = date.today().isoformat()

    # Thêm SV003 lớp D22CQCN01 chưa điểm danh & SV004 lớp D22CQCN02 chưa điểm danh
    emb = np.ones(512, dtype=np.float32)
    emb /= np.linalg.norm(emb)
    sid3 = runtime.db.add_student("SV003", "Lê Văn Cường", "D22CQCN01", emb)
    sid4 = runtime.db.add_student("SV004", "Phạm Thị Dung", "D22CQCN02", emb)

    # 1. Technician bị chặn cả 3 API mới
    assert _login(client, "tech1", "Pass1234!").status_code == 200
    assert client.put("/api/students/batch", json={"students": []}).status_code == 403
    assert client.post("/api/reports/mark-absent", json={"date": today}).status_code == 403
    assert client.post("/api/reports/delete-by-date", json={"date": today}).status_code == 403

    # 2. Teacher bị chặn batch update SV, nhưng chốt vắng & xóa theo ngày chỉ trong lớp phụ trách (D22CQCN01)
    assert _login(client, "gv1", "Pass1234!").status_code == 200
    assert client.put("/api/students/batch", json={"students": []}).status_code == 403

    r_abs_t = client.post("/api/reports/mark-absent", json={"date": today})
    assert r_abs_t.status_code == 200
    logs_after_t = runtime.db.get_attendance_logs(today)
    codes_absent = {l["student_code"]: l["status"] for l in logs_after_t}
    assert codes_absent.get("SV003") == "VANG"
    assert "SV004" not in codes_absent

    r_del_t = client.post("/api/reports/delete-by-date", json={"date": today})
    assert r_del_t.status_code == 200
    # Chỉ xóa D22CQCN01 (SV001 + SV003 = 2), giữ nguyên SV002 ở D22CQCN02
    remaining = runtime.db.get_attendance_logs(today)
    assert len(remaining) == 1
    assert remaining[0]["student_code"] == "SV002"

    # 3. Manager & Admin: xem classes_detail, sửa hàng loạt SV (kể cả hoán đổi MSSV), chốt vắng & xóa toàn ngày
    assert _login(client, "mgr1", "Pass1234!").status_code == 200
    stu_payload = client.get("/api/students").json()
    assert any(c["name"] == "D22CQCN01" and c["student_count"] == 2 for c in stu_payload["classes_detail"])

    # Từ chối lớp không tồn tại hoặc trùng MSSV
    assert client.put(
        "/api/students/batch",
        json={"students": [{"id": sid3, "student_code": "SV003", "full_name": "Lê Văn Cường", "class_name": "NOPE"}]},
    ).status_code == 400
    assert client.put(
        "/api/students/batch",
        json={"students": [{"id": sid3, "student_code": "SV004", "full_name": "Trùng", "class_name": "D22CQCN01"}]},
    ).status_code == 400

    # Hoán đổi MSSV & đổi tên cùng lúc thành công
    r_swap = client.put(
        "/api/students/batch",
        json={
            "students": [
                {"id": sid3, "student_code": "SV004", "full_name": "Cường Swap", "class_name": "D22CQCN02"},
                {"id": sid4, "student_code": "SV003", "full_name": "Dung Swap", "class_name": "D22CQCN01"},
            ]
        },
    )
    assert r_swap.status_code == 200
    assert r_swap.json()["updated"] == 2
    assert runtime.db.get_student_by_code("SV004")["full_name"] == "Cường Swap"
    assert runtime.db.get_student_by_code("SV003")["full_name"] == "Dung Swap"

    # Chốt vắng toàn bộ & xóa theo ngày cho tất cả các lớp
    assert client.post("/api/reports/mark-absent", json={"date": today, "session_id": 1}).status_code == 200
    assert len(runtime.db.get_attendance_logs(today)) == 4
    r_del_all = client.post("/api/reports/delete-by-date", json={"date": today})
    assert r_del_all.status_code == 200
    assert r_del_all.json()["deleted"] == 4
    assert runtime.db.get_attendance_logs(today) == []


def test_session_cookie_and_tab_close_auto_logout(test_env):
    import time

    client, _, _ = test_env

    # 1. Cookie đăng nhập là session cookie (không chứa Max-Age / Expires)
    res_login = _login(client, "admin", "admin123")
    assert res_login.status_code == 200
    set_cookie = res_login.headers.get("set-cookie", "").lower()
    assert "smartclassroom_session=" in set_cookie
    assert "max-age=" not in set_cookie
    assert "expires=" not in set_cookie
    old_cookie = client.cookies.get("smartclassroom_session")

    # 2. Giả lập F5 / reload (pagehide gửi /api/session/closing, ngay sau đó trình duyệt tải GET /)
    client.app.state.session_close_grace_sec = 0.4
    assert client.post("/api/session/closing").status_code == 200
    res_reload = client.get("/", follow_redirects=False)
    assert res_reload.status_code == 200
    time.sleep(0.45)
    # Do GET / đã hủy hẹn giờ đóng -> phiên vẫn còn hiệu lực
    assert client.get("/api/me").status_code == 200

    # 3. Đóng tab thực sự (pagehide gửi /api/session/closing và KHÔNG có tải lại trang)
    client.app.state.session_close_grace_sec = 0.05
    assert client.post("/api/session/closing").status_code == 200
    time.sleep(0.1)
    assert client.get("/api/dashboard").status_code == 401
    res_after_close = client.get("/", follow_redirects=False)
    assert res_after_close.status_code == 302
    assert res_after_close.headers["location"] == "/login"

    # 4. Đăng xuất chủ động thu hồi sid ngay cả khi phát lại cookie cũ
    assert _login(client, "admin", "admin123").status_code == 200
    saved_cookie = client.cookies.get("smartclassroom_session")
    assert saved_cookie and saved_cookie != old_cookie
    assert client.post("/api/logout").status_code == 200
    client.cookies.set("smartclassroom_session", saved_cookie)
    assert client.get("/api/dashboard").status_code == 401
