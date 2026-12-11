"""Điểm khởi chạy Webapp độc lập (Bước 1 - chưa kết nối ESP32) trên mạng Wi-Fi local."""
from __future__ import annotations

import argparse
import os
import signal
import sys

from PyQt6.QtCore import QCoreApplication, QTimer

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from webapp_standalone.runtime import WebappRuntime, get_lan_ips, normalize_web_host
from webapp_standalone.server import EmbeddedWebServer


def main():
    parser = argparse.ArgumentParser(description="Khởi chạy SmartClassroom Webapp độc lập (Bước 1)")
    parser.add_argument("--host", default="0.0.0.0", help="Địa chỉ bind (mặc định: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="Cổng HTTP (mặc định: 8000)")
    parser.add_argument("--db", default=os.path.join(ROOT_DIR, "data", "attendance.db"), help="Đường dẫn tệp SQLite")
    parser.add_argument("--no-cameras", action="store_true", help="Chạy không mở camera (hữu ích khi app desktop đang giữ webcam)")
    args = parser.parse_args()

    # Đảm bảo đường dẫn tương đối (data/photos, models/) trỏ đúng thư mục gốc dự án
    os.chdir(ROOT_DIR)

    qt_app = QCoreApplication(sys.argv)
    runtime = WebappRuntime(db_path=args.db, start_cameras=not args.no_cameras)
    ok_wh, web_host, _ = normalize_web_host(runtime.db.get_setting("web_host", "webapp-smartclassroom.local"))
    if not ok_wh:
        web_host = "webapp-smartclassroom.local"

    web_server = EmbeddedWebServer(
        runtime,
        host=args.host,
        port=args.port,
        mdns_host=web_host,
        log_level="info",
    )
    ok, msg = web_server.start()
    if not ok:
        print(f"Khong khoi chay duoc Webapp LAN: {msg}")
        runtime.shutdown()
        sys.exit(1)

    lan_ips = get_lan_ips()
    print("=" * 64)
    print("SMARTCLASSROOM WEBAPP (DOC LAP)")
    print(f"Truy cap tren may nay : http://127.0.0.1:{args.port}")
    print(f"Ten mien mDNS         : http://{web_host}:{args.port}")
    for ip in lan_ips:
        print(f"Truy cap qua Wi-Fi LAN: http://{ip}:{args.port}")
    if args.no_cameras:
        print("Che do camera         : TAT (--no-cameras)")
    else:
        print("Che do camera         : BAT (Camera Cua & Camera Dem Si So)")
    print("Nhan Ctrl+C de dung may chu.")
    print("=" * 64)

    stop_requested = False

    def _handle_sigint(_sig, _frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_sigint)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sigint)

    watchdog = QTimer()
    watchdog.setInterval(250)

    def _check_exit():
        if stop_requested or not web_server.is_running:
            watchdog.stop()
            web_server.stop()
            runtime.shutdown()
            qt_app.quit()

    watchdog.timeout.connect(_check_exit)
    watchdog.start()

    try:
        qt_app.exec()
    finally:
        web_server.stop()
        runtime.shutdown()


if __name__ == "__main__":
    main()
