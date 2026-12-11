"""Kiểm thử tự động Bước 2: Tích hợp ESP32 (Mock HTTP Server), Webapp LAN & MainWindow PyQt6."""
from __future__ import annotations

import base64
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs

import numpy as np
import pytest
import requests
from fastapi.testclient import TestClient

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from db import DatabaseManager
from esp32_bridge import Esp32Bridge
from webapp_standalone.runtime import WebappRuntime
from webapp_standalone.server import create_app


class MockEsp32State:
    """Mô phỏng trạng thái phần cứng & logic bảo vệ bên trong SmartClassroom_ESP32.ino."""

    def __init__(self, user: str = "admin", password: str = "admin123"):
        self.user = user
        self.password = password
        self.lock = threading.RLock()
        self.temp = 29.5
        self.hum = 62.0
        self.lux = 180.0
        self.valid = True
        self.auto = True
        self.n = 0
        self.wait = 300
        self.lon = 300.0
        self.loff = 400.0
        self.fon = 26.0
        self.foff = 25.0
        self.con = 30.0
        self.coff = 27.0
        self.r = [False, False, False]
        self.beeps: list[tuple[int, int]] = []
        self.headcounts: list[int] = []

    def to_json(self) -> dict:
        with self.lock:
            return {
                "temp": self.temp,
                "hum": self.hum,
                "lux": self.lux,
                "valid": self.valid,
                "auto": self.auto,
                "n": self.n,
                "wait": self.wait,
                "lon": self.lon,
                "loff": self.loff,
                "fon": self.fon,
                "foff": self.foff,
                "con": self.con,
                "coff": self.coff,
                "r": [1 if x else 0 for x in self.r],
                "sta_connected": True,
                "ip": "127.0.0.1",
                "mdns": "smartclassroom",
            }


def _start_mock_esp32_server(user: str = "admin", password: str = "admin123"):
    state = MockEsp32State(user=user, password=password)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _check_auth(self) -> bool:
            header = self.headers.get("Authorization", "")
            expected = "Basic " + base64.b64encode(f"{state.user}:{state.password}".encode()).decode()
            if header != expected:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="SmartClassroom"')
                self.end_headers()
                return False
            return True

        def _read_form(self) -> dict[str, str]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else ""
            parsed = parse_qs(raw, keep_blank_values=True)
            return {k: v[0] for k, v in parsed.items() if v}

        def do_GET(self):
            if not self._check_auth():
                return
            if self.path == "/state":
                body = json.dumps(state.to_json()).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            if not self._check_auth():
                return
            form = self._read_form()
            with state.lock:
                if self.path == "/headcount":
                    n_val = int(form.get("n", "0"))
                    state.n = n_val
                    state.headcounts.append(n_val)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": True, "n": state.n}).encode("utf-8"))
                    return

                if self.path == "/mode":
                    state.auto = form.get("auto", "1") == "1"
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"OK")
                    return

                if self.path == "/relay":
                    idx = int(form.get("i", "-1"))
                    on = form.get("on", "0") == "1"
                    if idx not in (0, 1, 2):
                        self.send_response(400)
                        self.end_headers()
                        self.wfile.write(b"Thiet bi khong hop le")
                        return
                    state.r[idx] = on
                    state.auto = False
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"OK")
                    return

                if self.path == "/config":
                    lon = float(form["lon"])
                    loff = float(form["loff"])
                    fon = float(form["fon"])
                    foff = float(form["foff"])
                    con = float(form["con"])
                    coff = float(form["coff"])
                    wait = int(form["wait"])
                    if lon < 0 or loff <= lon or foff < 10 or fon <= foff or coff < fon or con <= coff or con > 45:
                        self.send_response(400)
                        self.end_headers()
                        self.wfile.write(b"Nguong khong hop le")
                        return
                    state.lon, state.loff = lon, loff
                    state.fon, state.foff = fon, foff
                    state.con, state.coff = con, coff
                    state.wait = wait
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"OK")
                    return

                if self.path == "/beep":
                    ms = int(form.get("ms", "100"))
                    times = int(form.get("times", "1"))
                    state.beeps.append((ms, times))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"OK")
                    return

                if self.path == "/wifi":
                    ssid = form.get("ssid", "").strip()
                    if not ssid:
                        self.send_response(400)
                        self.end_headers()
                        self.wfile.write(b"SSID trong")
                        return
                    state.wifi_updates = getattr(state, "wifi_updates", [])
                    state.wifi_updates.append((ssid, form.get("pass", "")))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"OK")
                    return

            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, state, f"http://127.0.0.1:{port}"


