"""PyInstaller runtime hook: chạy tại thư mục chứa .exe, bảo vệ stdout/stderr khi không có console và trỏ cache model UniFace nội bộ."""
import os
import sys

if getattr(sys, "frozen", False):
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="ignore")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="ignore")
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    os.chdir(exe_dir)
    meipass_dir = getattr(sys, "_MEIPASS", exe_dir)
    bundled_models = os.path.join(meipass_dir, ".uniface_models")
    if os.path.isdir(bundled_models):
        os.environ.setdefault("UNIFACE_CACHE_DIR", bundled_models)
