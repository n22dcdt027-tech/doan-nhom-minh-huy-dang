# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

project_dir = os.path.abspath(".")

datas = [
    (os.path.join(project_dir, "assets"), "assets"),
    (os.path.join(project_dir, "configs"), "configs"),
    (os.path.join(project_dir, "models"), "models"),
    (os.path.join(project_dir, "webapp_standalone", "templates"), os.path.join("webapp_standalone", "templates")),
    (os.path.join(project_dir, "webapp_standalone", "static"), os.path.join("webapp_standalone", "static")),
]
datas += collect_data_files("uniface")
datas += collect_data_files("ultralytics")

uniface_home = os.path.expanduser(os.path.join("~", ".uniface", "models"))
for onnx_name in ("scrfd_500m.onnx", "arcface_mnet.onnx", "minifasnet_v1se.onnx", "minifasnet_v2.onnx"):
    p = os.path.join(uniface_home, onnx_name)
    if os.path.isfile(p):
        datas.append((p, ".uniface_models"))

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("zeroconf")
    + collect_submodules("uniface")
    + collect_submodules("webapp_standalone")
    + [
        "attendance_logic",
        "camera_worker",
        "db",
        "esp32_bridge",
        "face_engine",
        "multipart",
        "python_multipart",
        "itsdangerous",
        "jinja2",
        "xlsxwriter",
    ]
)

excludes = [
    "PyQt5",
    "PySide2",
    "PySide6",
    "shiboken2",
    "shiboken6",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtWebEngineQuick",
    "tkinter",
    "matplotlib",
    "IPython",
    "jupyter",
    "nbformat",
    "zmq",
    "pytest",
]

a = Analysis(
    ["app.py"],
    pathex=[project_dir],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[os.path.join(project_dir, "rthook_chdir.py")],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SmartClassroom_Release",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SmartClassroom_Release",
)