def _find_free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_esp32_bridge_poll_headcount_buzzer_and_relays(tmp_path, qapp):
    srv, state, url = _start_mock_esp32_server()
    db = DatabaseManager(db_path=str(tmp_path / "esp32_bridge.db"))
    db.set_setting("esp32_enabled", "1")
    db.set_setting("esp32_host", url)
    db.set_setting("esp32_user", "admin")
    db.set_setting("esp32_pass", "admin123")

    bridge = Esp32Bridge(db, auto_start=True, poll_interval=0.4)
    try:
        assert bridge.poll_once() is True
        st = bridge.get_state()
        assert st["connected"] is True
        assert st["temp"] == 29.5
        assert st["hum"] == 62.0
        assert st["lux"] == 180.0
        assert st["auto"] is True

        # Kiểm tra đồng bộ sĩ số AI bất đồng bộ
        bridge.set_headcount(14)
        deadline = time.time() + 2.5
        while state.n != 14 and time.time() < deadline:
            time.sleep(0.05)
        assert state.n == 14

        # Kiểm tra Buzzer theo cấu hình bật/tắt
        bridge.trigger_attendance_beep()
        bridge.trigger_stranger_beep()
        deadline = time.time() + 2.5
        while len(state.beeps) < 2 and time.time() < deadline:
            time.sleep(0.05)
        assert (100, 1) in state.beeps
        assert (120, 3) in state.beeps

        before_len = len(state.beeps)
        bridge.set_buzzer_preferences(False, False)
        bridge.trigger_attendance_beep()
        bridge.trigger_stranger_beep()
        time.sleep(0.25)
        assert len(state.beeps) == before_len

        # Kiểm tra chế độ Thủ công bật/tắt máy lạnh tức thì (không bị khóa bảo vệ)
        ok, _ = bridge.set_mode(False)
        assert ok is True
        ok, _ = bridge.set_relay(2, True)
        assert ok is True
        ok, _ = bridge.set_relay(2, False)
        assert ok is True
        ok_reopen, _ = bridge.set_relay(2, True)
        assert ok_reopen is True
        assert bridge.get_state()["r"][2] is True

        # Kiểm tra test_connection sai mật khẩu
        ok_bad, msg_bad, _ = bridge.test_connection(host=url, user="admin", password="wrong")
        assert ok_bad is False
        assert "mật khẩu" in msg_bad.lower()

        # Kiểm tra save_wifi truyền host trực tiếp (như 192.168.4.1) & thông báo lỗi phân giải tên miền dễ hiểu
        ok_w_host, _ = bridge.save_wifi("OverrideWifi", "Pass123", host=url, user="admin", password_http="admin123")
        assert ok_w_host is True
        assert ("OverrideWifi", "Pass123") in getattr(state, "wifi_updates", [])

        ok_dns, msg_dns = bridge.save_wifi("OverrideWifi", "Pass123", host="nonexistent-esp32-host.invalid")
        assert ok_dns is False
        assert "Không tìm thấy ESP32" in msg_dns
        assert "HTTPConnectionPool" not in msg_dns
        assert "urllib3" not in msg_dns
    finally:
        bridge.stop()
        srv.shutdown()
        srv.server_close()

    # Kiểm tra mất kết nối ESP32 không văng exception
    assert bridge.poll_once() is False
    assert bridge.get_state()["connected"] is False


