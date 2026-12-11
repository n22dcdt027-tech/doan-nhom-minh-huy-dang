"""Cầu nối giao tiếp HTTP nền với ESP32 SmartClassroom (đọc cảm biến, đồng bộ sĩ số AI, điều khiển relay/buzzer)."""
from __future__ import annotations

import queue
import socket
import threading
import time
from urllib.parse import urlparse

import requests
from PyQt6.QtCore import QObject, pyqtSignal


def _format_esp32_error(action_desc: str, base_url: str, ex: Exception) -> str:
    """Chuyển ngoại lệ mạng requests/urllib3 thành thông báo tiếng Việt dễ hiểu cho người dùng."""
    parsed = urlparse(base_url)
    target = parsed.netloc or base_url
    raw = str(ex or "")
    low = raw.lower()
    if (
        isinstance(ex, socket.gaierror)
        or "nameresolutionerror" in low
        or "getaddrinfo failed" in low
        or "failed to resolve" in low
    ):
        return (
            f"Không tìm thấy ESP32 tại {target}. "
            "Hãy kiểm tra ESP32 đã bật nguồn và kết nối chung Wi-Fi với máy tính chưa, "
            "hoặc bắt Wi-Fi dự phòng SmartClassroom và nhập IP 192.168.4.1 vào ô Địa chỉ IP hoặc Host ESP32."
        )
    if (
        isinstance(ex, (TimeoutError, requests.exceptions.Timeout))
        or "timed out" in low
        or "timeout" in low
    ):
        return f"{action_desc}: ESP32 tại {target} phản hồi quá chậm. Vui lòng kiểm tra nguồn và tín hiệu Wi-Fi."
    if (
        isinstance(ex, requests.exceptions.RequestException)
        or "connectionrefused" in low
        or "newconnectionerror" in low
        or "max retries exceeded" in low
        or "networkerror when attempting to fetch resource" in low
        or "failed to fetch" in low
        or "connectionreset" in low
        or "connectionaborted" in low
        or "remotedisconnected" in low
        or "unreachable" in low
    ):
        return f"{action_desc}: Không thể kết nối tới ESP32 tại {target}. Hãy kiểm tra lại địa chỉ IP/Host, nguồn thiết bị và kết nối Wi-Fi."
    return f"{action_desc}: Lỗi kết nối mạng tới ESP32 tại {target}."


def _resolve_mdns_ipv4(host: str, timeout_sec: float = 0.7) -> str | None:
    """Thử phân giải tên miền .local sang IPv4 (ưu tiên OS DNS, dự phòng bằng Zeroconf)."""
    clean = (host or "").strip().split("/")[0].split(":")[0].lower()
    if not clean:
        return None
    try:
        infos = socket.getaddrinfo(clean, None, socket.AF_INET)
        if infos:
            return str(infos[0][4][0])
    except OSError:
        pass
    if not clean.endswith(".local"):
        return None
    try:
        from zeroconf import IPVersion, Zeroconf

        zc = Zeroconf(ip_version=IPVersion.V4Only)
        try:
            short_name = clean[:-6]
            candidates = [
                f"{clean}.",
                f"{short_name}._http._tcp.local.",
            ]
            for svc_name in candidates:
                info = zc.get_service_info("_http._tcp.local.", svc_name, timeout=int(timeout_sec * 1000))
                if info:
                    addrs = info.parsed_scoped_addresses(IPVersion.V4Only)
                    if addrs:
                        return str(addrs[0])
        finally:
            try:
                zc.close()
            except Exception:
                pass
    except Exception:
        pass
    return None


def normalize_esp32_url(host: str) -> str:
    """Chuẩn hóa host/IP hoặc URL đầy đủ thành base URL http://... không có dấu / ở cuối."""
    raw = (host or "").strip()
    if not raw:
        raw = "smartclassroom.local"
    if not raw.startswith("http://") and not raw.startswith("https://"):
        raw = f"http://{raw}"
    return raw.rstrip("/")


