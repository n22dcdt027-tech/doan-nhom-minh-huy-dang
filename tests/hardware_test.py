#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Kiểm thử phần cứng thật cho đồ án "Hệ thống quản lý lớp học thông minh".

Thiết bị : ESP32 DevKit + SHT31 + 3 relay + còi
Địa chỉ  : http://smartclassroom.local  (IP 192.168.1.8)
Xác thực : HTTP Basic admin / admin123

Chỉ dùng thư viện chuẩn của Python (không cần cài thêm gì).

Chạy:
    python tests/hardware_test.py

Kết quả (trong tests/results/):
    hardware_test_<YYYYmmdd_HHMMSS>.json   số liệu thô + tóm tắt
    hardware_test_<YYYYmmdd_HHMMSS>.csv    các mẫu cảm biến
    hardware_test_<YYYYmmdd_HHMMSS>.md     bản tóm tắt tiếng Việt có bảng

Nhóm kiểm thử:
    A. Kết nối / mDNS      : 20 lần GET /state, thống kê thời gian phản hồi
    B. Cảm biến            : 30 mẫu trong 60 giây (nhiệt độ, độ ẩm, ánh sáng)
    C. Relay               : bật/tắt từng kênh ở chế độ thủ công, đo độ trễ
    D. Sĩ số               : n = 0, 1, 3, 5 rồi đọc lại xác nhận
    E. Ngưỡng              : ghi thử một bộ hợp lệ rồi khôi phục bộ ban đầu
    F. Còi                 : /beep?ms=200&times=2, ghi nhận phản hồi HTTP
    G. Chế độ tự động      : wait=5, n=0, theo dõi relay tắt, khôi phục wait

Nhóm A đo cả qua tên mDNS và qua IP; các nhóm B–G đo qua IP để độ trễ phản
ánh đúng thiết bị, không lẫn chi phí phân giải tên .local của máy chạy test.