def test_webapp_esp32_debug_gating_settings_and_auto_fallback(tmp_path, qapp):
    srv, state, url = _start_mock_esp32_server()
    db_path = str(tmp_path / "web_esp32.db")
    runtime = WebappRuntime(db_path=db_path, start_cameras=False, enable_esp32=True)
    try:
        runtime.db.set_setting("esp32_enabled", "1")
        runtime.db.set_setting("esp32_host", url)
        runtime.db.create_admin_user("tech1", "Kỹ thuật C", "Pass1234!", role="technician", actor_username="admin")
        runtime.db.create_admin_user("gv1", "Giáo viên B", "Pass1234!", role="teacher", actor_username="admin")
        runtime.esp32.reload_config()
        assert runtime.esp32.poll_once() is True

        app = create_app(runtime, session_secret="step2-secret")
        client = TestClient(app)

        # 1. Technician thấy card ESP32, được test kết nối, đổi Wi-Fi, cấu hình ngưỡng & Buzzer (không cần Debug), nhưng bị chặn 403 các API điều khiển/thử nghiệm Debug
        assert client.post("/api/login", json={"username": "tech1", "password": "Pass1234!"}).status_code == 200
        dash = client.get("/api/dashboard").json()
        assert dash["esp32"]["connected"] is True
        assert dash["esp32"]["temp"] == 29.5
        assert client.post("/api/settings/esp32-test", json={"host": url, "user": "admin", "password": "admin123"}).status_code == 200
        assert client.get("/api/esp32/state").status_code == 200
        assert client.post("/api/esp32/wifi", json={"ssid": "Lab_Tech", "password": "tech1234"}).status_code == 200
        assert ("Lab_Tech", "tech1234") in getattr(state, "wifi_updates", [])
        assert client.post("/api/esp32/thresholds", json={
            "lon": 240, "loff": 340, "fon": 27, "foff": 25, "con": 31, "coff": 28, "wait": 150,
        }).status_code == 200
        assert client.post("/api/esp32/buzzer", json={"beep_attendance": True, "beep_stranger": True}).status_code == 200
        assert client.post("/api/esp32/mode", json={"automatic": False}).status_code == 403
        assert client.post("/api/esp32/relay", json={"relay": 0, "on": True}).status_code == 403
        assert client.post("/api/esp32/beep", json={"ms": 150, "times": 1}).status_code == 403

        # 2. Teacher không được phép test/cấu hình Wi-Fi, ngưỡng hay điều khiển ESP32
        assert client.post("/api/login", json={"username": "gv1", "password": "Pass1234!"}).status_code == 200
        assert client.post("/api/settings/esp32-test", json={"host": url}).status_code == 403
        assert client.post("/api/esp32/wifi", json={"ssid": "Lab_GV", "password": "123"}).status_code == 403
        assert client.post("/api/esp32/thresholds", json={
            "lon": 250, "loff": 350, "fon": 27, "foff": 25, "con": 31, "coff": 28, "wait": 120,
        }).status_code == 403
        assert client.post("/api/esp32/buzzer", json={"beep_attendance": False, "beep_stranger": True}).status_code == 403
        assert client.post("/api/esp32/relay", json={"relay": 0, "on": True}).status_code == 403

        # 3. Super admin khi Debug ĐANG TẮT: đổi Wi-Fi, lưu ngưỡng & cấu hình Buzzer được (Tab Cấu hình), nhưng bị chặn 400 ở điều khiển thủ công/thử nghiệm
        assert client.post("/api/login", json={"username": "admin", "password": "admin123"}).status_code == 200
        assert client.post("/api/esp32/wifi", json={"ssid": "Lab_2.4G", "password": "secret123"}).status_code == 200
        assert ("Lab_2.4G", "secret123") in getattr(state, "wifi_updates", [])
        assert client.post("/api/esp32/thresholds", json={
            "lon": 250, "loff": 350, "fon": 27, "foff": 25, "con": 31, "coff": 28, "wait": 120,
        }).status_code == 200
        assert state.lon == 250.0 and state.wait == 120
        assert client.post("/api/esp32/thresholds", json={
            "lon": 500, "loff": 350, "fon": 27, "foff": 25, "con": 31, "coff": 28, "wait": 120,
        }).status_code == 400
        assert client.post("/api/esp32/buzzer", json={"beep_attendance": False, "beep_stranger": True}).status_code == 200
        assert client.post("/api/esp32/mode", json={"automatic": False}).status_code == 400
        assert client.post("/api/esp32/relay", json={"relay": 0, "on": True}).status_code == 400
        assert client.post("/api/esp32/beep", json={"ms": 150, "times": 2}).status_code == 400

        # 4. Bật Debug -> Super admin điều khiển được chế độ/thiết bị/kêu thử Buzzer
        assert client.post("/api/debug/toggle", json={"enabled": True}).status_code == 200
        assert client.post("/api/esp32/mode", json={"automatic": False}).status_code == 200
        assert state.auto is False
        assert client.post("/api/esp32/relay", json={"relay": 0, "on": True}).status_code == 200
        assert state.r[0] is True
        assert client.post("/api/esp32/beep", json={"ms": 150, "times": 2}).status_code == 200
        assert (150, 2) in state.beeps

        # 5. Tắt Debug -> ESP32 tự động quay về Tự động, nhưng giữ nguyên ngưỡng & cấu hình buzzer
        assert client.post("/api/debug/toggle", json={"enabled": False}).status_code == 200
        assert state.auto is True
        assert state.lon == 250.0
        assert runtime.db.get_setting("esp32_beep_attendance") == "0"
        assert runtime.db.get_setting("esp32_beep_stranger") == "1"
    finally:
        runtime.shutdown()
        srv.shutdown()
        srv.server_close()