class Esp32Bridge(QObject):
    """Quản lý kết nối không chặn tới ESP32 trong luồng nền."""

    state_updated = pyqtSignal(dict)
    command_finished = pyqtSignal(str, bool, str, dict)

    def __init__(self, db, auto_start: bool = True, poll_interval: float = 2.0, parent=None):
        super().__init__(parent)
        self.db = db
        self.poll_interval = float(poll_interval)
        self._lock = threading.RLock()
        self._http_lock = threading.RLock()
        self._cmd_queue: queue.Queue = queue.Queue()
        self._wake_event = threading.Event()
        self._running = False
        self._poll_thread: threading.Thread | None = None
        self._cmd_thread: threading.Thread | None = None

        self._resolved_host: str = ""
        self._resolved_ip: str = ""
        self._resolved_ts: float = 0.0
        self._last_mdns_probe_ts: float = 0.0
        self._req_headers = {"Connection": "close"}

        self._target_headcount: int = 0
        self._last_pushed_headcount: int | None = None
        self._last_headcount_push_ts: float = 0.0

        self._state: dict = self._default_state()
        self.reload_config()

        if auto_start:
            self.start()

    def _default_state(self) -> dict:
        return {
            "enabled": True,
            "connected": False,
            "host": "smartclassroom.local",
            "last_error": "Chưa kết nối",
            "temp": None,
            "hum": None,
            "lux": None,
            "valid": False,
            "auto": True,
            "n": 0,
            "wait": 300,
            "lon": 300.0,
            "loff": 400.0,
            "fon": 26.0,
            "foff": 25.0,
            "con": 30.0,
            "coff": 27.0,
            "r": [False, False, False],
            "ip": "",
            "mdns": "smartclassroom",
            "beep_attendance": True,
            "beep_stranger": True,
        }

    def reload_config(self):
        """Nạp lại cấu hình ESP32 từ SQLite settings."""
        with self._lock:
            self.enabled = self.db.get_setting("esp32_enabled", "1") == "1"
            self.host = (self.db.get_setting("esp32_host", "smartclassroom.local") or "smartclassroom.local").strip()
            self.user = self.db.get_setting("esp32_user", "admin") or "admin"
            self.password = self.db.get_setting("esp32_pass", "admin123") or "admin123"
            self.beep_attendance = self.db.get_setting("esp32_beep_attendance", "1") == "1"
            self.beep_stranger = self.db.get_setting("esp32_beep_stranger", "1") == "1"
            self._state["enabled"] = self.enabled
            self._state["host"] = self.host
            self._state["beep_attendance"] = self.beep_attendance
            self._state["beep_stranger"] = self.beep_stranger
            if not self.enabled:
                self._state["connected"] = False
                self._state["last_error"] = "Đã tắt tích hợp ESP32"
            if self._resolved_host != self.host:
                self._resolved_host = self.host
                self._resolved_ip = ""
                self._resolved_ts = 0.0
                self._last_mdns_probe_ts = 0.0
        self._wake_event.set()

    def start(self):
        """Khởi động luồng polling /state và luồng gửi lệnh nền."""
        if self._running:
            return
        self._running = True
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._cmd_thread = threading.Thread(target=self._cmd_loop, daemon=True)
        self._poll_thread.start()
        self._cmd_thread.start()

    def stop(self):
        """Dừng an toàn các luồng giao tiếp ESP32."""
        self._running = False
        self._wake_event.set()
        try:
            self._cmd_queue.put_nowait(None)
        except Exception:
            pass
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=2.0)
        if self._cmd_thread and self._cmd_thread.is_alive():
            self._cmd_thread.join(timeout=2.0)

    def get_state(self) -> dict:
        """Lấy bản sao an toàn của trạng thái ESP32 hiện tại."""
        with self._lock:
            st = dict(self._state)
            st["r"] = list(self._state.get("r", [False, False, False]))
            return st

    def _auth_and_url(self, host: str | None = None, user: str | None = None, password: str | None = None):
        with self._lock:
            h = (host if host is not None else self.host) or "smartclassroom.local"
            u = user if user is not None else self.user
            p = password if password is not None else self.password
            use_cached_ip = (
                host is None
                and self._resolved_host == h
                and self._resolved_ip
                and (time.time() - self._resolved_ts < 120.0)
            )
            effective_host = self._resolved_ip if use_cached_ip else h
        if not use_cached_ip and isinstance(effective_host, str):
            raw_host = effective_host.replace("http://", "").replace("https://", "").split("/")[0].split(":")[0].lower()
            if raw_host.endswith(".local"):
                now_probe = time.time()
                should_probe = (host is not None) or (now_probe - self._last_mdns_probe_ts >= 15.0)
                if should_probe:
                    with self._lock:
                        self._last_mdns_probe_ts = now_probe
                    resolved = _resolve_mdns_ipv4(raw_host)
                    if resolved:
                        if host is None:
                            with self._lock:
                                self._resolved_host = h
                                self._resolved_ip = resolved
                                self._resolved_ts = now_probe
                        effective_host = resolved
        return normalize_esp32_url(effective_host), (u, p)

    def _invalidate_resolved_ip(self):
        with self._lock:
            self._resolved_ip = ""
            self._resolved_ts = 0.0

    def _apply_remote_json(self, data: dict):
        with self._lock:
            raw_r = data.get("r") or [0, 0, 0]
            relays = [bool(raw_r[i]) if i < len(raw_r) else False for i in range(3)]
            remote_ip = str(data.get("ip", "") or "").strip()
            if remote_ip and not self.host.startswith("http") and self.host.endswith(".local"):
                self._resolved_host = self.host
                self._resolved_ip = remote_ip
                self._resolved_ts = time.time()
            self._state.update({
                "enabled": self.enabled,
                "connected": True,
                "host": self.host,
                "last_error": "",
                "temp": data.get("temp"),
                "hum": data.get("hum"),
                "lux": data.get("lux"),
                "valid": bool(data.get("valid", False)),
                "auto": bool(data.get("auto", True)),
                "n": int(data.get("n", self._target_headcount) or 0),
                "wait": int(data.get("wait", 300) or 300),
                "lon": float(data.get("lon", 300.0) or 300.0),
                "loff": float(data.get("loff", 400.0) or 400.0),
                "fon": float(data.get("fon", 26.0) or 26.0),
                "foff": float(data.get("foff", 25.0) or 25.0),
                "con": float(data.get("con", 30.0) or 30.0),
                "coff": float(data.get("coff", 27.0) or 27.0),
                "r": relays,
                "ip": str(data.get("ip", "") or ""),
                "mdns": str(data.get("mdns", "smartclassroom") or "smartclassroom"),
                "beep_attendance": self.beep_attendance,
                "beep_stranger": self.beep_stranger,
            })
            snapshot = self.get_state()
        self.state_updated.emit(snapshot)

    def _set_disconnected(self, err_msg: str):
        with self._lock:
            self._state["enabled"] = self.enabled
            self._state["connected"] = False
            self._state["host"] = self.host
            self._state["last_error"] = err_msg
            snapshot = self.get_state()
        self.state_updated.emit(snapshot)

    def poll_once(self) -> bool:
        """Đọc /state một lần và đẩy /headcount nếu sĩ số thay đổi hoặc quá 15 giây."""
        with self._lock:
            if not self.enabled:
                self._set_disconnected("Đã tắt tích hợp ESP32")
                return False
            target_n = self._target_headcount
            need_push = (
                self._last_pushed_headcount != target_n
                or (time.time() - self._last_headcount_push_ts >= 15.0)
            )
        with self._http_lock:
            base_url, auth = self._auth_and_url()
            try:
                resp = requests.get(f"{base_url}/state", auth=auth, headers=self._req_headers, timeout=2.5)
                if resp.status_code == 401:
                    self._set_disconnected("Sai tài khoản hoặc mật khẩu ESP32")
                    return False
                resp.raise_for_status()
                data = resp.json()
                self._apply_remote_json(data)

                if need_push:
                    r_hc = requests.post(
                        f"{base_url}/headcount",
                        data={"n": str(target_n)},
                        auth=auth,
                        headers=self._req_headers,
                        timeout=2.5,
                    )
                    if r_hc.ok:
                        with self._lock:
                            self._last_pushed_headcount = target_n
                            self._last_headcount_push_ts = time.time()
                return True
            except Exception as ex:
                self._invalidate_resolved_ip()
                self._set_disconnected(_format_esp32_error("Không kết nối được ESP32", base_url, ex))
                return False

    def _poll_loop(self):
        while self._running:
            self.poll_once()
            self._wake_event.wait(timeout=self.poll_interval)
            self._wake_event.clear()

    def _cmd_loop(self):
        while self._running:
            try:
                task = self._cmd_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if task is None:
                break
            kind, payload = task
            with self._lock:
                if not self.enabled:
                    continue
            if kind == "headcount":
                n_val = int(payload)
                with self._http_lock:
                    base_url, auth = self._auth_and_url()
                    try:
                        r = requests.post(
                            f"{base_url}/headcount",
                            data={"n": str(n_val)},
                            auth=auth,
                            headers=self._req_headers,
                            timeout=2.5,
                        )
                        if r.ok:
                            with self._lock:
                                self._last_pushed_headcount = n_val
                                self._last_headcount_push_ts = time.time()
                                self._state["n"] = n_val
                    except Exception:
                        self._invalidate_resolved_ip()
            elif kind == "beep":
                ms, times = payload
                ok_beep, err_beep = self.send_beep_sync(ms=ms, times=times)
                if not ok_beep:
                    print(f"[ESP32] Lỗi phát Buzzer: {err_beep}")

    # ---------- Non-blocking Commands ----------

    def set_headcount(self, count: int):
        """Cập nhật sĩ số AI (không chặn luồng gọi) và gửi xuống ESP32 khi thay đổi."""
        val = max(0, min(200, int(count)))
        with self._lock:
            changed = (val != self._target_headcount)
            self._target_headcount = val
            if not self.enabled:
                return
        if changed:
            try:
                self._cmd_queue.put_nowait(("headcount", val))
            except Exception:
                pass

    def trigger_beep(self, ms: int = 100, times: int = 1):
        """Phát lệnh Buzzer bất đồng bộ."""
        with self._lock:
            if not self.enabled:
                return
            is_running = self._running
        if not is_running:
            self.send_beep_async(ms=ms, times=times)
            return
        try:
            self._cmd_queue.put_nowait(("beep", (int(ms), int(times))))
        except Exception:
            pass

    def trigger_attendance_beep(self):
        """Kêu Buzzer xác nhận điểm danh nếu cài đặt đang bật."""
        with self._lock:
            if not self.enabled or not self.beep_attendance:
                return
        self.trigger_beep(ms=100, times=1)

    def trigger_stranger_beep(self):
        """Kêu Buzzer cảnh báo người lạ nếu cài đặt đang bật."""
        with self._lock:
            if not self.enabled or not self.beep_stranger:
                return
        self.trigger_beep(ms=120, times=3)

    # ---------- Synchronous Control Commands (UI / Webapp Debug) ----------

    def test_connection(
        self,
        host: str | None = None,
        user: str | None = None,
        password: str | None = None,
    ) -> tuple[bool, str, dict | None]:
        """Kiểm tra kết nối trực tiếp tới ESP32 theo host/tài khoản cung cấp."""
        base_url, auth = self._auth_and_url(host=host, user=user, password=password)
        try:
            r = requests.get(f"{base_url}/state", auth=auth, headers=self._req_headers, timeout=3.0)
            if r.status_code == 401:
                return False, "Sai tên đăng nhập hoặc mật khẩu HTTP của ESP32.", None
            r.raise_for_status()
            data = r.json()
            return True, f"Kết nối ESP32 thành công ({data.get('ip') or base_url}).", data
        except Exception as ex:
            return False, _format_esp32_error("Không thể kiểm tra kết nối ESP32", base_url, ex), None

    def set_mode(self, automatic: bool) -> tuple[bool, str]:
        with self._lock:
            if not self.enabled:
                return False, "Tích hợp ESP32 đang tắt trong Cấu hình."
        with self._http_lock:
            base_url, auth = self._auth_and_url()
            try:
                r = requests.post(f"{base_url}/mode", data={"auto": "1" if automatic else "0"}, auth=auth, headers=self._req_headers, timeout=3.0)
                if not r.ok:
                    return False, r.text or f"Lỗi HTTP {r.status_code}"
                self.poll_once()
                return True, f"Đã chuyển ESP32 sang chế độ {'Tự động' if automatic else 'Thủ công'}."
            except Exception as ex:
                self._invalidate_resolved_ip()
                return False, _format_esp32_error("Lỗi gửi lệnh chế độ tới ESP32", base_url, ex)

    def set_relay(self, idx: int, on: bool) -> tuple[bool, str]:
        if idx not in (0, 1, 2):
            return False, "Chỉ số thiết bị không hợp lệ."
        with self._lock:
            if not self.enabled:
                return False, "Tích hợp ESP32 đang tắt trong Cấu hình."
        with self._http_lock:
            base_url, auth = self._auth_and_url()
            try:
                r = requests.post(
                    f"{base_url}/relay",
                    data={"i": str(idx), "on": "1" if on else "0"},
                    auth=auth,
                    headers=self._req_headers,
                    timeout=3.0,
                )
                if not r.ok:
                    return False, r.text or f"Lỗi HTTP {r.status_code}"
                self.poll_once()
                names = ["Đèn", "Quạt", "Máy lạnh"]
                return True, f"Đã {'bật' if on else 'tắt'} {names[idx]}."
            except Exception as ex:
                self._invalidate_resolved_ip()
                return False, _format_esp32_error("Lỗi điều khiển thiết bị ESP32", base_url, ex)

    def save_thresholds(
        self,
        lon: float,
        loff: float,
        fon: float,
        foff: float,
        con: float,
        coff: float,
        wait: int,
    ) -> tuple[bool, str]:
        with self._lock:
            if not self.enabled:
                return False, "Tích hợp ESP32 đang tắt trong Cấu hình."
        with self._http_lock:
            base_url, auth = self._auth_and_url()
            try:
                r = requests.post(
                    f"{base_url}/config",
                    data={
                        "lon": str(lon),
                        "loff": str(loff),
                        "fon": str(fon),
                        "foff": str(foff),
                        "con": str(con),
                        "coff": str(coff),
                        "wait": str(int(wait)),
                    },
                    auth=auth,
                    headers=self._req_headers,
                    timeout=3.0,
                )
                if not r.ok:
                    return False, r.text or f"Lỗi HTTP {r.status_code}"
                self.poll_once()
                return True, "Đã lưu ngưỡng điều khiển vào ESP32."
            except Exception as ex:
                self._invalidate_resolved_ip()
                return False, _format_esp32_error("Lỗi lưu ngưỡng ESP32", base_url, ex)

    def send_beep_sync(self, ms: int = 100, times: int = 1) -> tuple[bool, str]:
        with self._lock:
            if not self.enabled:
                return False, "Tích hợp ESP32 đang tắt trong Cấu hình."
        with self._http_lock:
            had_cached_ip = bool(self._resolved_ip)
            base_url, auth = self._auth_and_url()
            try:
                r = requests.post(
                    f"{base_url}/beep",
                    data={"ms": str(int(ms)), "times": str(int(times))},
                    auth=auth,
                    headers=self._req_headers,
                    timeout=3.0,
                )
                if not r.ok:
                    return False, r.text or f"Lỗi HTTP {r.status_code}"
                return True, "Đã gửi tín hiệu kiểm tra Buzzer."
            except Exception as ex:
                self._invalidate_resolved_ip()
                if had_cached_ip:
                    try:
                        base_url, auth = self._auth_and_url()
                        r = requests.post(
                            f"{base_url}/beep",
                            data={"ms": str(int(ms)), "times": str(int(times))},
                            auth=auth,
                            headers=self._req_headers,
                            timeout=3.0,
                        )
                        if r.ok:
                            return True, "Đã gửi tín hiệu kiểm tra Buzzer."
                    except Exception:
                        pass
                return False, _format_esp32_error("Lỗi gửi tín hiệu Buzzer", base_url, ex)

    # ---------- Non-blocking Qt UI Actions ----------

    def _run_async(self, action_key: str, fn):
        def _worker():
            try:
                ok, msg = fn()
            except Exception as ex:
                ok, msg = False, _format_esp32_error("Lỗi giao tiếp với ESP32", self._build_base_url(), ex)
            self.command_finished.emit(action_key, bool(ok), str(msg), self.get_state())

        threading.Thread(target=_worker, daemon=True).start()

    def test_connection_async(self, host: str | None = None, user: str | None = None, password: str | None = None):
        def _fn():
            ok, msg, _ = self.test_connection(host=host, user=user, password=password)
            return ok, msg

        self._run_async("test_connection", _fn)

    def set_mode_async(self, automatic: bool):
        self._run_async("mode", lambda: self.set_mode(automatic))

    def set_relay_async(self, idx: int, on: bool):
        self._run_async(f"relay_{idx}", lambda: self.set_relay(idx, on))

    def save_thresholds_async(self, lon: float, loff: float, fon: float, foff: float, con: float, coff: float, wait: int):
        self._run_async("thresholds", lambda: self.save_thresholds(lon, loff, fon, foff, con, coff, wait))

    def send_beep_async(self, ms: int = 100, times: int = 1):
        self._run_async("beep", lambda: self.send_beep_sync(ms=ms, times=times))

    def save_wifi_async(
        self,
        ssid: str,
        password: str = "",
        host: str | None = None,
        user: str | None = None,
        password_http: str | None = None,
    ):
        self._run_async(
            "wifi",
            lambda: self.save_wifi(
                ssid=ssid,
                password=password,
                host=host,
                user=user,
                password_http=password_http,
            ),
        )

    def set_buzzer_preferences(self, beep_attendance: bool, beep_stranger: bool):
        """Lưu cấu hình Buzzer theo sự kiện điểm danh vào SQLite."""
        self.db.set_setting("esp32_beep_attendance", "1" if beep_attendance else "0")
        self.db.set_setting("esp32_beep_stranger", "1" if beep_stranger else "0")
        with self._lock:
            self.beep_attendance = bool(beep_attendance)
            self.beep_stranger = bool(beep_stranger)
            self._state["beep_attendance"] = self.beep_attendance
            self._state["beep_stranger"] = self.beep_stranger

    def save_wifi(
        self,
        ssid: str,
        password: str = "",
        host: str | None = None,
        user: str | None = None,
        password_http: str | None = None,
    ) -> tuple[bool, str]:
        """Gửi cấu hình Wi-Fi STA mới xuống ESP32 qua /wifi và làm mới IP cache."""
        clean_ssid = (ssid or "").strip()
        if not clean_ssid:
            return False, "Tên Wi-Fi không được để trống."
        with self._lock:
            if not self.enabled and not (host or "").strip():
                return False, "Tích hợp ESP32 đang tắt trong Cấu hình."
        override_host = host.strip() if isinstance(host, str) and host.strip() else None
        override_user = user.strip() if isinstance(user, str) and user.strip() else None
        override_pass = password_http if isinstance(password_http, str) and password_http else None
        base_url, auth = self._auth_and_url(host=override_host, user=override_user, password=override_pass)
        try:
            r = requests.post(
                f"{base_url}/wifi",
                data={"ssid": clean_ssid, "pass": password or ""},
                auth=auth,
                headers=self._req_headers,
                timeout=3.5,
            )
            if r.status_code == 401:
                return False, "Sai tên đăng nhập hoặc mật khẩu HTTP của ESP32."
            if not r.ok:
                return False, r.text or f"Lỗi HTTP {r.status_code}"
            self._invalidate_resolved_ip()
            return True, f"Đã gửi cấu hình Wi-Fi '{clean_ssid}' xuống ESP32. Thiết bị đang khởi động lại để kết nối."
        except Exception as ex:
            self._invalidate_resolved_ip()
            return False, _format_esp32_error("Lỗi gửi cấu hình Wi-Fi tới ESP32", base_url, ex)