Mọi thay đổi trạng thái đều được khôi phục ở cuối script (auto, n, relay,
ngưỡng, wait). Nếu một bước lỗi, lỗi được ghi vào JSON và script chạy tiếp.
"""

import base64
import csv
import json
import os
import platform
import socket
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

# --------------------------------------------------------------------------
# Cấu hình
# --------------------------------------------------------------------------
MDNS_HOST = "smartclassroom.local"
DEVICE_IP = "192.168.1.8"
WEB_USER = "admin"
WEB_PASS = "admin123"

HTTP_TIMEOUT_S = 10.0
SCRIPT_VERSION = "1.0.0"

STATE_KEYS = ("temp", "hum", "lux", "valid", "auto", "n", "wait",
              "lon", "loff", "fon", "foff", "con", "coff", "r",
              "sta_connected", "ip", "mdns")
CONFIG_KEYS = ("lon", "loff", "fon", "foff", "con", "coff", "wait")

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(HERE, "results")

READ_INTERVAL_MS = 2000  # firmware đọc cảm biến và chạy control() mỗi 2 s

# Bộ ngưỡng hợp lệ dùng cho nhóm E (thỏa mọi ràng buộc của firmware:
# 0 <= lon < loff <= 54612; foff >= 10; foff < fon; coff >= fon; coff < con <= 45)
TEST_CONFIG = {"lon": 320.0, "loff": 420.0, "fon": 27.0,
               "foff": 25.5, "con": 34.0, "coff": 29.0, "wait": 15}

# Nhóm G: hạ ngưỡng quạt để buộc relay 1 bật (hoặc nâng ngưỡng sáng để buộc
# relay 0 bật), nhờ đó việc "relay tắt sau thời gian chờ" là quan sát được.
G_FAN_OVERRIDE = {"fon": 20.0, "foff": 19.5}
G_LIGHT_OVERRIDE = {"lon": 54000.0, "loff": 54500.0}


# --------------------------------------------------------------------------
# Tiện ích
# --------------------------------------------------------------------------
def iso_now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def stats_block(values):
    """Thống kê mô tả cho một dãy số (bỏ qua None)."""
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    blk = {
        "n": len(vals),
        "mean": statistics.fmean(vals),
        "min": min(vals),
        "max": max(vals),
        "stdev": statistics.stdev(vals) if len(vals) >= 2 else 0.0,
    }
    blk["range"] = blk["max"] - blk["min"]
    return blk


def fnum(value, nd=2, dash="—"):
    if value is None:
        return dash
    if isinstance(value, bool):
        return "có" if value else "không"
    if isinstance(value, float):
        return f"{value:.{nd}f}"
    return str(value)


def snapshot(state):
    snap = {"captured_at": iso_now()}
    for key in STATE_KEYS:
        snap[key] = state.get(key)
    return snap


def build_config(cfg, overrides=None):
    out = {"lon": float(cfg["lon"]), "loff": float(cfg["loff"]),
           "fon": float(cfg["fon"]), "foff": float(cfg["foff"]),
           "con": float(cfg["con"]), "coff": float(cfg["coff"]),
           "wait": int(cfg["wait"])}
    if overrides:
        out.update(overrides)
    return out


# --------------------------------------------------------------------------
# HTTP client
# --------------------------------------------------------------------------
class Device:
    def __init__(self):
        token = base64.b64encode(f"{WEB_USER}:{WEB_PASS}".encode("utf-8")).decode("ascii")
        self.auth_header = "Basic " + token
        self.mdns_base = f"http://{MDNS_HOST}"
        self.ip_base = f"http://{DEVICE_IP}"
        self.base = self.mdns_base
        self.host = MDNS_HOST
        self.requests = []

    def use_mdns(self):
        self.base = self.mdns_base
        self.host = MDNS_HOST

    def use_ip(self):
        self.base = self.ip_base
        self.host = DEVICE_IP

    def request(self, method, path, timeout=HTTP_TIMEOUT_S):
        url = self.base + path
        req = urllib.request.Request(
            url,
            method=method,
            headers={"Authorization": self.auth_header,
                     "Cache-Control": "no-store"},
        )
        t0 = time.perf_counter()
        status = None
        body = ""
        error = None
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.getcode()
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:
                body = ""
            error = "HTTP %s" % exc.code
        except Exception as exc:  # URLError, timeout, socket error...
            error = "%s: %s" % (type(exc).__name__, exc)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        rec = {
            "method": method,
            "path": path,
            "status": status,
            "ok": (error is None and status == 200),
            "ms": round(elapsed_ms, 2),
            "error": error,
            "body": body,
            "at": iso_now(),
        }
        self.requests.append(rec)
        return rec

    def get_state(self, timeout=HTTP_TIMEOUT_S):
        rec = self.request("GET", "/state", timeout=timeout)
        data = None
        if rec["ok"]:
            try:
                data = json.loads(rec["body"])
            except Exception as exc:
                rec["ok"] = False
                rec["error"] = "JSON parse error: %s" % exc
        return data, rec

    def request_summary(self):
        total = len(self.requests)
        ok = sum(1 for r in self.requests if r["ok"])
        errors = [r for r in self.requests if not r["ok"]]
        slowest = sorted(self.requests, key=lambda r: r["ms"], reverse=True)[:10]
        by_path = {}
        for r in self.requests:
            key = r["method"] + " " + r["path"].split("?")[0]
            slot = by_path.setdefault(key, {"count": 0, "ok": 0, "ms": []})
            slot["count"] += 1
            slot["ok"] += 1 if r["ok"] else 0
            slot["ms"].append(r["ms"])
        for slot in by_path.values():
            ms = slot.pop("ms")
            slot["mean_ms"] = round(statistics.fmean(ms), 2) if ms else None
            slot["max_ms"] = round(max(ms), 2) if ms else None
        return {
            "total": total,
            "ok": ok,
            "failed": total - ok,
            "success_rate": (ok / total) if total else 0.0,
            "by_path": by_path,
            "errors": [{"path": r["path"], "status": r["status"],
                        "error": r["error"], "at": r["at"]} for r in errors[:20]],
            "slowest": [{"method": r["method"], "path": r["path"],
                         "status": r["status"], "ms": r["ms"]} for r in slowest],
        }


def write_config(dev, cfg):
    """Gửi POST /config với đầy đủ 7 tham số (firmware bắt buộc đủ)."""
    query = {}
    for key in ("lon", "loff", "fon", "foff", "con", "coff"):
        query[key] = "%.2f" % float(cfg[key])
    query["wait"] = str(int(cfg["wait"]))
    rec = dev.request("POST", "/config?" + urllib.parse.urlencode(query))
    rec["query"] = query
    return rec


# --------------------------------------------------------------------------
# A. Kết nối & mDNS
# --------------------------------------------------------------------------
def _probe_state(dev, attempts, sleep_s=0.05):
    """Gọi GET /state attempts lần, trả về mẫu + thống kê."""
    samples = []
    fields = {}
    for idx in range(1, attempts + 1):
        state, rec = dev.get_state()
        samples.append({"i": idx, "ok": rec["ok"], "status": rec["status"],
                        "ms": rec["ms"], "error": rec["error"]})
        if state is not None:
            fields = {
                "state_keys_ok": all(k in state for k in STATE_KEYS),
                "mdns_field": state.get("mdns"),
                "ip_field": state.get("ip"),
                "sta_connected": state.get("sta_connected"),
            }
        time.sleep(sleep_s)
    ok_samples = [s for s in samples if s["ok"]]
    return {
        "target": dev.base,
        "attempts": len(samples),
        "success": len(ok_samples),
        "success_rate": (len(ok_samples) / len(samples)) if samples else 0.0,
        "latency_ms": stats_block([s["ms"] for s in ok_samples]),
        "samples": samples,
        "state_fields": fields,
    }


def test_a_connectivity(dev, attempts=20):
    res = {"name": "A. Kết nối & mDNS", "passed": False, "issues": []}

    # 1) Chi phí phân giải tên .local của máy chạy test (không phải thiết bị)
    resolve_samples = []
    for _ in range(5):
        t0 = time.perf_counter()
        try:
            infos = socket.getaddrinfo(MDNS_HOST, 80, type=socket.SOCK_STREAM)
            addr = infos[0][4][0] if infos else None
            resolve_samples.append({
                "ok": True, "ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "addr": addr, "error": None})
        except Exception as exc:
            resolve_samples.append({
                "ok": False, "ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "addr": None, "error": "%s: %s" % (type(exc).__name__, exc)})
    res["resolve"] = {
        "host": MDNS_HOST,
        "samples": resolve_samples,
        "latency_ms": stats_block([r["ms"] for r in resolve_samples if r["ok"]]),
    }

    # 2) 20 lần gọi /state qua tên mDNS
    dev.use_mdns()
    mdns = _probe_state(dev, attempts)
    res["mdns"] = mdns
    res["samples"] = mdns["samples"]
    res["attempts"] = mdns["attempts"]
    res["success"] = mdns["success"]
    res["success_rate"] = mdns["success_rate"]
    res["latency_ms"] = mdns["latency_ms"]
    res["state_fields"] = mdns["state_fields"]

    # 3) 20 lần gọi /state qua IP: tách thời gian phản hồi thật của thiết bị
    dev.use_ip()
    ip = _probe_state(dev, attempts)
    res["ip"] = ip

    if mdns["success"] == 0 and ip["success"] > 0:
        res["issues"].append(
            "Không gọi được qua tên mDNS %s, nhưng gọi được qua IP %s."
            % (MDNS_HOST, DEVICE_IP))
    elif mdns["success"] < mdns["attempts"]:
        res["issues"].append(
            "Chỉ %d/%d lần gọi qua mDNS thành công."
            % (mdns["success"], mdns["attempts"]))
    if ip["success"] < ip["attempts"]:
        res["issues"].append(
            "Chỉ %d/%d lần gọi qua IP thành công."
            % (ip["success"], ip["attempts"]))

    m_lat = mdns["latency_ms"] or {}
    i_lat = ip["latency_ms"] or {}
    if m_lat and i_lat:
        res["overhead_ms"] = round(m_lat["mean"] - i_lat["mean"], 2)
        if res["overhead_ms"] > 250:
            res["issues"].append(
                "Mỗi lần gọi qua tên .local tốn thêm ~%.0f ms so với IP "
                "(chi phí phân giải tên của máy chạy test, không phải của "
                "thiết bị)." % res["overhead_ms"])

    fields = res.get("state_fields") or {}
    if fields.get("sta_connected") is False:
        res["issues"].append("Thiết bị báo sta_connected=false.")
    if fields.get("mdns_field") not in (None, "smartclassroom"):
        res["issues"].append("Trường mdns bất thường: %r" % fields.get("mdns_field"))
    if fields.get("state_keys_ok") is False:
        res["issues"].append("JSON /state thiếu một số trường mong đợi.")

    res["passed"] = (mdns["success_rate"] >= 0.9 and ip["success_rate"] >= 0.9)
    res["note"] = ("Nhóm A đo cả qua mDNS và IP. Các nhóm B-G dùng IP để đo "
                   "đúng thời gian phản hồi của thiết bị, không lẫn chi phí "
                   "phân giải tên .local.")
    return res


# --------------------------------------------------------------------------
# B. Cảm biến
# --------------------------------------------------------------------------
def test_b_sensors(dev, target_samples=30, duration_s=60.0):
    res = {"name": "B. Cảm biến", "passed": False, "issues": []}
    interval = duration_s / max(1, target_samples - 1)
    start = time.perf_counter()
    samples = []
    for idx in range(target_samples):
        target = start + idx * interval
        delay = target - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        state, rec = dev.get_state()
        sample = {
            "i": idx + 1,
            "at": iso_now(),
            "elapsed_s": round(time.perf_counter() - start, 3),
            "ok": rec["ok"],
            "ms": rec["ms"],
            "temp": None, "hum": None, "lux": None,
            "valid": None, "auto": None, "n": None, "r": None,
        }
        if state is not None:
            sample["temp"] = state.get("temp")
            sample["hum"] = state.get("hum")
            sample["lux"] = state.get("lux")
            sample["valid"] = state.get("valid")
            sample["auto"] = state.get("auto")
            sample["n"] = state.get("n")
            sample["r"] = state.get("r")
        else:
            sample["error"] = rec["error"]
        samples.append(sample)

    res["samples"] = samples
    res["target_samples"] = target_samples
    res["actual_samples"] = len(samples)
    res["window_s"] = round(time.perf_counter() - start, 2)
    res["failed_reads"] = sum(1 for s in samples if not s["ok"])
    res["valid_true"] = sum(1 for s in samples if s["valid"] is True)
    res["valid_ratio"] = res["valid_true"] / len(samples) if samples else 0.0
    res["valid_ratio_of_ok"] = (
        res["valid_true"] / (len(samples) - res["failed_reads"])
        if len(samples) > res["failed_reads"] else 0.0)

    res["temp"] = stats_block([s["temp"] for s in samples])
    res["hum"] = stats_block([s["hum"] for s in samples])
    res["lux"] = stats_block([s["lux"] for s in samples])
    res["read_ms"] = stats_block([s["ms"] for s in samples if s["ok"]])

    if res["failed_reads"]:
        res["issues"].append("%d/%d lần đọc /state thất bại trong nhóm B."
                             % (res["failed_reads"], len(samples)))
    if res["valid_ratio"] < 0.8:
        res["issues"].append("Tỷ lệ valid=true chỉ %.1f%%."
                             % (res["valid_ratio"] * 100))
    for key, label in (("temp", "nhiệt độ"), ("hum", "độ ẩm"),
                       ("lux", "ánh sáng")):
        blk = res[key]
        if blk is None:
            res["issues"].append("Không có số liệu %s." % label)
            continue
        if key == "temp" and blk["stdev"] > 1.0:
            res["issues"].append("Nhiệt độ dao động mạnh: SD %.2f °C." % blk["stdev"])
        if key == "hum" and blk["stdev"] > 3.0:
            res["issues"].append("Độ ẩm dao động mạnh: SD %.2f %%." % blk["stdev"])
        if key == "lux" and blk["max"] > 0 and blk["stdev"] > 0.5 * blk["mean"]:
            res["issues"].append("Ánh sáng dao động rất mạnh: SD %.1f lux." % blk["stdev"])

    notes = []
    lux_blk = res["lux"]
    if lux_blk and (lux_blk["max"] - lux_blk["min"]) > 40:
        notes.append("Ánh sáng biến động %.1f lux trong 60 s (min %.1f, max %.1f) "
                     "— cần cân nhắc khi đặt ngưỡng lon/loff."
                     % (lux_blk["max"] - lux_blk["min"], lux_blk["min"],
                        lux_blk["max"]))
    res["notes"] = notes

    res["passed"] = (res["failed_reads"] == 0 and res["valid_ratio"] >= 0.8
                     and res["temp"] is not None and res["hum"] is not None)
    return res


# --------------------------------------------------------------------------
# C. Relay
# --------------------------------------------------------------------------
def relay_action(dev, channel, on, timeout_s=3.0, poll_s=0.02):
    t0 = time.perf_counter()
    rec = dev.request("POST", "/relay?i=%d&on=%d" % (channel, on))
    http_ms = (time.perf_counter() - t0) * 1000.0
    out = {
        "command": "on" if on else "off",
        "channel": channel,
        "http_ok": rec["ok"],
        "http_status": rec["status"],
        "http_ms": round(http_ms, 2),
        "http_error": rec["error"],
        "confirmed": False,
        "latency_ms": None,
        "polls": 0,
        "state_after": None,
    }
    if not rec["ok"]:
        out["error"] = "Lệnh /relay thất bại: %s" % (rec["error"] or "HTTP %s" % rec["status"])
        return out

    deadline = time.perf_counter() + timeout_s
    last_state = None
    while time.perf_counter() < deadline:
        state, _ = dev.get_state()
        out["polls"] += 1
        if state is not None:
            last_state = state
            relays = state.get("r") or []
            if len(relays) == 3 and int(relays[channel]) == on:
                out["confirmed"] = True
                out["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                out["state_after"] = {"r": relays, "auto": state.get("auto"),
                                      "n": state.get("n")}
                return out
        time.sleep(poll_s)

    out["error"] = ("Không xác nhận được relay %d = %d trong %.1f s"
                    % (channel, on, timeout_s))
    if last_state is not None:
        out["last_state"] = {"r": last_state.get("r"), "auto": last_state.get("auto")}
    return out


def test_c_relays(dev):
    res = {"name": "C. Điều khiển relay", "passed": False, "issues": []}
    mode_rec = dev.request("POST", "/mode?auto=0")
    time.sleep(0.2)
    state, _ = dev.get_state()
    res["mode"] = {
        "http_ok": mode_rec["ok"],
        "http_status": mode_rec["status"],
        "auto_after": state.get("auto") if state else None,
    }
    if state is None or state.get("auto") is not False:
        res["issues"].append("Không chuyển được sang chế độ thủ công (auto=0).")
        res["error"] = "Thiết bị không ở chế độ thủ công; bỏ qua kiểm thử relay."
        return res

    if state.get("r") and any(int(x) == 1 for x in state["r"]):
        res["issues"].append("Trước khi test, có relay đang bật: r=%s." % state["r"])

    channels = []
    for ch in range(3):
        entry = {"channel": ch, "on": relay_action(dev, ch, 1),
                 "off": relay_action(dev, ch, 0)}
        channels.append(entry)
        if not entry["on"]["confirmed"]:
            res["issues"].append("Kênh %d không xác nhận được BẬT." % ch)
        if not entry["off"]["confirmed"]:
            res["issues"].append("Kênh %d không xác nhận được TẮT." % ch)

    res["channels"] = channels
    res["all_confirmed"] = all(c["on"]["confirmed"] and c["off"]["confirmed"]
                               for c in channels)
    lat = [c[k]["latency_ms"] for c in channels for k in ("on", "off")
           if c[k]["latency_ms"] is not None]
    res["latency_ms"] = stats_block(lat)
    if lat and max(lat) > 2000:
        res["issues"].append("Độ trễ xác nhận relay lớn nhất %.0f ms." % max(lat))
    res["passed"] = res["all_confirmed"]
    res["note"] = ("Độ trễ = từ lúc gửi lệnh POST đến lúc /state trả về đúng "
                   "trạng thái; có tính cả thời gian chờ giữa các lần poll (20 ms).")
    return res


# --------------------------------------------------------------------------
# D. Sĩ số
# --------------------------------------------------------------------------
def headcount_set(dev, value, timeout_s=3.0):
    t0 = time.perf_counter()
    rec = dev.request("POST", "/headcount?n=%d" % value)
    http_ms = (time.perf_counter() - t0) * 1000.0
    out = {"sent": value, "http_ok": rec["ok"], "http_status": rec["status"],
           "http_ms": round(http_ms, 2), "http_error": rec["error"],
           "read_back": None, "confirmed": False, "latency_ms": None}
    if not rec["ok"]:
        out["error"] = "Lệnh /headcount thất bại: %s" % (rec["error"] or rec["status"])
        return out
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        state, _ = dev.get_state()
        if state is not None:
            out["read_back"] = state.get("n")
            if state.get("n") == value:
                out["confirmed"] = True
                out["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                return out
        time.sleep(0.05)
    out["error"] = "Đọc lại /state không thấy n=%d" % value
    return out


def test_d_headcount(dev):
    res = {"name": "D. Đồng bộ sĩ số", "passed": False, "issues": []}
    results = []
    for value in (0, 1, 3, 5):
        results.append(headcount_set(dev, value))
    res["cases"] = results
    res["all_confirmed"] = all(r["confirmed"] for r in results)
    res["latency_ms"] = stats_block([r["latency_ms"] for r in results])
    for r in results:
        if not r["confirmed"]:
            res["issues"].append(
                "n=%d không xác nhận được (đọc lại: %r)."
                % (r["sent"], r["read_back"]))
    res["passed"] = res["all_confirmed"]
    return res


# --------------------------------------------------------------------------
# E. Ngưỡng cấu hình
# --------------------------------------------------------------------------
def read_config_state(dev):
    state, rec = dev.get_state()
    if state is None:
        return None, rec
    return {k: state.get(k) for k in CONFIG_KEYS}, rec


def config_matches(left, right, tol=0.011):
    diffs = {}
    for key in CONFIG_KEYS:
        try:
            delta = abs(float(left[key]) - float(right[key]))
        except (TypeError, ValueError, KeyError):
            return False, {key: "giá trị không hợp lệ"}
        if delta > tol:
            diffs[key] = {"expected": right[key], "actual": left[key]}
    return (not diffs), diffs


def test_e_config(dev):
    res = {"name": "E. Cấu hình ngưỡng", "passed": False, "issues": []}
    original, rec = read_config_state(dev)
    if original is None:
        res["error"] = "Không đọc được ngưỡng hiện tại: %s" % rec["error"]
        res["issues"].append(res["error"])
        return res
    res["original"] = original

    write_rec = write_config(dev, TEST_CONFIG)
    res["write"] = {"http_ok": write_rec["ok"], "http_status": write_rec["status"],
                    "http_ms": write_rec["ms"], "body": write_rec["body"][:200],
                    "config": TEST_CONFIG, "error": write_rec["error"]}
    if not write_rec["ok"]:
        res["issues"].append("Ghi ngưỡng thử thất bại: %s"
                             % (write_rec["error"] or write_rec["status"]))

    time.sleep(0.3)
    after_write, _ = read_config_state(dev)
    res["after_write"] = after_write
    write_ok = False
    if after_write is not None:
        write_ok, write_diffs = config_matches(after_write, TEST_CONFIG)
        res["write_diffs"] = write_diffs
        if not write_ok:
            res["issues"].append("Đọc lại sau khi ghi không khớp bộ ngưỡng thử.")
    else:
        res["issues"].append("Không đọc lại được ngưỡng sau khi ghi.")

    restore_rec = write_config(dev, original)
    res["restore"] = {"http_ok": restore_rec["ok"],
                      "http_status": restore_rec["status"],
                      "http_ms": restore_rec["ms"], "error": restore_rec["error"]}
    if not restore_rec["ok"]:
        res["issues"].append("Khôi phục ngưỡng ban đầu thất bại: %s"
                             % (restore_rec["error"] or restore_rec["status"]))

    time.sleep(0.3)
    after_restore, _ = read_config_state(dev)
    res["after_restore"] = after_restore
    restore_ok = False
    if after_restore is not None:
        restore_ok, restore_diffs = config_matches(after_restore, original)
        res["restore_diffs"] = restore_diffs
        if not restore_ok:
            res["issues"].append("Ngưỡng sau khôi phục KHÔNG khớp ban đầu.")
    else:
        res["issues"].append("Không đọc lại được ngưỡng sau khôi phục.")

    res["passed"] = bool(write_ok and restore_ok)
    return res


# --------------------------------------------------------------------------
# F. Còi
# --------------------------------------------------------------------------
def test_f_buzzer(dev):
    res = {"name": "F. Còi", "passed": False, "issues": []}
    rec = dev.request("POST", "/beep?ms=200&times=2")
    res["request"] = {"method": "POST", "path": "/beep?ms=200&times=2",
                      "http_ok": rec["ok"], "status": rec["status"],
                      "ms": rec["ms"], "body": rec["body"][:200],
                      "error": rec["error"]}
    time.sleep(0.5)
    state, srec = dev.get_state()
    res["device_responsive_after"] = state is not None
    if state is None:
        res["issues"].append("Sau khi gọi còi, /state không phản hồi: %s" % srec["error"])
    if not rec["ok"]:
        res["issues"].append("Gọi /beep thất bại: %s" % (rec["error"] or rec["status"]))
    res["passed"] = bool(rec["ok"] and state is not None)
    return res


# --------------------------------------------------------------------------
# G. Chế độ tự động + thời gian chờ
# --------------------------------------------------------------------------
def test_g_auto_mode(dev):
    res = {"name": "G. Chế độ tự động", "passed": False, "issues": []}
    state, rec = dev.get_state()
    if state is None:
        res["error"] = "Không đọc được /state: %s" % rec["error"]
        res["issues"].append(res["error"])
        return res

    original = build_config(state)
    res["original_config"] = dict(original)

    mode_rec = dev.request("POST", "/mode?auto=1")
    res["mode_set"] = {"http_ok": mode_rec["ok"], "status": mode_rec["status"]}
    time.sleep(0.2)

    hc_rec = dev.request("POST", "/headcount?n=5")
    res["headcount_set"] = {"http_ok": hc_rec["ok"], "status": hc_rec["status"]}
    time.sleep(0.3)

    chosen = None
    attempts = []
    for label, override in (("fan", G_FAN_OVERRIDE), ("light", G_LIGHT_OVERRIDE)):
        cfg = build_config(original, override)
        cfg["wait"] = 5
        write_rec = write_config(dev, cfg)
        time.sleep(1.0)
        state, _ = dev.get_state()
        relays = state.get("r") if state else None
        attempts.append({"strategy": label,
                         "config": {k: cfg[k] for k in CONFIG_KEYS},
                         "http_ok": write_rec["ok"],
                         "http_status": write_rec["status"],
                         "relays": relays})
        if write_rec["ok"] and relays and any(int(x) == 1 for x in relays):
            chosen = (label, cfg, relays)
            break
    res["force_attempts"] = attempts
    res["strategy"] = chosen[0] if chosen else None

    if chosen is None:
        res["issues"].append(
            "Không bật được relay nào ở chế độ tự động để đo thời gian chờ "
            "(cảm biến có thể không valid).")
        n0_rec = dev.request("POST", "/headcount?n=0")
        time.sleep(1.0)
        state, _ = dev.get_state()
        res["not_meaningful"] = True
        res["relays_after_n0"] = state.get("r") if state else None
        res["n0_http_ok"] = n0_rec["ok"]
        _restore_g(dev, original, res)
        return res

    label, cfg, relays_before = chosen
    res["relays_before_n0"] = relays_before
    wait_s = int(cfg["wait"])

    t0 = time.perf_counter()
    n0_rec = dev.request("POST", "/headcount?n=0")
    res["n0_command"] = {"http_ok": n0_rec["ok"], "status": n0_rec["status"],
                         "ms": n0_rec["ms"]}
    if not n0_rec["ok"]:
        res["issues"].append("Gửi n=0 thất bại.")

    still_on_at = None
    off_at = None
    timeline = []
    deadline = t0 + wait_s + 8.0
    while time.perf_counter() < deadline:
        elapsed = time.perf_counter() - t0
        state, _ = dev.get_state()
        if state is not None:
            relays = state.get("r") or []
            on_now = [i for i in range(3) if i < len(relays) and int(relays[i]) == 1]
            timeline.append({"t_s": round(elapsed, 2), "r": relays})
            if on_now and still_on_at is None and elapsed >= 0.5:
                still_on_at = elapsed
            if not on_now:
                off_at = elapsed
                break
        time.sleep(0.2)

    res["timeline"] = timeline[-40:]
    res["still_on_at_s"] = round(still_on_at, 2) if still_on_at else None
    res["off_at_s"] = round(off_at, 2) if off_at is not None else None
    res["wait_s"] = wait_s
    res["expected_off_window_s"] = [wait_s, wait_s + READ_INTERVAL_MS / 1000.0 + 2.0]

    if off_at is None:
        res["issues"].append("Sau %.0f s kể từ n=0, relay vẫn chưa tắt hết."
                             % (wait_s + 8))
    elif off_at < wait_s * 0.8:
        res["issues"].append("Relay tắt quá sớm (%.2f s < wait=%d s)."
                             % (off_at, wait_s))
    if still_on_at is None:
        res["issues"].append("Không quan sát được relay còn bật trong thời gian chờ.")

    restore_ok = _restore_g(dev, original, res)
    res["passed"] = bool(
        off_at is not None
        and off_at >= wait_s * 0.8
        and off_at <= wait_s + READ_INTERVAL_MS / 1000.0 + 2.5
        and restore_ok
    )
    return res


def _restore_g(dev, original, res):
    """Khôi phục ngưỡng + wait cho nhóm G."""
    ok = True
    rec = write_config(dev, original)
    res["restore_g"] = {"http_ok": rec["ok"], "status": rec["status"],
                        "error": rec["error"]}
    ok = ok and rec["ok"]
    time.sleep(0.3)
    state, _ = dev.get_state()
    if state is None:
        ok = False
    else:
        cfg_now = {k: state.get(k) for k in CONFIG_KEYS}
        same, diffs = config_matches(cfg_now, original)
        res["restore_g"]["verified"] = same
        res["restore_g"]["diffs"] = diffs
        ok = ok and same
        res["auto_after_g"] = state.get("auto")
    return ok


# --------------------------------------------------------------------------
# Khôi phục trạng thái ban đầu
# --------------------------------------------------------------------------
def restore_device(dev, initial):
    out = {"steps": [], "ok": True, "verified": {}}

    def step(name, ok, detail=None):
        out["steps"].append({"step": name, "ok": bool(ok), "detail": detail})
        if not ok:
            out["ok"] = False
        return bool(ok)

    state, rec = dev.get_state()
    if state is None:
        step("Đọc /state để khôi phục", False, rec.get("error"))
        out["ok"] = False
        return out

    step("Đọc /state để khôi phục", True)

    # 1) Về thủ công để điều khiển được relay
    if state.get("auto"):
        rec = dev.request("POST", "/mode?auto=0")
        state, _ = dev.get_state()
        step("Tạm chuyển chế độ thủ công", rec["ok"] and state is not None
             and state.get("auto") is False,
             {"http": rec["status"], "auto": state.get("auto") if state else None})
    else:
        step("Tạm chuyển chế độ thủ công", True, "đã ở thủ công")

    # 2) Tắt cả 3 relay trước khi khôi phục
    relay_ok = True
    for ch in range(3):
        rec = dev.request("POST", "/relay?i=%d&on=0" % ch)
        relay_ok = relay_ok and rec["ok"]
    time.sleep(0.2)
    state, _ = dev.get_state()
    step("Tắt cả 3 relay", relay_ok and state is not None
         and state.get("r") == [0, 0, 0],
         {"r": state.get("r") if state else None})

    # 3) Khôi phục ngưỡng + wait
    cfg = build_config(initial)
    rec = write_config(dev, cfg)
    time.sleep(0.3)
    state, _ = dev.get_state()
    same = False
    diffs = {}
    if state is not None:
        same, diffs = config_matches({k: state.get(k) for k in CONFIG_KEYS}, cfg)
    step("Khôi phục ngưỡng + wait", rec["ok"] and same,
         {"http": rec["status"], "diffs": diffs})

    # 4) Khôi phục sĩ số
    n_target = int(initial.get("n") or 0)
    rec = dev.request("POST", "/headcount?n=%d" % n_target)
    time.sleep(0.2)
    state, _ = dev.get_state()
    step("Khôi phục sĩ số n=%d" % n_target,
         rec["ok"] and state is not None and state.get("n") == n_target,
         {"http": rec["status"], "n": state.get("n") if state else None})

    # 5) Khôi phục chế độ auto
    auto_target = 1 if initial.get("auto") else 0
    rec = dev.request("POST", "/mode?auto=%d" % auto_target)
    time.sleep(0.3)
    state, _ = dev.get_state()
    step("Khôi phục chế độ auto=%d" % auto_target,
         rec["ok"] and state is not None
         and bool(state.get("auto")) == bool(auto_target),
         {"http": rec["status"], "auto": state.get("auto") if state else None})

    # 6) Nếu ban đầu là thủ công, khôi phục đúng trạng thái relay ban đầu
    if not initial.get("auto"):
        target_relays = initial.get("r") or [0, 0, 0]
        relay_ok = True
        for ch in range(3):
            want = int(target_relays[ch]) if ch < len(target_relays) else 0
            rec = dev.request("POST", "/relay?i=%d&on=%d" % (ch, want))
            relay_ok = relay_ok and rec["ok"]
        time.sleep(0.3)
        state, _ = dev.get_state()
        step("Khôi phục trạng thái relay ban đầu", relay_ok and state is not None
             and state.get("r") == target_relays,
             {"r": state.get("r") if state else None, "target": target_relays})

    # 7) Xác minh tổng thể
    time.sleep(0.5)
    state, _ = dev.get_state()
    out["final_state"] = state
    if state is None:
        out["ok"] = False
        return out
    ver = {}
    ver["auto"] = (bool(state.get("auto")) == bool(initial.get("auto")))
    ver["n"] = (state.get("n") == initial.get("n"))
    cfg_same, cfg_diffs = config_matches({k: state.get(k) for k in CONFIG_KEYS},
                                         build_config(initial))
    ver["config"] = cfg_same
    ver["config_diffs"] = cfg_diffs
    if not initial.get("auto"):
        ver["relays"] = (state.get("r") == (initial.get("r") or [0, 0, 0]))
    else:
        ver["relays"] = None  # chế độ tự động: thiết bị tự điều khiển relay
        ver["relays_note"] = "auto=1: relay do firmware tự điều khiển, không so sánh."
    out["verified"] = ver
    if not all(ver[k] is True for k in ("auto", "n", "config")):
        out["ok"] = False
    return out


# --------------------------------------------------------------------------
# Tổng hợp
# --------------------------------------------------------------------------
def build_summary(report):
    tests = report.get("tests", {})
    total = len(tests)
    passed = sum(1 for t in tests.values() if t.get("passed"))
    failed = [k for k, t in tests.items() if not t.get("passed")]
    cleanup = report.get("cleanup") or {}
    cleanup_ok = bool(cleanup.get("ok"))
    overall = (passed == total) and cleanup_ok and total > 0
    return {
        "total_groups": total,
        "passed_groups": passed,
        "failed_groups": failed,
        "cleanup_ok": cleanup_ok,
        "overall_pass": overall,
        "verdict": ("ĐẠT toàn bộ" if overall else "CÓ NHÓM KHÔNG ĐẠT"),
    }


def collect_issues(report):
    issues = []
    for key, test in report.get("tests", {}).items():
        for msg in test.get("issues", []) or []:
            issues.append("[%s] %s" % (key, msg))
        if test.get("error"):
            issues.append("[%s] LỖI: %s" % (key, test["error"]))
    cleanup = report.get("cleanup") or {}
    if cleanup and not cleanup.get("ok"):
        for st in cleanup.get("steps", []):
            if not st.get("ok"):
                issues.append("[Khôi phục] %s" % st.get("step"))
        ver = cleanup.get("verified", {})
        if ver.get("config") is False:
            issues.append("[Khôi phục] Ngưỡng sau khôi phục không khớp ban đầu")
        if ver.get("auto") is False:
            issues.append("[Khôi phục] Chế độ auto không khớp ban đầu")
    return issues


def md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(out)


def build_markdown(report, paths):
    meta = report["meta"]
    summary = report["summary"]
    tests = report["tests"]
    init = report.get("initial_state") or {}
    fin = report.get("final_state") or {}
    lines = []
    add = lines.append

    add("# Kết quả kiểm thử phần cứng — Hệ thống quản lý lớp học thông minh")
    add("")
    add("- **Thời điểm bắt đầu:** %s" % meta["started_at"])
    add("- **Thời điểm kết thúc:** %s" % meta["finished_at"])
    add("- **Thời lượng:** %.1f s" % meta["duration_s"])
    add("- **Thiết bị:** ESP32 DevKit + SHT31 + 3 relay + còi")
    add("- **Địa chỉ kiểm thử:** `%s` (IP %s)" % (meta["base_url"], meta["ip"]))
    add("- **Xác thực:** HTTP Basic `%s`" % meta["auth_user"])
    add("- **Đo B–G qua:** `%s` (tách khỏi chi phí phân giải tên .local)"
        % meta.get("measure_base", "?"))
    add("- **Kết quả tổng:** **%d/%d nhóm đạt** — %s"
        % (summary["passed_groups"], summary["total_groups"],
           "ĐẠT" if summary["overall_pass"] else "CHƯA ĐẠT"))
    add("")
    add("## 0. Trạng thái thiết bị trước khi test")
    add("")
    add(md_table(
        ["Thông số", "Giá trị"],
        [["Chế độ", "tự động" if init.get("auto") else "thủ công"],
         ["Sĩ số n", fnum(init.get("n"))],
         ["Nhiệt độ", "%s °C" % fnum(init.get("temp"))],
         ["Độ ẩm", "%s %%" % fnum(init.get("hum"))],
         ["Ánh sáng", "%s lux" % fnum(init.get("lux"))],
         ["valid", fnum(init.get("valid"))],
         ["Relay r[3]", fnum(init.get("r"))],
         ["Ngưỡng sáng (lon/loff)",
          "%s / %s lux" % (fnum(init.get("lon")), fnum(init.get("loff")))],
         ["Ngưỡng quạt (fon/foff)",
          "%s / %s °C" % (fnum(init.get("fon")), fnum(init.get("foff")))],
         ["Ngưỡng điều hoà (con/coff)",
          "%s / %s °C" % (fnum(init.get("con")), fnum(init.get("coff")))],
         ["wait", "%s s" % fnum(init.get("wait"), 0)]]))
    add("")

    a = tests.get("A", {})
    add("## A. Kết nối và mDNS")
    add("")
    mdns = a.get("mdns") or {}
    ip = a.get("ip") or {}
    mlat = mdns.get("latency_ms") or {}
    ilat = ip.get("latency_ms") or {}
    add("Gọi `GET /state` %d lần liên tiếp cho mỗi đích." % (a.get("attempts", 0)))
    add("")
    add(md_table(
        ["Chỉ số", "Qua tên mDNS `%s`" % MDNS_HOST,
         "Qua IP `%s`" % DEVICE_IP],
        [["Số lần gọi", mdns.get("attempts"), ip.get("attempts")],
         ["Thành công",
          "%s (%.1f%%)" % (mdns.get("success"),
                           (mdns.get("success_rate") or 0) * 100),
          "%s (%.1f%%)" % (ip.get("success"),
                           (ip.get("success_rate") or 0) * 100)],
         ["Thời gian phản hồi trung bình (ms)",
          fnum(mlat.get("mean"), 1), fnum(ilat.get("mean"), 1)],
         ["Nhỏ nhất (ms)", fnum(mlat.get("min"), 1), fnum(ilat.get("min"), 1)],
         ["Lớn nhất (ms)", fnum(mlat.get("max"), 1), fnum(ilat.get("max"), 1)],
         ["Độ lệch chuẩn (ms)", fnum(mlat.get("stdev"), 1),
          fnum(ilat.get("stdev"), 1)]]))
    add("")
    rlat = (a.get("resolve") or {}).get("latency_ms") or {}
    rsamples = (a.get("resolve") or {}).get("samples") or []
    rserve = [s for s in rsamples if s.get("ok")]
    add("Phân giải tên `%s` trên máy chạy test: trung bình %s ms/lần "
        "(%d/%d lần thành công, địa chỉ %s)."
        % (MDNS_HOST, fnum(rlat.get("mean"), 1), len(rserve), len(rsamples),
           (rserve[0].get("addr") if rserve else "?")))
    add("")
    if a.get("overhead_ms") is not None:
        add("> Chênh lệch mDNS so với IP: khoảng **%s ms** mỗi lần gọi. Đây là "
            "chi phí phân giải tên của máy chạy test, không phải độ trễ của "
            "thiết bị; các nhóm B–G vì vậy đo trực tiếp qua IP."
            % fnum(a.get("overhead_ms"), 0))
        add("")
    b = tests.get("B", {})
    add("## B. Cảm biến (30 mẫu trong 60 giây)")
    add("")
    add("Thực tế: %d mẫu trong %.1f s; %d/%d mẫu `valid=true` (%.1f%%)."
        % (b.get("actual_samples", 0), b.get("window_s", 0),
           b.get("valid_true", 0), b.get("actual_samples", 0),
           (b.get("valid_ratio") or 0) * 100))
    add("")
    rows = []
    for key, label, unit, nd in (("temp", "Nhiệt độ", "°C", 2),
                                 ("hum", "Độ ẩm", "%", 2),
                                 ("lux", "Ánh sáng", "lux", 2)):
        blk = b.get(key) or {}
        rows.append([label, unit,
                     fnum(blk.get("mean"), nd), fnum(blk.get("stdev"), nd),
                     fnum(blk.get("min"), nd), fnum(blk.get("max"), nd),
                     blk.get("n", 0)])
    add(md_table(["Đại lượng", "Đơn vị", "Trung bình", "Độ lệch chuẩn",
                  "Nhỏ nhất", "Lớn nhất", "Số mẫu"], rows))
    add("")
    for note in (b.get("notes") or []):
        add("- %s" % note)
    if b.get("notes"):
        add("")

    c = tests.get("C", {})
    add("## C. Điều khiển relay (chế độ thủ công)")
    add("")
    add("Mỗi kênh: gửi lệnh bật, đọc lại `/state` tới khi `r[i]=1`, rồi tắt "
        "và xác nhận `r[i]=0`. Độ trễ tính từ lúc gửi lệnh tới lúc xác nhận.")
    add("")
    rows = []
    for ch in c.get("channels", []):
        for action in ("on", "off"):
            r = ch[action]
            rows.append([
                "Kênh %d" % ch["channel"],
                "BẬT" if action == "on" else "TẮT",
                "%s (HTTP %s)" % ("OK" if r.get("http_ok") else "LỖI",
                                  r.get("http_status")),
                fnum(r.get("http_ms"), 1),
                fnum(r.get("latency_ms"), 1) if r.get("confirmed") else "—",
                "có" if r.get("confirmed") else "KHÔNG",
            ])
    add(md_table(["Kênh", "Lệnh", "Phản hồi HTTP", "Thời gian HTTP (ms)",
                  "Độ trễ xác nhận (ms)", "Xác nhận"], rows))
    add("")
    clat = c.get("latency_ms") or {}
    if clat:
        add("Độ trễ xác nhận relay: trung bình %s ms, nhỏ nhất %s ms, "
            "lớn nhất %s ms."
            % (fnum(clat.get("mean"), 1), fnum(clat.get("min"), 1),
               fnum(clat.get("max"), 1)))
        add("")

    d = tests.get("D", {})
    add("## D. Đồng bộ sĩ số")
    add("")
    rows = []
    for case in d.get("cases", []):
        rows.append([case.get("sent"), fnum(case.get("read_back")),
                     "có" if case.get("confirmed") else "KHÔNG",
                     fnum(case.get("http_ms"), 1),
                     fnum(case.get("latency_ms"), 1)
                     if case.get("confirmed") else "—"])
    add(md_table(["Gửi n", "Đọc lại n", "Khớp", "HTTP (ms)",
                  "Độ trễ xác nhận (ms)"], rows))
    add("")

    e = tests.get("E", {})
    add("## E. Cấu hình ngưỡng")
    add("")
    orig = e.get("original") or {}
    written = (e.get("write") or {}).get("config") or {}
    after_write = e.get("after_write") or {}
    after_restore = e.get("after_restore") or {}
    labels = {"lon": "lon (lux)", "loff": "loff (lux)",
              "fon": "fon (°C)", "foff": "foff (°C)",
              "con": "con (°C)", "coff": "coff (°C)", "wait": "wait (s)"}
    rows = []
    for key in CONFIG_KEYS:
        rows.append([labels[key], fnum(orig.get(key)), fnum(written.get(key)),
                     fnum(after_write.get(key)), fnum(after_restore.get(key))])
    add(md_table(["Tham số", "Ban đầu", "Bộ ghi thử", "Đọc lại sau khi ghi",
                  "Sau khôi phục"], rows))
    add("")

    f = tests.get("F", {})
    freq = f.get("request") or {}
    add("## F. Còi")
    add("")
    add(md_table(["Nội dung", "Giá trị"],
                 [["Lệnh", "`POST /beep?ms=200&times=2`"],
                  ["Mã HTTP", freq.get("status")],
                  ["Thời gian phản hồi", "%s ms" % fnum(freq.get("ms"), 1)],
                  ["Nội dung trả về", "`%s`" % (freq.get("body") or "(rỗng)")],
                  ["Thiết bị còn phản hồi sau đó",
                   fnum(f.get("device_responsive_after"))]]))
    add("")

    g = tests.get("G", {})
    add("## G. Chế độ tự động và thời gian chờ")
    add("")
    if g.get("not_meaningful"):
        add("Không bật được relay nào ở chế độ tự động nên không đo được thời "
            "gian chờ; đã ghi nhận và khôi phục cấu hình.")
    else:
        add("- Cách tạo điều kiện: %s" % (
            "hạ ngưỡng quạt (fon=20 °C, foff=19,5 °C)"
            if g.get("strategy") == "fan"
            else "nâng ngưỡng ánh sáng (lon=54000, loff=54500 lux)"))
        add("- `wait` tạm thời: **%s s**" % g.get("wait_s"))
        add("- Relay trước khi gửi n=0: `%s`" % (g.get("relays_before_n0")))
        add("- Còn bật tại t = %s s; tắt hết tại t = **%s s** sau lệnh `n=0`"
            % (fnum(g.get("still_on_at_s"), 2), fnum(g.get("off_at_s"), 2)))
        add("- Khoảng kỳ vọng: %s–%s s (wait + chu kỳ đọc cảm biến 2 s)"
            % (fnum((g.get("expected_off_window_s") or [0, 0])[0], 1),
               fnum((g.get("expected_off_window_s") or [0, 0])[1], 1)))
        add("- Khôi phục cấu hình sau test: %s"
            % ("ĐẠT" if (g.get("restore_g") or {}).get("verified") else "KHÔNG ĐẠT"))
    add("")

    add("## Tổng hợp")
    add("")
    rows = []
    for key in sorted(tests.keys()):
        test = tests[key]
        rows.append([test.get("name", key),
                     "ĐẠT" if test.get("passed") else "KHÔNG ĐẠT",
                     "; ".join(test.get("issues", []) or []) or "—"])
    add(md_table(["Nhóm", "Kết quả", "Ghi chú"], rows))
    add("")
    issues = report.get("issues") or []
    add("## Bất thường / lưu ý")
    add("")
    if issues:
        for item in issues:
            add("- %s" % item)
    else:
        add("- Không phát hiện bất thường.")
    add("")
    add("## Khôi phục trạng thái thiết bị")
    add("")
    rows = []
    cleanup = report.get("cleanup") or {}
    for st in cleanup.get("steps", []):
        rows.append([st.get("step"),
                     "OK" if st.get("ok") else "LỖI",
                     json.dumps(st.get("detail"), ensure_ascii=False)])
    add(md_table(["Bước", "Kết quả", "Chi tiết"], rows))
    add("")
    add("- Trạng thái cuối: auto=%s, n=%s, wait=%s, r=%s"
        % (fnum(fin.get("auto")), fnum(fin.get("n")),
           fnum(fin.get("wait"), 0), fnum(fin.get("r"))))
    add("")
    add("## Tệp số liệu")
    add("")
    add("- JSON (số liệu thô + tóm tắt): `%s`" % os.path.basename(paths["json"]))
    add("- CSV (mẫu cảm biến): `%s`" % os.path.basename(paths["csv"]))
    add("")
    add("*Sinh tự động bởi `tests/hardware_test.py` phiên bản %s — "
        "toàn bộ số liệu lấy trực tiếp từ thiết bị, không chỉnh sửa.*"
        % SCRIPT_VERSION)
    add("")
    return "\n".join(lines)


def write_outputs(report, stamp):
    os.makedirs(RESULTS_DIR, exist_ok=True)
    json_path = os.path.join(RESULTS_DIR, "hardware_test_%s.json" % stamp)
    csv_path = os.path.join(RESULTS_DIR, "hardware_test_%s.csv" % stamp)
    md_path = os.path.join(RESULTS_DIR, "hardware_test_%s.md" % stamp)
    paths = {"json": json_path, "csv": csv_path, "md": md_path}

    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    samples = ((report.get("tests") or {}).get("B") or {}).get("samples", [])
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["sample", "timestamp", "elapsed_s", "temp_c", "hum_pct",
                         "lux_lx", "valid", "auto", "n", "r0", "r1", "r2",
                         "response_ms"])
        for s in samples:
            relays = s.get("r") or [None, None, None]
            relays = (list(relays) + [None, None, None])[:3]
            writer.writerow([
                s.get("i"), s.get("at"), s.get("elapsed_s"),
                "" if s.get("temp") is None else "%.2f" % s["temp"],
                "" if s.get("hum") is None else "%.2f" % s["hum"],
                "" if s.get("lux") is None else "%.2f" % s["lux"],
                "" if s.get("valid") is None else int(bool(s["valid"])),
                "" if s.get("auto") is None else int(bool(s["auto"])),
                "" if s.get("n") is None else s["n"],
                relays[0], relays[1], relays[2],
                s.get("ms"),
            ])

    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(build_markdown(report, paths))

    return paths


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def print_short_summary(report, paths):
    print("")
    print("=== KẾT QUẢ KIỂM THỬ PHẦN CỨNG ===")
    meta = report["meta"]
    print("Thiết bị : %s (%s)" % (meta["base_url"], meta["ip"]))
    print("Thời gian: %s  (%.1f s)" % (meta["started_at"], meta["duration_s"]))
    a = report["tests"].get("A", {})
    mdns = a.get("mdns") or {}
    ip = a.get("ip") or {}
    mlat = mdns.get("latency_ms") or {}
    ilat = ip.get("latency_ms") or {}
    print("A. Kết nối  : %s — mDNS %d/%d (TB %.1f ms) | IP %d/%d (TB %.1f ms)"
          % ("ĐẠT" if a.get("passed") else "KHÔNG ĐẠT",
             mdns.get("success", 0), mdns.get("attempts", 0),
             mlat.get("mean", 0), ip.get("success", 0), ip.get("attempts", 0),
             ilat.get("mean", 0)))
    b = report["tests"].get("B", {})
    t, h, l = b.get("temp") or {}, b.get("hum") or {}, b.get("lux") or {}
    print("B. Cảm biến  : %s — T %.2f °C, RH %.2f %%, lux %.1f; valid %.0f%%"
          % ("ĐẠT" if b.get("passed") else "KHÔNG ĐẠT",
             t.get("mean", 0), h.get("mean", 0), l.get("mean", 0),
             (b.get("valid_ratio") or 0) * 100))
    c = report["tests"].get("C", {})
    clat = c.get("latency_ms") or {}
    print("C. Relay     : %s — độ trễ xác nhận TB %.1f ms (max %.1f)"
          % ("ĐẠT" if c.get("passed") else "KHÔNG ĐẠT",
             clat.get("mean", 0), clat.get("max", 0)))
    d = report["tests"].get("D", {})
    print("D. Sĩ số     : %s" % ("ĐẠT" if d.get("passed") else "KHÔNG ĐẠT"))
    e = report["tests"].get("E", {})
    print("E. Ngưỡng    : %s" % ("ĐẠT" if e.get("passed") else "KHÔNG ĐẠT"))
    f = report["tests"].get("F", {})
    print("F. Còi       : %s — HTTP %s"
          % ("ĐẠT" if f.get("passed") else "KHÔNG ĐẠT",
             (f.get("request") or {}).get("status")))
    g = report["tests"].get("G", {})
    print("G. Tự động   : %s — tắt sau %s s (wait=%s s)"
          % ("ĐẠT" if g.get("passed") else "KHÔNG ĐẠT",
             fnum(g.get("off_at_s")), g.get("wait_s")))
    s = report["summary"]
    print("TỔNG: %d/%d nhóm đạt — %s"
          % (s["passed_groups"], s["total_groups"], s["verdict"]))
    if s["failed_groups"]:
        print("Nhóm lỗi: %s" % ", ".join(s["failed_groups"]))
    print("Tệp JSON: %s" % paths["json"])
    print("Tệp CSV : %s" % paths["csv"])
    print("Tệp MD  : %s" % paths["md"])


def main():
    started_wall = time.time()
    started_at = iso_now()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(RESULTS_DIR, exist_ok=True)

    report = {
        "meta": {
            "script": "tests/hardware_test.py",
            "version": SCRIPT_VERSION,
            "started_at": started_at,
            "finished_at": None,
            "duration_s": None,
            "base_url": "http://%s" % MDNS_HOST,
            "ip": DEVICE_IP,
            "auth_user": WEB_USER,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        },
        "initial_state": None,
        "tests": {},
        "cleanup": None,
        "final_state": None,
        "summary": {},
        "issues": [],
        "http_log": {},
    }

    dev = Device()
    initial_state, probe = dev.get_state()

    if initial_state is None:
        # Không kết nối được: thử IP một lần nữa trước khi kết luận
        dev.use_ip()
        initial_state, probe = dev.get_state()

    if initial_state is None:
        report["connection_error"] = {
            "target_mdns": "http://%s/state" % MDNS_HOST,
            "target_ip": "http://%s/state" % DEVICE_IP,
            "error": probe.get("error"),
            "status": probe.get("status"),
            "message": ("Không kết nối được tới thiết bị. Kiểm tra nguồn, Wi-Fi "
                        "và địa chỉ IP %s." % DEVICE_IP),
        }
        report["meta"]["finished_at"] = iso_now()
        report["meta"]["duration_s"] = round(time.time() - started_wall, 2)
        report["summary"] = {"total_groups": 0, "passed_groups": 0,
                             "failed_groups": [], "cleanup_ok": False,
                             "overall_pass": False,
                             "verdict": "KHÔNG KẾT NỐI ĐƯỢC THIẾT BỊ"}
        report["issues"] = ["Không kết nối được thiết bị: %s" % probe.get("error")]
        report["meta"]["base_url"] = dev.base
        paths = write_outputs(report, stamp)
        print("")
        print("=== KHÔNG KẾT NỐI ĐƯỢC THIẾT BỊ ===")
        print("Đã thử: http://%s/state và http://%s/state" % (MDNS_HOST, DEVICE_IP))
        print("Lỗi cuối: %s" % probe.get("error"))
        print("Đã ghi báo cáo lỗi: %s" % paths["json"])
        return 2

    report["meta"]["base_url"] = dev.base
    report["meta"]["ip"] = initial_state.get("ip") or DEVICE_IP
    report["initial_state"] = snapshot(initial_state)

    def run(key, fn):
        t0 = time.perf_counter()
        try:
            result = fn()
        except Exception as exc:
            result = {"name": key, "passed": False,
                      "error": "%s: %s" % (type(exc).__name__, exc),
                      "issues": ["Ngoại lệ khi chạy nhóm %s" % key]}
        result["duration_s"] = round(time.perf_counter() - t0, 2)
        report["tests"][key] = result
        print("  [%s] %s (%.1f s)"
              % (key, "ĐẠT" if result.get("passed") else "KHÔNG ĐẠT",
                 result["duration_s"]))
        return result

    try:
        run("A", lambda: test_a_connectivity(dev))
        run("B", lambda: test_b_sensors(dev))
        run("C", lambda: test_c_relays(dev))
        run("D", lambda: test_d_headcount(dev))
        run("E", lambda: test_e_config(dev))
        run("F", lambda: test_f_buzzer(dev))
        run("G", lambda: test_g_auto_mode(dev))
    finally:
        cleanup = restore_device(dev, report["initial_state"])
        report["cleanup"] = cleanup
        if cleanup.get("final_state"):
            report["final_state"] = snapshot(cleanup["final_state"])
        # Không đưa toàn bộ state thô vào cleanup cho gọn
        cleanup.pop("final_state", None)

    report["meta"]["base_url"] = "http://%s" % MDNS_HOST
    report["meta"]["measure_base"] = dev.base
    report["meta"]["finished_at"] = iso_now()
    report["meta"]["duration_s"] = round(time.time() - started_wall, 2)
    report["http_log"] = dev.request_summary()
    report["summary"] = build_summary(report)
    report["issues"] = collect_issues(report)

    paths = write_outputs(report, stamp)
    print_short_summary(report, paths)
    return 0 if report["summary"]["overall_pass"] else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