def test_desktop_mainwindow_esp32_web_integration(tmp_path, qapp, monkeypatch):
    srv, state, url = _start_mock_esp32_server()
    web_port = _find_free_port()
    db_file = str(tmp_path / "desktop_step2.db")

    # Chuẩn bị DB trước để MainWindow khởi chạy trỏ đúng MockESP32 + cổng web rảnh
    seed_db = DatabaseManager(db_path=db_file)
    seed_db.set_setting("esp32_enabled", "1")
    seed_db.set_setting("esp32_host", url)
    seed_db.set_setting("web_enabled", "1")
    seed_db.set_setting("web_port", str(web_port))
    emb = np.ones(512, dtype=np.float32)
    emb /= np.linalg.norm(emb)
    seed_db.add_class("D22TEST")
    sid = seed_db.add_student("SV999", "Lê Kiểm Thử", "D22TEST", emb)

    import app as desktop_app

    class FakeWorker(MagicMock):
        def __init__(self, *args, **kwargs):
            super().__init__()
            self.camera_source = args[0] if args else None
            self.current_fps = 15.0
            self.current_infer_ms = 8.0
            self.running = True
            self.frame_ready = MagicMock()
            self.student_detected = MagicMock()
            self.stranger_detected = MagicMock()
            self.no_face_detected = MagicMock()
            self.count_updated = MagicMock()

        def set_source(self, src):
            self.camera_source = src

        def isRunning(self):
            return False

        def start(self):
            return None

        def stop(self):
            self.running = False

    monkeypatch.setattr(desktop_app, "DatabaseManager", lambda *a, **kw: DatabaseManager(db_path=db_file))
    monkeypatch.setattr(desktop_app, "FaceEngine", lambda *a, **kw: MagicMock())
    monkeypatch.setattr(desktop_app, "CameraWorker", FakeWorker)
    monkeypatch.setattr(desktop_app, "PersonCountWorker", FakeWorker)

    win = desktop_app.MainWindow(enable_web_server=True, enable_esp32=True)
    try:
        assert win.web_server is not None and win.web_server.is_running
        assert win.esp32.poll_once() is True
        win._on_esp32_state_updated(win.esp32.get_state())
        assert "29.5" in win.lbl_esp_temp.text()
        assert "180" in win.lbl_esp_lux.text()

        # AI headcount -> MockESP32 & Webapp telemetry
        win._on_headcount_updated(7, "+1", {"count": 7})
        deadline = time.time() + 2.5
        while state.n != 7 and time.time() < deadline:
            time.sleep(0.05)
        assert state.n == 7
        assert win.web_runtime.get_telemetry()["headcount"] == 7

        # Giả lập người lạ -> Buzzer (120, 3) + cập nhật Webapp alert (sau 10 frame liên tiếp)
        for _ in range(10):
            win.on_stranger_detected("IN")
        deadline = time.time() + 2.5
        while (120, 3) not in state.beeps and time.time() < deadline:
            time.sleep(0.05)
        assert (120, 3) in state.beeps
        assert len(win.web_runtime.get_telemetry()["alerts"]) >= 1

        # Webapp nhúng phục vụ qua HTTP thật sự trên localhost
        r_login = requests.post(
            f"http://127.0.0.1:{web_port}/api/login",
            json={"username": "admin", "password": "admin123"},
            timeout=3.0,
        )
        assert r_login.status_code == 200
        sess = requests.Session()
        sess.cookies.update(r_login.cookies)
        r_dash = sess.get(f"http://127.0.0.1:{web_port}/api/dashboard", timeout=3.0)
        assert r_dash.status_code == 200
        assert r_dash.json()["headcount"] == 7
        assert r_dash.json()["esp32"]["connected"] is True

        # Chọn nguồn Camera IP & Tệp video từ Webapp -> đồng bộ xuống app gốc (DB + MainWindow.restart_cameras)
        r_cfg = sess.get(f"http://127.0.0.1:{web_port}/api/settings", timeout=3.0).json()
        new_cfg = dict(r_cfg["settings"])
        new_cfg["camera_in"] = "rtsp://192.168.1.99:554/stream1"
        new_cfg["camera_out"] = "C:/videos/test_room.mp4"
        r_save = sess.post(
            f"http://127.0.0.1:{web_port}/api/settings",
            json={"sessions": r_cfg["sessions"], "settings": new_cfg},
            timeout=3.0,
        )
        assert r_save.status_code == 200
        deadline = time.time() + 2.5
        while win.worker_in.camera_source != "rtsp://192.168.1.99:554/stream1" and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
        assert win.db.get_setting("camera_in") == "rtsp://192.168.1.99:554/stream1"
        assert win.db.get_setting("camera_out") == "C:/videos/test_room.mp4"
        assert win.worker_in.camera_source == "rtsp://192.168.1.99:554/stream1"
        assert win.worker_out.camera_source == "C:/videos/test_room.mp4"

        # Kiểm tra Debug giả lập + đóng cửa sổ tự dừng web_server & esp32
        win.debug_mgr.enable()
        stu = win.db.get_student_by_code("SV999")
        assert stu is not None
        win.debug_mgr.disable()
        assert state.auto is True
    finally:
        win.close()
        srv.shutdown()
        srv.server_close()


def test_full_bidirectional_sync_desktop_webapp_esp32(tmp_path, qapp, monkeypatch):
    srv, state, url = _start_mock_esp32_server()
    web_port = _find_free_port()
    db_file = str(tmp_path / "sync_all.db")

    seed_db = DatabaseManager(db_path=db_file)
    seed_db.set_setting("esp32_enabled", "1")
    seed_db.set_setting("esp32_host", url)
    seed_db.set_setting("web_enabled", "1")
    seed_db.set_setting("web_port", str(web_port))
    seed_db.create_admin_user("gv_sync", "Giáo viên Sync", "Pass1234!", role="teacher", actor_username="admin")
    seed_db.add_class("D22SYNC")
    emb = np.ones(512, dtype=np.float32)
    emb /= np.linalg.norm(emb)
    sid_real = seed_db.add_student("SV888", "Trần Đồng Bộ", "D22SYNC", emb)

    import app as desktop_app

    class FakeWorker(MagicMock):
        def __init__(self, *args, **kwargs):
            super().__init__()
            self.camera_source = args[0] if args else None
            self.current_fps = 12.0
            self.current_infer_ms = 7.0
            self.running = True
            self.frame_ready = MagicMock()
            self.student_detected = MagicMock()
            self.stranger_detected = MagicMock()
            self.no_face_detected = MagicMock()
            self.count_updated = MagicMock()

        def set_source(self, src):
            self.camera_source = src

        def isRunning(self):
            return False

        def start(self):
            return None

        def stop(self):
            self.running = False

    monkeypatch.setattr(desktop_app, "DatabaseManager", lambda *a, **kw: DatabaseManager(db_path=db_file))
    monkeypatch.setattr(desktop_app, "FaceEngine", lambda *a, **kw: MagicMock())
    monkeypatch.setattr(desktop_app, "CameraWorker", FakeWorker)
    monkeypatch.setattr(desktop_app, "PersonCountWorker", FakeWorker)

    win = desktop_app.MainWindow(enable_web_server=True, enable_esp32=True)
    admin_dlg = None
    try:
        # 1. Đồng bộ số lần đăng nhập sai & khóa tạm thời giữa app gốc và Webapp
        for _ in range(3):
            ok_d, _, _ = win.db.authenticate_admin("gv_sync", "WrongPass!")
            assert ok_d is False
        r_wrong1 = requests.post(
            f"http://127.0.0.1:{web_port}/api/login",
            json={"username": "gv_sync", "password": "WrongPass!"},
            timeout=3.0,
        )
        assert r_wrong1.status_code == 401
        r_wrong2 = requests.post(
            f"http://127.0.0.1:{web_port}/api/login",
            json={"username": "gv_sync", "password": "WrongPass!"},
            timeout=3.0,
        )
        assert r_wrong2.status_code == 423
        ok_after, _, info_after = win.db.authenticate_admin("gv_sync", "Pass1234!")
        assert ok_after is False and isinstance(info_after, dict) and "locked_until" in info_after

        # Đăng nhập admin hợp lệ trên Webapp
        r_adm = requests.post(
            f"http://127.0.0.1:{web_port}/api/login",
            json={"username": "admin", "password": "admin123"},
            timeout=3.0,
        )
        assert r_adm.status_code == 200
        sess = requests.Session()
        sess.cookies.update(r_adm.cookies)

        # 2. Mở AdminDialog trên app gốc -> lưu camera nguồn mới từ Webapp -> kiểm tra AdminDialog & Worker cập nhật ngay
        admin_dlg = desktop_app.AdminDialog(
            win.db,
            win.reload_student_cache,
            win.restart_cameras,
            debug_mgr=win.debug_mgr,
            attendance_logic=win.attendance_logic,
            parent=win,
        )
        win.admin_dlg = admin_dlg
        admin_dlg.show()
        qapp.processEvents()

        r_cfg = sess.get(f"http://127.0.0.1:{web_port}/api/settings", timeout=3.0).json()
        assert r_cfg["settings"]["web_host"] == "webapp-smartclassroom.local"
        bad_wh_cfg = dict(r_cfg["settings"], web_host="webapp.smartclassroom.local")
        assert sess.post(
            f"http://127.0.0.1:{web_port}/api/settings",
            json={"sessions": r_cfg["sessions"], "settings": bad_wh_cfg},
            timeout=3.0,
        ).status_code == 400

        new_cfg = dict(
            r_cfg["settings"],
            camera_in="rtsp://10.0.0.15:554/door",
            camera_out="D:/clips/room.mp4",
            web_host="myroom-web",
        )
        assert sess.post(
            f"http://127.0.0.1:{web_port}/api/settings",
            json={"sessions": r_cfg["sessions"], "settings": new_cfg},
            timeout=3.0,
        ).status_code == 200

        deadline = time.time() + 4.0
        while (
            win.worker_in.camera_source != "rtsp://10.0.0.15:554/door"
            or getattr(win.web_server, "mdns_host", "") != "myroom-web.local"
            or not win.web_server.is_running
        ) and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
        assert win.worker_in.camera_source == "rtsp://10.0.0.15:554/door"
        assert win.worker_out.camera_source == "D:/clips/room.mp4"
        assert win.db.get_setting("web_host") == "myroom-web.local"
        assert win.web_server.mdns_host == "myroom-web.local"
        assert admin_dlg.combo_cam_in_type.currentData() == "ip"
        assert admin_dlg.txt_cam_in_url.text() == "rtsp://10.0.0.15:554/door"
        assert admin_dlg.combo_cam_out_type.currentData() == "file"
        assert admin_dlg.txt_cam_out_file.text() == "D:/clips/room.mp4"
        assert admin_dlg.txt_web_host.text() == "myroom-web.local"

        # 3. Đồng bộ Sửa SV + Xóa điểm danh giữa App gốc <-> Webapp
        today = time.strftime("%Y-%m-%d")
        win.db.record_check_in(sid_real, "07:20:00", "DUNG_GIO", today_str=today, session_id=1)
        assert sess.put(
            f"http://127.0.0.1:{web_port}/api/students/{sid_real}",
            json={"student_code": "SV888", "full_name": "Trần Đồng Bộ Mới", "class_name": "D22SYNC"},
            timeout=3.0,
        ).status_code == 200
        deadline = time.time() + 2.5
        while not any(
            s["full_name"] == "Trần Đồng Bộ Mới" for s in win.get_student_cache().values()
        ) and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
        assert any(s["full_name"] == "Trần Đồng Bộ Mới" for s in win.get_student_cache().values())
        logs = sess.get(f"http://127.0.0.1:{web_port}/api/reports?date={today}", timeout=3.0).json()["logs"]
        assert len(logs) == 1
        assert sess.post(
            f"http://127.0.0.1:{web_port}/api/reports/batch-delete",
            json={"ids": [logs[0]["id"]]},
            timeout=3.0,
        ).status_code == 200
        assert win.db.get_attendance_logs(today) == []

        # 4. Đồng bộ Bật Debug + Tạo SV ảo + Giả lập quét + Đổi ngưỡng ESP32 + Tắt Debug tự trả Auto
        assert sess.post(
            f"http://127.0.0.1:{web_port}/api/debug/toggle",
            json={"enabled": True, "date": "2099-02-01", "time": "07:25:00", "frozen": True},
            timeout=3.0,
        ).status_code == 200
        deadline = time.time() + 2.5
        while not win.debug_mgr.is_active and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
        assert win.debug_mgr.is_active is True

        r_mock = sess.post(
            f"http://127.0.0.1:{web_port}/api/debug/mock/create",
            json={"class_names": ["SYNC_TEST"], "num_per_class": 1},
            timeout=3.0,
        ).json()
        mock_stu = r_mock["state"]["mock_students"][0]
        mock_sid = mock_stu["id"]
        beeps_before = len(state.beeps)
        r_scan = sess.post(
            f"http://127.0.0.1:{web_port}/api/debug/simulate-scan",
            json={"student_id": mock_sid, "gate": "IN"},
            timeout=3.0,
        )
        assert r_scan.status_code == 200
        qapp.processEvents()
        assert mock_stu["full_name"] in win.lbl_card_name.text()
        deadline = time.time() + 2.5
        while len(state.beeps) <= beeps_before and time.time() < deadline:
            time.sleep(0.05)
        assert state.beeps[-1] == (100, 1)

        # Kiểm tra nút giả lập Cổng Ra & Cảnh báo người lạ trực tiếp trên app gốc (kích buzzer 1 tiếng & 3 tiếng ngay)
        assert sess.post(
            f"http://127.0.0.1:{web_port}/api/debug/clock",
            json={"action": "set", "date": "2099-02-01", "time": "11:20:00", "frozen": True},
            timeout=3.0,
        ).status_code == 200
        qapp.processEvents()
        beeps_before = len(state.beeps)
        ok_out, _, _ = win.handle_simulated_scan(mock_stu, "OUT")
        assert ok_out is True
        deadline = time.time() + 2.5
        while len(state.beeps) <= beeps_before and time.time() < deadline:
            time.sleep(0.05)
        assert state.beeps[-1] == (100, 1)

        beeps_before = len(state.beeps)
        win.on_stranger_detected("IN", force=True)
        deadline = time.time() + 2.5
        while len(state.beeps) <= beeps_before and time.time() < deadline:
            time.sleep(0.05)
        assert state.beeps[-1] == (120, 3)

        # Đổi chế độ Manual & lưu ngưỡng trên Webapp -> ESP32 & app gốc nhận đủ
        assert sess.post(f"http://127.0.0.1:{web_port}/api/esp32/mode", json={"automatic": False}, timeout=3.0).status_code == 200
        assert sess.post(
            f"http://127.0.0.1:{web_port}/api/esp32/thresholds",
            json={"lon": 220, "loff": 380, "fon": 26.5, "foff": 24.5, "con": 31.0, "coff": 28.0, "wait": 180},
            timeout=3.0,
        ).status_code == 200
        assert win.esp32.poll_once() is True
        assert win.esp32.get_state()["lon"] == 220.0
        assert state.auto is False

        # Thay đổi trực tiếp trên ESP32 -> poll_once -> Webapp /api/dashboard phản ánh ngay
        state.lon = 260.0
        assert win.esp32.poll_once() is True
        dash2 = sess.get(f"http://127.0.0.1:{web_port}/api/dashboard", timeout=3.0).json()
        assert dash2["esp32"]["lon"] == 260.0

        # Tắt Debug từ Webapp -> app gốc tắt Debug & ESP32 quay về Tự động
        assert sess.post(
            f"http://127.0.0.1:{web_port}/api/debug/toggle",
            json={"enabled": False},
            timeout=3.0,
        ).status_code == 200
        deadline = time.time() + 2.5
        while win.debug_mgr.is_active and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
        assert win.debug_mgr.is_active is False
        assert state.auto is True
    finally:
        win.admin_dlg = None
        if admin_dlg is not None:
            admin_dlg.hide()
            admin_dlg.deleteLater()
        win.close()
        srv.shutdown()
        srv.server_close()


def test_desktop_registration_mode_and_false_alarm_suppression(tmp_path, qapp, monkeypatch):
    srv, state, url = _start_mock_esp32_server()
    web_port = _find_free_port()
    db_file = str(tmp_path / "reg_mode_desktop.db")

    seed_db = DatabaseManager(db_path=db_file)
    seed_db.set_setting("esp32_enabled", "1")
    seed_db.set_setting("esp32_host", url)
    seed_db.set_setting("esp32_user", "admin")
    seed_db.set_setting("esp32_pass", "admin123")
    seed_db.set_setting("web_enabled", "1")
    seed_db.set_setting("web_port", str(web_port))
    if not seed_db.get_admin_user_by_username("admin"):
        seed_db.create_admin_user("admin", "Quản trị viên", "admin123", role="super_admin")

    import app as desktop_app

    class FakeWorker(MagicMock):
        def __init__(self, *args, **kwargs):
            super().__init__()
            self.camera_source = args[0] if args else None
            self.current_fps = 15.0
            self.current_infer_ms = 8.0
            self.running = True
            self.pause_attendance = False
            self.frame_ready = MagicMock()
            self.student_detected = MagicMock()
            self.stranger_detected = MagicMock()
            self.no_face_detected = MagicMock()
            self.count_updated = MagicMock()

        def set_source(self, src):
            self.camera_source = src

        def isRunning(self):
            return False

        def start(self):
            return None

        def stop(self):
            self.running = False

    monkeypatch.setattr(desktop_app, "DatabaseManager", lambda *a, **kw: DatabaseManager(db_path=db_file))
    monkeypatch.setattr(desktop_app, "FaceEngine", lambda *a, **kw: MagicMock())
    monkeypatch.setattr(desktop_app, "CameraWorker", FakeWorker)
    monkeypatch.setattr(desktop_app, "PersonCountWorker", FakeWorker)

    win = desktop_app.MainWindow(enable_esp32=True, enable_web_server=True)
    try:
        # Mặc định Chế độ Đăng ký OFF -> khóa nút Đăng ký Sinh viên
        win._update_registration_mode_ui()
        assert win.btn_register.isEnabled() is False
        assert "Lịch hẹn đăng ký tiếp theo:" in win.lbl_banner_reg_mode.text()

        # Kiểm chứng reset_stranger khi mất mặt (chống cộng dồn frame)
        for _ in range(5):
            win.on_stranger_detected("IN")
        assert win.attendance_logic.stranger_frame_counts["IN"] == 5
        win.on_no_face_detected("IN")
        assert win.attendance_logic.stranger_frame_counts["IN"] == 0

        # Kiểm chứng pause_attendance (đang mở dialog đăng ký) chặn báo động người lạ
        win.worker_in.pause_attendance = True
        beeps_before = len(state.beeps)
        for _ in range(12):
            win.on_stranger_detected("IN")
        time.sleep(0.15)
        assert len(state.beeps) == beeps_before
        win.worker_in.pause_attendance = False

        # Bật Chế độ Đăng ký Thủ công từ Webapp -> đồng bộ mở nút Đăng ký trên App gốc & chặn báo động người lạ
        sess = requests.Session()
        assert sess.post(f"http://127.0.0.1:{web_port}/api/login", json={"username": "admin", "password": "admin123"}, timeout=3.0).status_code == 200
        r_on = sess.post(f"http://127.0.0.1:{web_port}/api/registration-mode/manual", json={"enabled": True}, timeout=3.0)
        assert r_on.status_code == 200
        deadline = time.time() + 2.5
        while not win.btn_register.isEnabled() and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
        assert win.btn_register.isEnabled() is True
        assert "Sinh viên đăng ký lần đầu bằng cách nhấn nút Đăng ký sinh viên" in win.lbl_banner_reg_mode.text()

        for _ in range(15):
            win.on_stranger_detected("IN")
        time.sleep(0.15)
        assert len(state.beeps) == beeps_before
        assert win.attendance_logic.stranger_frame_counts["IN"] == 0

        # Tắt Thủ công từ Webapp -> nút Đăng ký khóa lại
        assert sess.post(f"http://127.0.0.1:{web_port}/api/registration-mode/manual", json={"enabled": False}, timeout=3.0).status_code == 200
        deadline = time.time() + 2.5
        while win.btn_register.isEnabled() and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.05)
        assert win.btn_register.isEnabled() is False

        # Bật lại Thủ công rồi đóng app -> tự tắt chế độ đăng ký thủ công, còn lịch hẹn hiện tại vẫn giữ nguyên khi mở lại
        from datetime import datetime, timedelta
        now_dt = datetime.now()
        sched_start = (now_dt - timedelta(minutes=2)).strftime("%H:%M")
        sched_end = (now_dt + timedelta(minutes=15)).strftime("%H:%M")
        if sched_start < sched_end:
            win.db.set_setting(
                "reg_schedules_json",
                json.dumps([{"date": now_dt.strftime("%Y-%m-%d"), "start_time": sched_start, "end_time": sched_end, "note": "", "is_debug": False}]),
            )
        win.attendance_logic.set_manual_registration_mode(True, now_dt=now_dt)
        assert win.db.get_setting("reg_manual_active") == "1"
    finally:
        win.close()
        srv.shutdown()
        srv.server_close()

    # Sau khi đóng app -> reg_manual_active phải tắt = "0", trong khi lịch hẹn (nếu trong khung giờ) vẫn kích hoạt Chế độ Đăng ký
    verify_db = DatabaseManager(db_path=db_file)
    assert verify_db.get_setting("reg_manual_active") == "0"
    if sched_start < sched_end:
        st_after = desktop_app.AttendanceLogic(verify_db).evaluate_registration_mode(now_dt)
        assert st_after["active"] is True
        assert st_after["scheduled_active"] is True
        assert st_after["manual_active"] is False

    # Kiểm chứng tách rời hoàn toàn lịch hẹn chính vs lịch hẹn Debug trên Desktop Logic
    logic_sep = desktop_app.AttendanceLogic(verify_db)
    future_date = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    verify_db.set_setting(
        "reg_schedules_json",
        json.dumps([{"date": future_date, "start_time": "08:00", "end_time": "09:00", "note": "Main"}]),
    )
    verify_db.set_debug_mode(True)
    verify_db.set_setting(
        "reg_schedules_debug_json",
        json.dumps([{"date": "2020-01-01", "start_time": "08:00", "end_time": "09:00", "note": "DebugPast"}]),
    )
    # Khi Debug bật: evaluate dùng reg_schedules_debug_json (không trộn với Main)
    st_dbg_only = logic_sep.evaluate_registration_mode(datetime(2020, 1, 1, 8, 30, 0))
    assert st_dbg_only["is_debug"] is True
    assert st_dbg_only["scheduled_active"] is True
    assert len(st_dbg_only["schedules"]) == 1
    assert st_dbg_only["schedules"][0]["date"] == "2020-01-01"
    # Lịch chính vẫn kiểm tra quá khứ ngay cả khi Debug bật
    from attendance_logic import validate_registration_schedules
    ok_main_past, _, _ = validate_registration_schedules(
        [{"date": "2020-01-01", "start_time": "08:00", "end_time": "09:00"}],
        disallow_past=True,
        reference_dt=datetime.now(),
    )
    assert ok_main_past is False
    # Kiểm chứng Thủ công Debug tách rời hoàn toàn với Thủ công Chính
    st_dbg_man = logic_sep.set_manual_registration_mode(True, now_dt=datetime(2020, 1, 1, 10, 0, 0), scope="debug")
    assert st_dbg_man["manual_active"] is True
    assert logic_sep.evaluate_registration_mode(datetime(2020, 1, 1, 10, 5, 0), scope="main")["manual_active"] is False
    # Tắt Debug -> xóa sạch reg_schedules_debug_json & reg_manual_debug_*, giữ nguyên reg_schedules_json
    cleared_cnt = verify_db.clear_debug_registration_schedules()
    verify_db.clear_debug_manual_registration_mode()
    assert cleared_cnt == 1
    verify_db.set_debug_mode(False)
    assert verify_db.get_setting("reg_manual_debug_active") == "0"
    st_main_only = logic_sep.evaluate_registration_mode(datetime(2020, 1, 1, 8, 30, 0))
    assert st_main_only["is_debug"] is False
    assert st_main_only["scheduled_active"] is False
    assert len(st_main_only["schedules"]) == 1
    assert st_main_only["schedules"][0]["date"] == future_date

    # Kiểm chứng phân quyền Kỹ thuật viên trên App gốc: chỉ hiện Tab Cấu hình và Thông tin Người Quản trị (ẩn Sinh viên, Điểm danh, Debug)
    tech_dlg = desktop_app.AdminDialog(
        verify_db,
        lambda: None,
        lambda: None,
        current_user={"id": 99, "username": "tech_test", "full_name": "Kỹ thuật viên", "role": "technician"},
    )
    try:
        tech_tabs = [tech_dlg.tabs.tabText(i) for i in range(tech_dlg.tabs.count())]
        assert tech_tabs == ["Cấu hình", "Thông tin Người Quản trị"]
        assert tech_dlg.tabs.indexOf(tech_dlg.tab_debug) == -1
        assert tech_dlg.tabs.indexOf(tech_dlg.tab_students) == -1
        assert tech_dlg.tabs.indexOf(tech_dlg.tab_attendance) == -1
    finally:
        tech_dlg._skip_close_confirm = True
        tech_dlg.close()
