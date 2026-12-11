"""FastAPI backend cho Webapp độc lập (Bước 1 - không phụ thuộc ESP32)."""

import io
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
from datetime import date, datetime
from typing import Annotated

import anyio
import cv2
import numpy as np
import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from attendance_logic import ADMIN_AUDIT_ACTION_MAP, format_datetime_str
from webapp_standalone.runtime import (
    ROLE_LABELS,
    WebappRuntime,
    format_time_str,
    get_lan_ips,
    get_status_display,
    normalize_web_host,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")
STATIC_DIR = os.path.join(BASE_DIR, "static")

SESSION_COOKIE_NAME = "smartclassroom_session"
SESSION_MAX_AGE_SEC = 86400


class LoginRequest(BaseModel):
    username: str
    password: str


class DebugToggleRequest(BaseModel):
    enabled: bool
    date: str | None = None
    time: str | None = None
    frozen: bool = False


class DebugMultipleScansRequest(BaseModel):
    enabled: bool


class DebugClockRequest(BaseModel):
    action: str = "set"  # "set" | "adjust" | "sync_now"
    date: str | None = None
    time: str | None = None
    frozen: bool | None = None
    hours: int = 0
    minutes: int = 0


class DebugMockCreateRequest(BaseModel):
    class_names: list[str] = ["LỚP_TEST_A", "LỚP_TEST_B"]
    num_per_class: int = 3


class DebugSimulateScanRequest(BaseModel):
    student_id: int
    gate: str = "IN"


class SettingsSaveRequest(BaseModel):
    sessions: list[dict]
    settings: dict


class StudentUpdateRequest(BaseModel):
    student_code: str
    full_name: str
    class_name: str = ""


class ClassCreateRequest(BaseModel):
    name: str


class BatchDeleteRequest(BaseModel):
    ids: list[int]


class BatchStudentsUpdateRequest(BaseModel):
    students: list[dict]


class MarkAbsentRequest(BaseModel):
    date: str
    class_name: str = ""
    session_id: int | None = None


class DeleteAttendanceByDateRequest(BaseModel):
    date: str
    class_name: str = ""


class Esp32TestRequest(BaseModel):
    host: str | None = None
    user: str | None = None
    password: str | None = None


class Esp32ModeRequest(BaseModel):
    automatic: bool


class Esp32RelayRequest(BaseModel):
    relay: int
    on: bool


class Esp32ThresholdsRequest(BaseModel):
    lon: float
    loff: float
    fon: float
    foff: float
    con: float
    coff: float
    wait: int


class Esp32BuzzerConfigRequest(BaseModel):
    beep_attendance: bool
    beep_stranger: bool


class Esp32BeepTestRequest(BaseModel):
    ms: int = 120
    times: int = 1


class Esp32WifiRequest(BaseModel):
    ssid: str
    password: str = ""
    host: str | None = None
    user: str | None = None
    password_http: str | None = None


class RegManualModeRequest(BaseModel):
    enabled: bool


class RegSchedulesSaveRequest(BaseModel):
    schedules: list[dict]


class ProfileUpdateRequest(BaseModel):
    full_name: str
    username: str | None = None


class ProfilePasswordRequest(BaseModel):
    old_password: str
    new_password: str
    confirm_password: str


class AdminUserCreateRequest(BaseModel):
    username: str
    full_name: str
    password: str
    role: str = "manager"


class AdminUsernameUpdateRequest(BaseModel):
    username: str


class AdminResetPasswordRequest(BaseModel):
    new_password: str


class AdminAssignClassesRequest(BaseModel):
    class_names: list[str] = []


class DebugRegManualRequest(BaseModel):
    enabled: bool | None = None
    max_minutes: int | None = Field(default=None, ge=0, le=1440)
    idle_minutes: int | None = Field(default=None, ge=0, le=1440)


def _prepare_export_rows(logs: list[dict], use_ampm: bool) -> list[dict]:
    """Định dạng danh sách bản ghi điểm danh sang cấu trúc cột Excel giống app desktop."""
    export_data = []
    for idx, r in enumerate(logs, start=1):
        status_text, _ = get_status_display(r.get("status", ""))
        raw_date = r.get("date") or ""
        date_display = raw_date
        if raw_date:
            parts = raw_date.split("-")
            if len(parts) == 3:
                date_display = f"{parts[2]}/{parts[1]}/{parts[0]}"

        in_time = format_time_str(r.get("check_in_time") or "", use_ampm) or "--:--"
        out_time = format_time_str(r.get("check_out_time") or "", use_ampm) or "--:--"
        sess_name = r.get("session_name") or f"Ca {r.get('session_id', 1)}"
        note_content = (r.get("note") or "").strip()
        if sess_name and note_content:
            display_note = f"{sess_name} - {note_content}"
        elif sess_name:
            display_note = sess_name
        else:
            display_note = note_content

        export_data.append({
            "ID": idx,
            "MSSV": r.get("student_code") or "",
            "Họ và Tên": r.get("full_name") or "",
            "Lớp": r.get("class_name") or "",
            "Ngày": date_display,
            "Ca Học": sess_name,
            "Giờ Vào": in_time,
            "Giờ Ra": out_time,
            "Trạng Thái": status_text,
            "Ghi Chú": display_note,
        })
    return export_data


def _build_excel_bytes(export_data: list[dict]) -> io.BytesIO:
    """Tạo tệp Excel định dạng sẵn trong bộ nhớ bằng pandas + XlsxWriter."""
    df = pd.DataFrame(export_data)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name="Báo Cáo Điểm Danh", index=False)
        wb = writer.book
        ws = writer.sheets["Báo Cáo Điểm Danh"]

        header_fmt = wb.add_format({
            "bold": True,
            "bg_color": "#f3f4f6",
            "font_color": "#111827",
            "border": 1,
            "border_color": "#d1d5db",
            "align": "center",
            "valign": "vcenter",
            "font_name": "Segoe UI",
            "font_size": 11,
        })
        cell_center_fmt = wb.add_format({
            "align": "center",
            "valign": "vcenter",
            "border": 1,
            "border_color": "#e5e7eb",
            "font_name": "Segoe UI",
            "font_size": 10,
        })
        cell_left_fmt = wb.add_format({
            "align": "left",
            "valign": "vcenter",
            "border": 1,
            "border_color": "#e5e7eb",
            "font_name": "Segoe UI",
            "font_size": 10,
        })

        ws.set_row(0, 26)
        for col_num, col_name in enumerate(df.columns):
            ws.write(0, col_num, col_name, header_fmt)

        left_align_cols = {"Họ và Tên", "Ghi Chú"}
        for row_num, row_data in enumerate(export_data, start=1):
            ws.set_row(row_num, 22)
            for col_num, col_name in enumerate(df.columns):
                val = row_data[col_name]
                fmt = cell_left_fmt if col_name in left_align_cols else cell_center_fmt
                ws.write(row_num, col_num, val, fmt)

        col_min_widths = {
            "ID": 8,
            "MSSV": 14,
            "Họ và Tên": 24,
            "Lớp": 12,
            "Ngày": 14,
            "Ca Học": 12,
            "Giờ Vào": 12,
            "Giờ Ra": 12,
            "Trạng Thái": 16,
            "Ghi Chú": 24,
        }
        for col_num, col_name in enumerate(df.columns):
            series_len = df[col_name].astype(str).map(len).max() if not df.empty else 0
            calc_width = max(int(series_len) + 4, len(str(col_name)) + 4)
            ws.set_column(col_num, col_num, max(calc_width, col_min_widths.get(col_name, 12)))

    output.seek(0)
    return output


def create_app(runtime: WebappRuntime, session_secret: str | None = None) -> FastAPI:
    """Khởi tạo ứng dụng FastAPI gắn với đối tượng WebappRuntime."""
    app = FastAPI(title="SmartClassroom Webapp", docs_url=None, redoc_url=None)
    app.state.runtime = runtime

    if session_secret:
        secret = session_secret
    else:
        secret = getattr(runtime, "_session_secret", None)
        if not secret:
            secret = secrets.token_hex(32)
            runtime._session_secret = secret
    serializer = URLSafeTimedSerializer(secret_key=secret, salt="smartclassroom-webapp-session")

    templates = Jinja2Templates(directory=TEMPLATES_DIR)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.state.session_close_grace_sec = 3.0
    sess_lock = threading.Lock()
    closing_sessions: dict[str, float] = {}
    revoked_sessions: set[str] = set()

    def _prune_sessions(now_ts: float):
        expired = [k for k, exp_ts in closing_sessions.items() if now_ts >= exp_ts]
        for k in expired:
            closing_sessions.pop(k, None)
            revoked_sessions.add(k)
        if len(revoked_sessions) > 5000:
            revoked_sessions.clear()

    def _decode_session(token: str | None, cancel_closing: bool = False) -> dict | None:
        if not token:
            return None
        try:
            payload = serializer.loads(token, max_age=SESSION_MAX_AGE_SEC)
        except (BadSignature, SignatureExpired):
            return None
        sid = payload.get("sid")
        now_ts = time.time()
        if sid:
            with sess_lock:
                _prune_sessions(now_ts)
                if sid in revoked_sessions:
                    return None
                if sid in closing_sessions:
                    if cancel_closing:
                        closing_sessions.pop(sid, None)
        uid = payload.get("uid")
        if not uid:
            return None
        user = runtime.db.get_admin_user_by_id(int(uid))
        if not user or not user.get("is_active", 1):
            return None
        role = user.get("role", "teacher")
        assigned_classes = runtime.db.get_admin_user_classes(user["id"]) if role == "teacher" else []
        return {
            "id": user["id"],
            "username": user["username"],
            "full_name": user["full_name"],
            "role": role,
            "role_label": ROLE_LABELS.get(role, role),
            "assigned_classes": assigned_classes,
            "sid": sid,
        }

    def require_user(request: Request) -> dict:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        user = _decode_session(token)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Phiên đăng nhập không hợp lệ hoặc đã hết hạn.",
            )
        return user

    def _resolve_allowed_classes(user: dict, requested_class: str | None = None) -> list[str] | None:
        """Tính danh sách lớp được phép xem theo vai trò và bộ lọc người dùng chọn."""
        role = user["role"]
        req_cls = (requested_class or "").strip()
        if req_cls in ("", "Tất cả", "all"):
            req_cls = ""

        if role == "teacher":
            assigned = user.get("assigned_classes", [])
            if not assigned:
                return []
            if req_cls:
                return [req_cls] if req_cls in assigned else []
            return assigned

        if req_cls:
            return [req_cls]
        return None

    def _format_log_item(r: dict, use_ampm: bool) -> dict:
        st_label, st_color = get_status_display(r.get("status", ""))
        return {
            "id": r.get("id"),
            "student_code": r.get("student_code") or "",
            "full_name": r.get("full_name") or "",
            "class_name": r.get("class_name") or "",
            "date": r.get("date") or "",
            "session_id": r.get("session_id"),
            "session_name": r.get("session_name") or f"Ca {r.get('session_id', 1)}",
            "check_in_time": format_time_str(r.get("check_in_time") or "", use_ampm) or "--:--",
            "check_out_time": format_time_str(r.get("check_out_time") or "", use_ampm) or "--:--",
            "status": r.get("status") or "",
            "status_label": st_label,
            "status_color": st_color,
            "note": r.get("note") or "",
        }

    # ---------- HTML Pages ----------

    def _asset_version() -> str:
        mtimes = []
        for fn in ("style.css", "app.js"):
            p = os.path.join(STATIC_DIR, fn)
            if os.path.exists(p):
                mtimes.append(int(os.path.getmtime(p)))
        return str(max(mtimes)) if mtimes else "1"

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if _decode_session(request.cookies.get(SESSION_COOKIE_NAME)) is not None:
            return RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)
        return templates.TemplateResponse(request=request, name="login.html", context={"asset_v": _asset_version()})

    @app.get("/", response_class=HTMLResponse)
    def index_page(request: Request):
        user = _decode_session(request.cookies.get(SESSION_COOKIE_NAME), cancel_closing=True)
        if user is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"user": user, "asset_v": _asset_version()},
        )

    # ---------- Auth API ----------

    @app.post("/api/login")
    def api_login(payload: LoginRequest):
        ok, err_msg, user_dict = runtime.db.authenticate_admin(payload.username, payload.password)
        if not ok or not user_dict or "id" not in user_dict:
            code = status.HTTP_423_LOCKED if (user_dict and "locked_until" in user_dict) else status.HTTP_401_UNAUTHORIZED
            return JSONResponse(status_code=code, content={"detail": err_msg or "Đăng nhập thất bại."})

        role = user_dict.get("role", "teacher")
        assigned = runtime.db.get_admin_user_classes(user_dict["id"]) if role == "teacher" else []
        sid = secrets.token_hex(16)
        token = serializer.dumps({"uid": user_dict["id"], "role": role, "sid": sid})
        resp = JSONResponse(
            content={
                "user": {
                    "id": user_dict["id"],
                    "username": user_dict["username"],
                    "full_name": user_dict["full_name"],
                    "role": role,
                    "role_label": ROLE_LABELS.get(role, role),
                    "assigned_classes": assigned,
                }
            }
        )
        # Dùng session cookie (không đặt max_age) để trình duyệt tự xóa khi đóng hoàn toàn
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=False,
        )
        return resp

    @app.post("/api/logout")
    def api_logout(request: Request):
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if token:
            try:
                payload = serializer.loads(token, max_age=SESSION_MAX_AGE_SEC)
                sid = payload.get("sid")
                if sid:
                    with sess_lock:
                        closing_sessions.pop(sid, None)
                        revoked_sessions.add(sid)
            except Exception:
                pass
        resp = JSONResponse(content={"ok": True})
        resp.delete_cookie(key=SESSION_COOKIE_NAME, samesite="lax")
        return resp

    @app.post("/api/session/closing")
    def api_session_closing(request: Request):
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if token:
            try:
                payload = serializer.loads(token, max_age=SESSION_MAX_AGE_SEC)
                sid = payload.get("sid")
                if sid:
                    grace = float(getattr(app.state, "session_close_grace_sec", 3.0) or 3.0)
                    with sess_lock:
                        if sid not in revoked_sessions:
                            closing_sessions[sid] = time.time() + max(0.0, grace)
            except Exception:
                pass
        return {"ok": True}

    @app.get("/api/me")
    def api_me(request: Request):
        user = _decode_session(request.cookies.get(SESSION_COOKIE_NAME), cancel_closing=True)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Phiên đăng nhập không hợp lệ hoặc đã hết hạn.",
            )
        role = user["role"]
        return {
            "user": user,
            "permissions": {
                "can_view_attendance": role in ("super_admin", "manager", "teacher"),
                "can_view_students": role in ("super_admin", "manager", "teacher"),
                "can_edit_students": role in ("super_admin", "manager"),
                "can_export_reports": role in ("super_admin", "manager", "teacher"),
                "can_settings": role in ("super_admin", "technician"),
                "can_debug": role == "super_admin",
                "can_view_cameras": True,
                "can_toggle_reg_manual": role in ("super_admin", "manager", "teacher"),
                "can_profile": True,
                "can_manage_users": role == "super_admin",
                "can_assign_teachers": role == "manager",
            },
        }

    # ---------- Dashboard & Telemetry API ----------

    @app.get("/api/dashboard")
    def api_dashboard(user: Annotated[dict, Depends(require_user)]):
        role = user["role"]
        use_ampm = runtime.db.get_setting("use_ampm", "0") == "1"
        telemetry = runtime.get_telemetry()
        now_dt = runtime.get_current_datetime()
        sessions = runtime.db.get_all_sessions(only_active=True)
        active_session = runtime.attendance_logic.get_current_display_session(now_dt.time())

        now_fmt = "%I:%M:%S %p - %d/%m/%Y" if use_ampm else "%H:%M:%S - %d/%m/%Y"
        server_clock = now_dt.strftime(now_fmt)
        if telemetry["debug_active"]:
            frozen_str = " - đóng băng" if telemetry.get("debug_frozen") else ""
            server_clock = f"{server_clock} [Debug{frozen_str}]"

        today_iso = now_dt.date().isoformat()
        result = {
            "server_time": server_clock,
            "server_iso": now_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "today_iso": today_iso,
            "use_ampm": use_ampm,
            "debug_active": telemetry["debug_active"],
            "debug_frozen": telemetry.get("debug_frozen", False),
            "registration_mode": telemetry.get("registration_mode"),
            "headcount": telemetry["headcount"],
            "headcount_delta": telemetry["headcount_delta"],
            "headcount_stats": telemetry["headcount_stats"],
            "cameras": telemetry["cameras"],
            "esp32": telemetry.get("esp32"),
            "active_session": active_session,
            "sessions": sessions,
            "attendance_allowed": role != "technician",
        }

        if role == "technician":
            result.update({
                "stats": None,
                "logs": [],
                "last_card": None,
                "alerts": [],
                "classes": [],
            })
            return result

        allowed_classes = _resolve_allowed_classes(user)
        students = runtime.db.get_all_active_students(class_names=allowed_classes)
        raw_logs = runtime.db.get_attendance_logs(today_iso, class_names=allowed_classes)

        stats = {
            "total": len(students),
            "ontime": sum(1 for r in raw_logs if r["status"] in ("DUNG_GIO", "HOAN_THANH")),
            "late": sum(1 for r in raw_logs if r["status"] == "DI_TRE"),
            "early": sum(1 for r in raw_logs if r["status"] == "VE_SOM"),
            "absent": sum(1 for r in raw_logs if r["status"] == "VANG"),
        }

        # Chỉ hiển thị thẻ nhận diện trực tiếp nếu không phải giáo viên (tránh rò rỉ tên SV lớp khác)
        # hoặc nếu tên SV thuộc lớp được phân công
        last_card = telemetry["last_card"]
        if role == "teacher" and last_card.get("source") == "live":
            allowed_codes = {s["student_code"] for s in students}
            if last_card.get("student_code") not in allowed_codes:
                last_card = {
                    "name": "Đã ẩn (ngoài lớp phụ trách)",
                    "student_code": "--",
                    "status": "--",
                    "status_label": "--",
                    "status_color": "#6b7280",
                    "time_str": "--",
                    "source": "hidden",
                }

        classes = user.get("assigned_classes", []) if role == "teacher" else runtime.db.get_all_classes()
        result.update({
            "stats": stats,
            "logs": [_format_log_item(r, use_ampm) for r in raw_logs[:100]],
            "last_card": last_card,
            "alerts": telemetry["alerts"],
            "classes": classes,
        })
        return result

    # ---------- MJPEG Stream & Snapshot API ----------

    @app.get("/api/snapshot/{cam_key}")
    def api_snapshot(cam_key: str, user: Annotated[dict, Depends(require_user)]):
        key = "IN" if cam_key.lower() == "in" else "COUNT" if cam_key.lower() == "count" else None
        if key is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy camera.")
        jpg_bytes, _ = runtime.get_frame(key)
        return StreamingResponse(io.BytesIO(jpg_bytes), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/stream/{cam_key}")
    def api_stream(cam_key: str, user: Annotated[dict, Depends(require_user)]):
        key = "IN" if cam_key.lower() == "in" else "COUNT" if cam_key.lower() == "count" else None
        if key is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy camera.")

        async def frame_generator():
            last_seq = -1
            while True:
                jpg_bytes, seq = runtime.get_frame(key)
                if seq != last_seq or last_seq == -1:
                    last_seq = seq
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n" + jpg_bytes + b"\r\n"
                    )
                await anyio.sleep(0.08)

        return StreamingResponse(
            frame_generator(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store"},
        )

    # ---------- Reports & Excel Export API ----------

    @app.get("/api/reports")
    def api_reports(
        user: Annotated[dict, Depends(require_user)],
        target_date: str = Query(default_factory=lambda: date.today().isoformat(), alias="date"),
        class_name: str = Query(default=""),
        session_id: int | None = Query(default=None),
    ):
        if user["role"] == "technician":
            raise HTTPException(status_code=403, detail="Kỹ thuật viên không có quyền xem dữ liệu điểm danh.")

        use_ampm = runtime.db.get_setting("use_ampm", "0") == "1"
        allowed_classes = _resolve_allowed_classes(user, class_name)
        raw_logs = runtime.db.get_attendance_logs(target_date, session_id=session_id, class_names=allowed_classes)

        summary = {
            "total_records": len(raw_logs),
            "ontime": sum(1 for r in raw_logs if r["status"] in ("DUNG_GIO", "HOAN_THANH")),
            "late": sum(1 for r in raw_logs if r["status"] == "DI_TRE"),
            "early": sum(1 for r in raw_logs if r["status"] == "VE_SOM"),
            "absent": sum(1 for r in raw_logs if r["status"] == "VANG"),
        }
        classes = user.get("assigned_classes", []) if user["role"] == "teacher" else runtime.db.get_all_classes()
        sessions = runtime.db.get_all_sessions(only_active=True)

        return {
            "date": target_date,
            "class_name": class_name,
            "session_id": session_id,
            "debug_active": bool(runtime.db.is_debug),
            "can_edit": user["role"] in ("super_admin", "manager", "teacher"),
            "summary": summary,
            "logs": [_format_log_item(r, use_ampm) for r in raw_logs],
            "classes": classes,
            "sessions": sessions,
        }

    @app.post("/api/reports/batch-delete")
    def api_reports_batch_delete(
        payload: BatchDeleteRequest,
        user: Annotated[dict, Depends(require_user)],
    ):
        role = user["role"]
        if role == "technician":
            raise HTTPException(status_code=403, detail="Kỹ thuật viên không có quyền xóa dữ liệu điểm danh.")

        unique_ids = sorted({int(x) for x in (payload.ids or []) if int(x) > 0})
        if not unique_ids:
            raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất một bản ghi điểm danh.")

        allowed_classes = set(user.get("assigned_classes", [])) if role == "teacher" else None
        tbl = runtime.db._get_attendance_table()
        with runtime.db._get_connection() as conn:
            placeholders = ",".join("?" for _ in unique_ids)
            cur = conn.cursor()
            cur.execute(
                f"""
                SELECT a.id, s.class_name
                FROM {tbl} a
                JOIN students s ON a.student_id = s.id
                WHERE a.id IN ({placeholders})
                """,
                tuple(unique_ids),
            )
            rows = cur.fetchall()

        valid_ids = []
        for r in rows:
            if allowed_classes is not None and (r["class_name"] or "") not in allowed_classes:
                raise HTTPException(status_code=403, detail="Không có quyền xóa bản ghi thuộc lớp chưa được phân công.")
            valid_ids.append(int(r["id"]))

        deleted = 0
        for aid in valid_ids:
            if runtime.db.delete_attendance_by_id(aid):
                deleted += 1

        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ATTENDANCE_BATCH_DELETE",
            f"Xóa {deleted} bản ghi điểm danh từ Webapp",
        )
        runtime.push_attendance_changed()
        return {"deleted": deleted}

    @app.post("/api/reports/mark-absent")
    def api_reports_mark_absent(
        payload: MarkAbsentRequest,
        user: Annotated[dict, Depends(require_user)],
    ):
        role = user["role"]
        if role == "technician":
            raise HTTPException(status_code=403, detail="Kỹ thuật viên không có quyền chốt danh sách vắng.")
        try:
            date.fromisoformat(payload.date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Định dạng ngày không hợp lệ.")

        allowed_classes = _resolve_allowed_classes(user, payload.class_name)
        runtime.db.mark_absent_for_unrecorded(
            payload.date,
            session_id=int(payload.session_id) if payload.session_id else 1,
            class_names=allowed_classes,
        )
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ATTENDANCE_MARK_ABSENT",
            f"Chốt danh sách vắng ngày {payload.date}",
        )
        runtime.push_attendance_changed()
        scope_msg = f" cho {', '.join(allowed_classes)}" if allowed_classes else ""
        return {"ok": True, "message": f"Đã đánh dấu vắng cho sinh viên chưa điểm danh{scope_msg}."}

    @app.post("/api/reports/delete-by-date")
    def api_reports_delete_by_date(
        payload: DeleteAttendanceByDateRequest,
        user: Annotated[dict, Depends(require_user)],
    ):
        role = user["role"]
        if role == "technician":
            raise HTTPException(status_code=403, detail="Kỹ thuật viên không có quyền xóa dữ liệu điểm danh.")
        try:
            date.fromisoformat(payload.date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Định dạng ngày không hợp lệ.")

        allowed_classes = _resolve_allowed_classes(user, payload.class_name)
        deleted = runtime.db.delete_attendance_by_date(payload.date, class_names=allowed_classes)
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ATTENDANCE_DATE_DELETE",
            f"Xóa {deleted} bản ghi điểm danh ngày {payload.date}",
        )
        runtime.push_attendance_changed()
        return {"ok": True, "deleted": deleted}

    @app.get("/api/reports/export")
    def api_reports_export(
        user: Annotated[dict, Depends(require_user)],
        target_date: str = Query(default_factory=lambda: date.today().isoformat(), alias="date"),
        class_name: str = Query(default=""),
        session_id: int | None = Query(default=None),
    ):
        if user["role"] == "technician":
            raise HTTPException(status_code=403, detail="Kỹ thuật viên không có quyền xuất dữ liệu điểm danh.")

        use_ampm = runtime.db.get_setting("use_ampm", "0") == "1"
        allowed_classes = _resolve_allowed_classes(user, class_name)
        raw_logs = runtime.db.get_attendance_logs(target_date, session_id=session_id, class_names=allowed_classes)
        export_data = _prepare_export_rows(raw_logs, use_ampm)
        if not export_data:
            export_data = [{
                "ID": "",
                "MSSV": "",
                "Họ và Tên": "Không có dữ liệu",
                "Lớp": "",
                "Ngày": target_date,
                "Ca Học": "",
                "Giờ Vào": "",
                "Giờ Ra": "",
                "Trạng Thái": "",
                "Ghi Chú": "",
            }]

        excel_stream = _build_excel_bytes(export_data)
        filename = f"diem_danh_{target_date}.xlsx"
        return StreamingResponse(
            excel_stream,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # ---------- Students & Classes API ----------

    @app.get("/api/students")
    def api_get_students(
        user: Annotated[dict, Depends(require_user)],
        class_name: str = Query(default=""),
        q: str = Query(default=""),
    ):
        role = user["role"]
        if role == "technician":
            raise HTTPException(status_code=403, detail="Kỹ thuật viên không có quyền xem danh sách sinh viên.")

        allowed_classes = _resolve_allowed_classes(user, class_name)
        students = runtime.db.get_all_active_students(class_names=allowed_classes)

        q_norm = (q or "").strip().lower()
        if q_norm:
            students = [
                s for s in students
                if q_norm in (s.get("student_code") or "").lower()
                or q_norm in (s.get("full_name") or "").lower()
                or q_norm in (s.get("class_name") or "").lower()
            ]

        classes = user.get("assigned_classes", []) if role == "teacher" else runtime.db.get_all_classes()
        classes_detail = runtime.db.get_classes_with_counts() if role in ("super_admin", "manager") else []
        return {
            "students": [
                {
                    "id": s["id"],
                    "student_code": s["student_code"],
                    "full_name": s["full_name"],
                    "class_name": s.get("class_name") or "",
                    "is_mock": s.get("is_mock", 0),
                }
                for s in students
            ],
            "classes": classes,
            "classes_detail": classes_detail,
            "can_edit": role in ("super_admin", "manager"),
            "debug_active": bool(runtime.db.is_debug),
        }

    @app.put("/api/students/batch")
    def api_batch_update_students(
        payload: BatchStudentsUpdateRequest,
        user: Annotated[dict, Depends(require_user)],
    ):
        if user["role"] not in ("super_admin", "manager"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và giáo vụ mới được sửa thông tin sinh viên.")

        cur_mock = 1 if runtime.db.is_debug else 0
        all_in_scope = runtime.db.get_all_active_students(is_mock=cur_mock)
        existing_by_id = {int(s["id"]): s for s in all_in_scope}
        code_owner = {str(s["student_code"]).strip(): int(s["id"]) for s in all_in_scope}
        valid_classes = set(runtime.db.get_all_classes(is_mock=cur_mock))

        clean_updates: list[dict] = []
        final_codes = {sid: str(s["student_code"]).strip() for sid, s in existing_by_id.items()}
        parsed_rows: list[tuple[int, str, str, str]] = []
        for row in payload.students or []:
            try:
                sid = int(row.get("id"))
            except Exception:
                raise HTTPException(status_code=400, detail="ID sinh viên không hợp lệ.")
            if sid not in existing_by_id:
                raise HTTPException(status_code=404, detail=f"Không tìm thấy sinh viên ID {sid} trong phân vùng hiện tại.")
            code = str(row.get("student_code") or "").strip()
            name = str(row.get("full_name") or "").strip()
            cls_name = str(row.get("class_name") or "").strip()
            if not code or not name:
                raise HTTPException(status_code=400, detail=f"ID {sid}: MSSV và Họ và Tên không được để trống.")
            if cls_name and cls_name not in valid_classes:
                raise HTTPException(status_code=400, detail=f"Lớp '{cls_name}' chưa tồn tại trong danh mục hệ thống.")
            final_codes[sid] = code
            parsed_rows.append((sid, code, name, cls_name))

        seen_codes: set[str] = set()
        for sid, code_val in final_codes.items():
            if code_val in seen_codes:
                raise HTTPException(status_code=400, detail=f"MSSV '{code_val}' bị trùng lặp trong danh sách sinh viên.")
            seen_codes.add(code_val)

        for sid, code, name, cls_name in parsed_rows:
            orig = existing_by_id[sid]
            if (orig["student_code"], orig["full_name"], orig.get("class_name") or "") != (code, name, cls_name):
                clean_updates.append({
                    "id": sid,
                    "student_code": code,
                    "full_name": name,
                    "class_name": cls_name,
                })

        if not clean_updates:
            return {"ok": True, "updated": 0, "message": "Không có thay đổi nào cần lưu."}

        runtime.db.update_students_batch(clean_updates)
        runtime.reload_student_cache()
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_STUDENT_BATCH_UPDATE",
            f"Cập nhật hàng loạt {len(clean_updates)} sinh viên từ Webapp",
        )
        runtime.push_attendance_changed()
        return {"ok": True, "updated": len(clean_updates), "message": f"Đã lưu thay đổi cho {len(clean_updates)} sinh viên."}

    @app.post("/api/students/batch-delete")
    def api_batch_delete_students(
        payload: BatchDeleteRequest,
        user: Annotated[dict, Depends(require_user)],
    ):
        if user["role"] not in ("super_admin", "manager"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và giáo vụ mới được xóa sinh viên.")

        unique_ids = sorted({int(x) for x in (payload.ids or []) if int(x) > 0})
        if not unique_ids:
            raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất một sinh viên cần xóa.")

        cur_mock = 1 if runtime.db.is_debug else 0
        all_in_scope = runtime.db.get_all_active_students(is_mock=cur_mock)
        valid_ids = {int(s["id"]) for s in all_in_scope}

        deleted = 0
        for sid in unique_ids:
            if sid in valid_ids:
                runtime.db.delete_student(sid)
                deleted += 1

        runtime.reload_student_cache()
        runtime.push_attendance_changed()
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_STUDENT_BATCH_DELETE",
            f"Xóa hàng loạt {deleted} sinh viên từ Webapp",
        )
        return {"deleted": deleted}

    @app.put("/api/students/{student_id}")
    def api_update_student(
        student_id: int,
        payload: StudentUpdateRequest,
        user: Annotated[dict, Depends(require_user)],
    ):
        if user["role"] not in ("super_admin", "manager"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và giáo vụ mới được sửa thông tin sinh viên.")

        code = (payload.student_code or "").strip()
        name = (payload.full_name or "").strip()
        cls_name = (payload.class_name or "").strip()
        if not code or not name:
            raise HTTPException(status_code=400, detail="MSSV và Họ và Tên không được để trống.")

        cur_mock = 1 if runtime.db.is_debug else 0
        all_in_scope = runtime.db.get_all_active_students(is_mock=cur_mock)
        target = next((s for s in all_in_scope if int(s["id"]) == int(student_id)), None)
        if not target:
            raise HTTPException(status_code=404, detail="Không tìm thấy sinh viên trong phân vùng hiện tại.")

        if cls_name:
            valid_classes = set(runtime.db.get_all_classes(is_mock=cur_mock))
            if cls_name not in valid_classes:
                raise HTTPException(status_code=400, detail=f"Lớp '{cls_name}' chưa tồn tại. Vui lòng tạo lớp trước.")

        dup = runtime.db.get_student_by_code(code, is_mock=cur_mock)
        if dup and int(dup["id"]) != int(student_id):
            raise HTTPException(status_code=400, detail=f"MSSV '{code}' đã thuộc về sinh viên khác.")

        runtime.db.update_student(int(student_id), code, name, cls_name)
        runtime.reload_student_cache()
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_STUDENT_UPDATE",
            f"Cập nhật SV ID {student_id}: {code} - {name} ({cls_name})",
        )
        return {"ok": True}

    @app.delete("/api/students/{student_id}")
    def api_delete_student(student_id: int, user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "manager"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và giáo vụ mới được xóa sinh viên.")

        cur_mock = 1 if runtime.db.is_debug else 0
        all_in_scope = runtime.db.get_all_active_students(is_mock=cur_mock)
        target = next((s for s in all_in_scope if int(s["id"]) == int(student_id)), None)
        if not target:
            raise HTTPException(status_code=404, detail="Không tìm thấy sinh viên cần xóa.")

        runtime.db.delete_student(int(student_id))
        runtime.reload_student_cache()
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_STUDENT_DELETE",
            f"Xóa SV {target['student_code']} - {target['full_name']}",
        )
        return {"ok": True}

    @app.post("/api/classes")
    def api_create_class(payload: ClassCreateRequest, user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "manager"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và giáo vụ mới được thêm lớp học.")
        ok, msg = runtime.db.add_class(payload.name)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.db.log_admin_audit(user["id"], user["username"], "WEB_CLASS_CREATE", f"Thêm lớp '{payload.name.strip()}'")
        runtime.push_attendance_changed()
        return {"ok": True, "message": msg, "classes": runtime.db.get_all_classes(), "classes_detail": runtime.db.get_classes_with_counts()}

    @app.delete("/api/classes/{class_name}")
    def api_delete_class(class_name: str, user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "manager"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và giáo vụ mới được xóa lớp học.")
        ok, msg = runtime.db.delete_class(class_name)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.db.log_admin_audit(user["id"], user["username"], "WEB_CLASS_DELETE", f"Xóa lớp '{class_name}'")
        runtime.push_attendance_changed()
        return {"ok": True, "message": msg, "classes": runtime.db.get_all_classes(), "classes_detail": runtime.db.get_classes_with_counts()}

    # ---------- Settings API (super_admin & technician) ----------

    @app.get("/api/settings")
    def api_get_settings(user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "technician"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và kỹ thuật viên mới có quyền truy cập Cấu hình.")
        return runtime.get_settings_payload()

    @app.post("/api/settings")
    def api_save_settings(payload: SettingsSaveRequest, user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "technician"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và kỹ thuật viên mới có quyền lưu Cấu hình.")
        ok, msg = runtime.save_settings_payload(
            payload.sessions,
            payload.settings,
            actor_id=user["id"],
            actor_username=user["username"],
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg, "data": runtime.get_settings_payload()}

    @app.post("/api/settings/esp32-test")
    def api_test_esp32(payload: Esp32TestRequest, user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "technician"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và kỹ thuật viên mới có quyền kiểm tra kết nối ESP32.")
        ok, msg, data = runtime.esp32.test_connection(
            host=payload.host,
            user=payload.user,
            password=payload.password,
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg, "esp32": data}

    @app.post("/api/settings/upload-video")
    def api_upload_camera_video(
        user: Annotated[dict, Depends(require_user)],
        file: UploadFile = File(...),
    ):
        if user["role"] not in ("super_admin", "technician"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và kỹ thuật viên mới có quyền tải tệp video nguồn camera.")
        orig_name = os.path.basename(file.filename or "")
        stem, ext = os.path.splitext(orig_name)
        ext_low = ext.lower()
        if ext_low not in (".mp4", ".avi", ".mkv", ".mov"):
            raise HTTPException(status_code=400, detail="Chỉ hỗ trợ tệp video định dạng .mp4, .avi, .mkv hoặc .mov.")
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "video"
        upload_dir = os.path.join(os.path.dirname(BASE_DIR), "uploads", "videos")
        os.makedirs(upload_dir, exist_ok=True)
        dest_path = os.path.join(upload_dir, f"{safe_stem}{ext_low}")
        if os.path.exists(dest_path):
            dest_path = os.path.join(upload_dir, f"{safe_stem}_{int(time.time())}{ext_low}")
        try:
            with open(dest_path, "wb") as out_f:
                shutil.copyfileobj(file.file, out_f)
        finally:
            try:
                file.file.close()
            except Exception:
                pass
        return {"ok": True, "path": dest_path.replace("\\", "/")}

    # ---------- Debug Mode & Simulation API (super_admin only) ----------

    def _require_super_admin(user: dict):
        if user["role"] != "super_admin":
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao mới có quyền sử dụng Chế độ Debug.")

    def _parse_debug_datetime(date_str: str | None, time_str: str | None) -> datetime:
        curr = runtime.get_current_datetime()
        d_part = (date_str or curr.strftime("%Y-%m-%d")).strip()
        t_part = (time_str or curr.strftime("%H:%M:%S")).strip()
        if len(t_part) == 5:
            t_part += ":00"
        return datetime.strptime(f"{d_part} {t_part}", "%Y-%m-%d %H:%M:%S")

    @app.get("/api/debug/state")
    def api_debug_state(user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        return runtime.get_debug_state()

    @app.post("/api/debug/toggle")
    def api_debug_toggle(payload: DebugToggleRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        custom_dt = None
        if payload.enabled and (payload.date or payload.time):
            try:
                custom_dt = _parse_debug_datetime(payload.date, payload.time)
            except ValueError:
                raise HTTPException(status_code=400, detail="Định dạng ngày/giờ giả lập không hợp lệ.")
        active = runtime.set_debug_mode(
            payload.enabled,
            actor_username=user["username"],
            actor_id=user["id"],
            custom_dt=custom_dt,
            frozen=payload.frozen,
        )
        return {"debug_active": active, "state": runtime.get_debug_state()}

    @app.post("/api/debug/multiple-scans")
    def api_debug_multiple_scans(payload: DebugMultipleScansRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        val = runtime.set_allow_multiple_debug_scans(payload.enabled)
        return {"allow_multiple_scans": val}

    @app.post("/api/debug/clock")
    def api_debug_clock(payload: DebugClockRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if not runtime.db.is_debug:
            raise HTTPException(status_code=400, detail="Vui lòng bật Chế độ Debug trước.")
        if payload.action == "sync_now":
            runtime.set_debug_time(datetime.now(), frozen=payload.frozen)
        elif payload.action == "adjust":
            runtime.adjust_debug_time(hours=payload.hours, minutes=payload.minutes)
        else:
            try:
                new_dt = _parse_debug_datetime(payload.date, payload.time)
            except ValueError:
                raise HTTPException(status_code=400, detail="Định dạng ngày/giờ không hợp lệ.")
            runtime.set_debug_time(new_dt, frozen=payload.frozen)
        return {"state": runtime.get_debug_state()}

    @app.post("/api/debug/reg-schedules")
    def api_debug_save_reg_schedules(payload: RegSchedulesSaveRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        ok, msg, reg_state = runtime.save_debug_registration_schedules(
            payload.schedules,
            actor_id=user["id"],
            actor_username=user["username"],
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg, "registration_mode": reg_state, "state": runtime.get_debug_state()}

    @app.post("/api/debug/reg-manual")
    def api_debug_set_reg_manual(payload: DebugRegManualRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        ok, msg, reg_state = runtime.set_debug_manual_registration_mode(
            enabled=payload.enabled,
            max_minutes=payload.max_minutes,
            idle_minutes=payload.idle_minutes,
            actor_id=user["id"],
            actor_username=user["username"],
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg, "registration_mode": reg_state, "state": runtime.get_debug_state()}

    @app.post("/api/debug/mock/create")
    def api_debug_mock_create(payload: DebugMockCreateRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if not runtime.db.is_debug:
            raise HTTPException(status_code=400, detail="Vui lòng bật Chế độ Debug trước.")
        created_stus, created_cls = runtime.create_mock_data(payload.class_names, payload.num_per_class)
        return {
            "created_students": created_stus,
            "created_classes": created_cls,
            "state": runtime.get_debug_state(),
        }

    @app.post("/api/debug/mock/clear")
    def api_debug_mock_clear(user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if not runtime.db.is_debug:
            raise HTTPException(status_code=400, detail="Vui lòng bật Chế độ Debug trước.")
        deleted = runtime.clear_mock_data()
        return {"deleted_students": deleted, "state": runtime.get_debug_state()}

    @app.post("/api/debug/simulate-scan")
    def api_debug_simulate_scan(payload: DebugSimulateScanRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        try:
            res = runtime.simulate_scan(payload.student_id, payload.gate)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return res

    @app.post("/api/debug/simulate-stranger")
    def api_debug_simulate_stranger(user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        try:
            return runtime.simulate_stranger()
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/debug/clear-date")
    def api_debug_clear_date(user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if not runtime.db.is_debug:
            raise HTTPException(status_code=400, detail="Vui lòng bật Chế độ Debug trước.")
        date_str = runtime.get_current_datetime().date().isoformat()
        deleted = runtime.db.delete_attendance_by_date(date_str)
        runtime.push_attendance_changed()
        return {"deleted": deleted, "date": date_str}

    @app.post("/api/debug/clear")
    def api_debug_clear(user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if not runtime.db.is_debug:
            raise HTTPException(status_code=400, detail="Vui lòng bật Chế độ Debug trước.")
        deleted = runtime.db.clear_all_debug_attendance()
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_DEBUG_CLEAR",
            f"Xóa {deleted} bản ghi điểm danh thử nghiệm từ Webapp",
        )
        runtime.push_attendance_changed()
        return {"deleted": deleted}

    @app.get("/api/registration-mode")
    def api_get_registration_mode(user: Annotated[dict, Depends(require_user)]):
        return {"registration_mode": runtime.get_registration_mode_state()}

    @app.post("/api/registration-mode/manual")
    def api_set_manual_registration_mode(payload: RegManualModeRequest, user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "manager", "teacher"):
            raise HTTPException(
                status_code=403,
                detail="Chỉ quản trị viên cấp cao, giáo vụ hoặc giáo viên mới được bật/tắt Chế độ Đăng ký Thủ công.",
            )
        state = runtime.set_manual_registration_mode(
            payload.enabled,
            actor_id=user["id"],
            actor_username=user["username"],
        )
        msg = "Đã bật Chế độ Đăng ký Thủ công." if payload.enabled else "Đã tắt Chế độ Đăng ký Thủ công."
        return {"ok": True, "message": msg, "registration_mode": state}

    @app.post("/api/registration-mode/schedules")
    def api_save_registration_schedules(payload: RegSchedulesSaveRequest, user: Annotated[dict, Depends(require_user)]):
        if user["role"] not in ("super_admin", "technician"):
            raise HTTPException(
                status_code=403,
                detail="Chỉ quản trị viên cấp cao và kỹ thuật viên mới được thay đổi lịch hẹn Chế độ Đăng ký.",
            )
        ok, msg, reg_state = runtime.save_registration_schedules(
            payload.schedules,
            actor_id=user["id"],
            actor_username=user["username"],
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg, "registration_mode": reg_state}

    # ---------- ESP32 Control API (Debug Mode: super_admin only; Wi-Fi STA: super_admin & technician) ----------

    def _require_esp32_settings(user: dict):
        if user["role"] not in ("super_admin", "technician"):
            raise HTTPException(status_code=403, detail="Chỉ quản trị viên cấp cao và kỹ thuật viên mới có quyền cấu hình ESP32.")

    def _require_esp32_debug(user: dict):
        _require_super_admin(user)
        if not runtime.db.is_debug:
            raise HTTPException(status_code=400, detail="Vui lòng bật Chế độ Debug trước.")

    @app.get("/api/esp32/state")
    def api_esp32_state(user: Annotated[dict, Depends(require_user)]):
        _require_esp32_settings(user)
        return {"esp32": runtime.esp32.get_state(), "headcount": runtime.get_telemetry().get("headcount", 0)}

    @app.post("/api/esp32/mode")
    def api_esp32_mode(payload: Esp32ModeRequest, user: Annotated[dict, Depends(require_user)]):
        _require_esp32_debug(user)
        ok, msg = runtime.esp32.set_mode(payload.automatic)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ESP32_MODE",
            f"Chuyển ESP32 sang {'Tự động' if payload.automatic else 'Thủ công'}",
        )
        return {"ok": True, "message": msg, "esp32": runtime.esp32.get_state()}

    @app.post("/api/esp32/relay")
    def api_esp32_relay(payload: Esp32RelayRequest, user: Annotated[dict, Depends(require_user)]):
        _require_esp32_debug(user)
        ok, msg = runtime.esp32.set_relay(payload.relay, payload.on)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ESP32_RELAY",
            f"Điều khiển thiết bị {payload.relay} -> {'BẬT' if payload.on else 'TẮT'}",
        )
        return {"ok": True, "message": msg, "esp32": runtime.esp32.get_state()}

    @app.post("/api/esp32/thresholds")
    def api_esp32_thresholds(payload: Esp32ThresholdsRequest, user: Annotated[dict, Depends(require_user)]):
        _require_esp32_settings(user)
        if payload.lon >= payload.loff:
            raise HTTPException(status_code=400, detail="Ngưỡng ánh sáng bật đèn phải nhỏ hơn ngưỡng tắt đèn.")
        if payload.foff < 10 or payload.fon <= payload.foff:
            raise HTTPException(status_code=400, detail="Ngưỡng nhiệt độ bật quạt phải từ 10 °C và lớn hơn ngưỡng tắt quạt.")
        if payload.coff < payload.fon:
            raise HTTPException(status_code=400, detail="Ngưỡng tắt máy lạnh phải lớn hơn hoặc bằng ngưỡng bật quạt.")
        if payload.con <= payload.coff or payload.con > 45:
            raise HTTPException(status_code=400, detail="Ngưỡng bật máy lạnh phải lớn hơn ngưỡng tắt và tối đa 45 °C.")
        if not (5 <= int(payload.wait) <= 3600):
            raise HTTPException(status_code=400, detail="Thời gian chờ tắt thiết bị phải trong khoảng 5 - 3600 giây.")
        ok, msg = runtime.esp32.save_thresholds(
            payload.lon, payload.loff, payload.fon, payload.foff, payload.con, payload.coff, int(payload.wait)
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ESP32_THRESHOLDS",
            "Cập nhật ngưỡng cảm biến ESP32 từ Webapp",
        )
        return {"ok": True, "message": msg, "esp32": runtime.esp32.get_state()}

    @app.post("/api/esp32/buzzer")
    def api_esp32_buzzer(payload: Esp32BuzzerConfigRequest, user: Annotated[dict, Depends(require_user)]):
        _require_esp32_settings(user)
        runtime.esp32.set_buzzer_preferences(payload.beep_attendance, payload.beep_stranger)
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ESP32_BUZZER",
            "Cập nhật cấu hình Buzzer ESP32 từ Webapp",
        )
        return {"ok": True, "message": "Đã lưu cấu hình Buzzer.", "esp32": runtime.esp32.get_state()}

    @app.post("/api/esp32/beep")
    def api_esp32_beep(payload: Esp32BeepTestRequest, user: Annotated[dict, Depends(require_user)]):
        _require_esp32_debug(user)
        ok, msg = runtime.esp32.send_beep_sync(payload.ms, payload.times)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg}

    @app.post("/api/esp32/wifi")
    def api_esp32_wifi(payload: Esp32WifiRequest, user: Annotated[dict, Depends(require_user)]):
        _require_esp32_settings(user)
        ok, msg = runtime.esp32.save_wifi(
            payload.ssid,
            payload.password,
            host=payload.host,
            user=payload.user,
            password_http=payload.password_http,
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.db.log_admin_audit(
            user["id"],
            user["username"],
            "WEB_ESP32_WIFI",
            f"Cấu hình lại Wi-Fi STA cho ESP32: {payload.ssid.strip()}",
        )
        return {"ok": True, "message": msg}

    # ---------- Profile & Admin Users Management API ----------

    def _require_super_admin(user: dict):
        if user["role"] != "super_admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Chỉ Quản trị viên cấp cao mới có quyền thực hiện thao tác này.",
            )

    def _require_teacher_assigner(user: dict):
        if user["role"] not in ("super_admin", "manager"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bạn không có quyền phân công lớp giảng dạy.",
            )

    def _build_profile_payload(db_user: dict) -> dict:
        role = db_user.get("role", "teacher")
        assigned = runtime.db.get_admin_user_classes(db_user["id"]) if role == "teacher" else []
        if role == "teacher":
            class_scope = ", ".join(assigned) if assigned else "Chưa được phân công lớp"
        elif role == "manager":
            class_scope = "Tất cả các lớp"
        elif role == "super_admin":
            class_scope = "Toàn quyền hệ thống"
        else:
            class_scope = "Không truy cập"

        avatar_path = str(db_user.get("avatar_path") or "")
        has_avatar = bool(avatar_path and runtime.db.load_encrypted_photo(avatar_path) is not None)
        avatar_ver = 0
        if has_avatar and os.path.exists(avatar_path):
            try:
                avatar_ver = int(os.stat(avatar_path).st_mtime_ns)
            except Exception:
                avatar_ver = int(time.time() * 1000)

        return {
            "id": db_user["id"],
            "username": db_user["username"],
            "full_name": db_user["full_name"],
            "role": role,
            "role_label": ROLE_LABELS.get(role, role),
            "assigned_classes": assigned,
            "class_scope": class_scope,
            "created_at": db_user.get("created_at") or "-",
            "created_at_fmt": format_datetime_str(db_user.get("created_at") or "-"),
            "last_login": db_user.get("last_login") or "-",
            "last_login_fmt": format_datetime_str(db_user.get("last_login") or "-"),
            "has_avatar": has_avatar,
            "avatar_url": f"/api/profile/avatar?v={avatar_ver}" if has_avatar else "",
            "can_edit_username": db_user["username"].lower() != "admin",
        }

    def _format_admin_user_row(u: dict) -> dict:
        role = u.get("role", "teacher")
        classes = runtime.db.get_admin_user_classes(u["id"]) if role == "teacher" else []
        if role == "teacher":
            classes_display = ", ".join(classes) if classes else "Chưa phân công"
        elif role == "super_admin":
            classes_display = "Toàn quyền"
        elif role == "manager":
            classes_display = "Tất cả các lớp"
        else:
            classes_display = "Không truy cập"

        is_temp_locked = False
        remaining_mins = 0
        locked_until_str = u.get("locked_until")
        if locked_until_str:
            try:
                locked_until = datetime.fromisoformat(locked_until_str)
                if datetime.now() < locked_until:
                    is_temp_locked = True
                    remaining_mins = int((locked_until - datetime.now()).total_seconds() / 60) + 1
            except Exception:
                pass

        if not u.get("is_active", 1):
            st_text = "Đã khóa"
            st_tone = "red"
        elif is_temp_locked:
            st_text = f"Tạm khóa - còn {remaining_mins} phút"
            st_tone = "amber"
        else:
            st_text = "Hoạt động"
            st_tone = "green"

        return {
            "id": u["id"],
            "username": u["username"],
            "full_name": u["full_name"],
            "role": role,
            "role_label": ROLE_LABELS.get(role, role),
            "classes": classes,
            "classes_display": classes_display,
            "is_active": bool(u.get("is_active", 1)),
            "is_temp_locked": is_temp_locked,
            "is_root": str(u.get("username", "")).lower() == "admin",
            "status_text": st_text,
            "status_tone": st_tone,
            "last_login": u.get("last_login") or "-",
            "last_login_fmt": format_datetime_str(u.get("last_login") or "-"),
            "created_at": u.get("created_at") or "-",
            "created_at_fmt": format_datetime_str(u.get("created_at") or "-"),
        }

    @app.get("/api/profile")
    def api_get_profile(user: Annotated[dict, Depends(require_user)]):
        db_user = runtime.db.get_admin_user_by_id(user["id"])
        if not db_user:
            raise HTTPException(status_code=404, detail="Không tìm thấy hồ sơ người dùng.")
        return {
            "profile": _build_profile_payload(db_user),
            "can_manage_users": user["role"] == "super_admin",
            "can_assign_teachers": user["role"] == "manager",
        }

    @app.get("/api/profile/avatar")
    def api_get_profile_avatar(user: Annotated[dict, Depends(require_user)]):
        db_user = runtime.db.get_admin_user_by_id(user["id"])
        if not db_user:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")
        avatar_path = str(db_user.get("avatar_path") or "")
        img = runtime.db.load_encrypted_photo(avatar_path)
        if img is None:
            raise HTTPException(status_code=404, detail="Người dùng chưa có ảnh đại diện.")
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        if not ok:
            raise HTTPException(status_code=500, detail="Không thể mã hóa ảnh đại diện.")
        return Response(
            content=buf.tobytes(),
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    @app.put("/api/profile")
    def api_update_profile(payload: ProfileUpdateRequest, user: Annotated[dict, Depends(require_user)]):
        db_user = runtime.db.get_admin_user_by_id(user["id"])
        if not db_user:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")

        old_uname = db_user["username"]
        req_uname = (payload.username if payload.username is not None else old_uname).strip()
        if not req_uname:
            raise HTTPException(status_code=400, detail="Tên đăng nhập không được để trống.")
        if req_uname != old_uname:
            ok_u, msg_u = runtime.db.update_admin_username(user["id"], req_uname, actor_username=old_uname)
            if not ok_u:
                raise HTTPException(status_code=400, detail=msg_u)
            db_user = runtime.db.get_admin_user_by_id(user["id"]) or db_user

        avatar_path = str(db_user.get("avatar_path") or "")
        ok_p, msg_p = runtime.db.update_admin_profile(
            user["id"],
            payload.full_name,
            avatar_path,
            actor_username=db_user["username"],
        )
        if not ok_p:
            raise HTTPException(status_code=400, detail=msg_p)

        fresh = runtime.db.get_admin_user_by_id(user["id"]) or db_user
        runtime.push_admin_users_changed(user["id"])
        return {
            "ok": True,
            "message": msg_p,
            "profile": _build_profile_payload(fresh),
        }

    @app.post("/api/profile/password")
    def api_change_profile_password(payload: ProfilePasswordRequest, user: Annotated[dict, Depends(require_user)]):
        if not payload.old_password or not payload.new_password or not payload.confirm_password:
            raise HTTPException(status_code=400, detail="Vui lòng nhập đầy đủ các trường mật khẩu.")
        if len(payload.new_password) < 6:
            raise HTTPException(status_code=400, detail="Mật khẩu mới phải có tối thiểu 6 ký tự.")
        if payload.new_password != payload.confirm_password:
            raise HTTPException(status_code=400, detail="Mật khẩu xác nhận không khớp.")

        ok, msg = runtime.db.change_admin_password(
            user["id"],
            payload.old_password,
            payload.new_password,
            actor_username=user["username"],
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.push_admin_users_changed(user["id"])
        return {"ok": True, "message": "Đã cập nhật mật khẩu mới thành công."}

    @app.post("/api/profile/avatar")
    async def api_upload_profile_avatar(
        user: Annotated[dict, Depends(require_user)],
        file: UploadFile = File(...),
    ):
        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Tệp ảnh trống.")
        if len(raw_bytes) > 10 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Kích thước ảnh không được vượt quá 10 MB.")

        img = cv2.imdecode(np.frombuffer(raw_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise HTTPException(status_code=400, detail="Không thể đọc định dạng ảnh này.")

        db_user = runtime.db.get_admin_user_by_id(user["id"])
        if not db_user:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")

        uname = db_user["username"]
        dest_path = os.path.join(runtime.get_avatar_dir(), f"{uname}_avatar.enc")
        saved_path = runtime.db.save_encrypted_photo(dest_path, img)
        runtime.cleanup_old_avatar(str(db_user.get("avatar_path") or ""), uname, keep_path=saved_path)

        ok, msg = runtime.db.update_admin_profile(
            user["id"],
            db_user["full_name"],
            saved_path,
            actor_username=uname,
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)

        fresh = runtime.db.get_admin_user_by_id(user["id"]) or db_user
        runtime.push_admin_users_changed(user["id"])
        return {
            "ok": True,
            "message": "Đã cập nhật ảnh đại diện thành công.",
            "profile": _build_profile_payload(fresh),
        }

    @app.post("/api/profile/avatar/webcam")
    def api_capture_profile_avatar(user: Annotated[dict, Depends(require_user)]):
        img = runtime.capture_avatar_from_camera("IN")
        if img is None:
            raise HTTPException(
                status_code=400,
                detail="Camera hiện không có tín hiệu trực tiếp để chụp ảnh.",
            )

        db_user = runtime.db.get_admin_user_by_id(user["id"])
        if not db_user:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")

        uname = db_user["username"]
        dest_path = os.path.join(runtime.get_avatar_dir(), f"{uname}_avatar.enc")
        saved_path = runtime.db.save_encrypted_photo(dest_path, img)
        runtime.cleanup_old_avatar(str(db_user.get("avatar_path") or ""), uname, keep_path=saved_path)

        ok, msg = runtime.db.update_admin_profile(
            user["id"],
            db_user["full_name"],
            saved_path,
            actor_username=uname,
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)

        fresh = runtime.db.get_admin_user_by_id(user["id"]) or db_user
        runtime.push_admin_users_changed(user["id"])
        return {
            "ok": True,
            "message": "Đã chụp và cập nhật ảnh đại diện từ Camera.",
            "profile": _build_profile_payload(fresh),
        }

    @app.delete("/api/profile/avatar")
    def api_delete_profile_avatar(user: Annotated[dict, Depends(require_user)]):
        db_user = runtime.db.get_admin_user_by_id(user["id"])
        if not db_user:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")

        uname = db_user["username"]
        old_avatar = str(db_user.get("avatar_path") or "")
        ok, msg = runtime.db.update_admin_profile(
            user["id"],
            db_user["full_name"],
            "",
            actor_username=uname,
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.cleanup_old_avatar(old_avatar, uname)

        fresh = runtime.db.get_admin_user_by_id(user["id"]) or db_user
        runtime.push_admin_users_changed(user["id"])
        return {
            "ok": True,
            "message": "Đã xóa ảnh đại diện.",
            "profile": _build_profile_payload(fresh),
        }

    @app.get("/api/admin/users")
    def api_list_admin_users(user: Annotated[dict, Depends(require_user)]):
        role = user["role"]
        available_classes = runtime.db.get_all_classes(is_mock=0)
        if role == "super_admin":
            raw_users = runtime.db.get_all_admin_users()
            return {
                "users": [_format_admin_user_row(u) for u in raw_users],
                "teachers": [_format_admin_user_row(t) for t in runtime.db.get_all_teachers()],
                "available_classes": available_classes,
            }
        if role == "manager":
            return {
                "users": [],
                "teachers": [_format_admin_user_row(t) for t in runtime.db.get_all_teachers()],
                "available_classes": available_classes,
            }
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền xem danh sách tài khoản quản trị.",
        )

    @app.post("/api/admin/users")
    def api_create_admin_user(payload: AdminUserCreateRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        role_val = (payload.role or "").strip()
        if role_val not in ("super_admin", "manager", "teacher", "technician"):
            raise HTTPException(status_code=400, detail="Vai trò tài khoản không hợp lệ.")
        if len(payload.password or "") < 6:
            raise HTTPException(status_code=400, detail="Mật khẩu phải có tối thiểu 6 ký tự.")

        ok, msg = runtime.db.create_admin_user(
            payload.username.strip(),
            payload.full_name.strip(),
            payload.password,
            role=role_val,
            actor_username=user["username"],
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.push_admin_users_changed(0)
        return {"ok": True, "message": msg}

    @app.put("/api/admin/users/{uid}/username")
    def api_update_admin_username(uid: int, payload: AdminUsernameUpdateRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        ok, msg = runtime.db.update_admin_username(uid, payload.username.strip(), actor_username=user["username"])
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.push_admin_users_changed(uid)
        return {"ok": True, "message": msg}

    @app.post("/api/admin/users/{uid}/toggle-active")
    def api_toggle_admin_user_active(uid: int, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if uid == user["id"]:
            raise HTTPException(status_code=400, detail="Bạn không thể tự khóa tài khoản của chính mình.")
        ok, msg = runtime.db.toggle_admin_user_active(uid, actor_username=user["username"])
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.push_admin_users_changed(uid)
        return {"ok": True, "message": msg}

    @app.post("/api/admin/users/batch-toggle-active")
    def api_batch_toggle_admin_users(payload: BatchDeleteRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        raw_ids = [int(i) for i in (payload.ids or []) if int(i) > 0]
        if not raw_ids:
            raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất một tài khoản.")
        updated = 0
        skipped: list[str] = []
        seen: set[int] = set()
        for uid in raw_ids:
            if uid in seen:
                continue
            seen.add(uid)
            if uid == user["id"]:
                skipped.append("Không thể tự khóa tài khoản của chính mình.")
                continue
            ok, msg = runtime.db.toggle_admin_user_active(uid, actor_username=user["username"])
            if ok:
                updated += 1
            else:
                skipped.append(msg)
        if updated == 0:
            raise HTTPException(status_code=400, detail=skipped[0] if skipped else "Không có tài khoản nào được cập nhật.")
        runtime.push_admin_users_changed(0)
        summary = f"Đã cập nhật trạng thái cho {updated} tài khoản."
        if skipped:
            summary += f" Bỏ qua {len(skipped)} tài khoản được bảo vệ."
        return {"ok": True, "updated": updated, "skipped": skipped, "message": summary}

    @app.post("/api/admin/users/{uid}/reset-password")
    def api_reset_admin_user_password(uid: int, payload: AdminResetPasswordRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if len(payload.new_password or "") < 6:
            raise HTTPException(status_code=400, detail="Mật khẩu mới phải có tối thiểu 6 ký tự.")
        target = runtime.db.get_admin_user_by_id(uid)
        if not target:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
        ok, msg = runtime.db.change_admin_password(
            uid,
            "",
            payload.new_password,
            actor_username=user["username"],
            force=True,
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.push_admin_users_changed(uid)
        return {"ok": True, "message": f"Đã đặt lại mật khẩu thành công cho tài khoản '{target['username']}'."}

    @app.put("/api/admin/users/{uid}/classes")
    def api_assign_teacher_classes(uid: int, payload: AdminAssignClassesRequest, user: Annotated[dict, Depends(require_user)]):
        _require_teacher_assigner(user)
        target = runtime.db.get_admin_user_by_id(uid)
        if not target:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
        if target.get("role") != "teacher":
            raise HTTPException(
                status_code=400,
                detail="Chỉ tài khoản có vai trò Giáo viên mới cần phân công lớp giảng dạy.",
            )
        valid_classes = set(runtime.db.get_all_classes(is_mock=0))
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw_c in payload.class_names or []:
            c = str(raw_c or "").strip()
            if c and c in valid_classes and c not in seen:
                seen.add(c)
                cleaned.append(c)

        runtime.db.set_admin_user_classes(uid, cleaned, actor_username=user["username"])
        runtime.push_admin_users_changed(uid)
        cls_display = ", ".join(cleaned) if cleaned else "Chưa phân công"
        return {
            "ok": True,
            "message": f"Đã lưu danh sách lớp phụ trách cho '{target['username']}': {cls_display}.",
            "classes": cleaned,
        }

    @app.delete("/api/admin/users/{uid}")
    def api_delete_admin_user(uid: int, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        if uid == user["id"]:
            raise HTTPException(status_code=400, detail="Bạn không thể tự xóa tài khoản của chính mình.")
        ok, msg = runtime.db.delete_admin_user(uid, actor_username=user["username"])
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        runtime.push_admin_users_changed(0)
        return {"ok": True, "message": msg}

    @app.post("/api/admin/users/batch-delete")
    def api_batch_delete_admin_users(payload: BatchDeleteRequest, user: Annotated[dict, Depends(require_user)]):
        _require_super_admin(user)
        raw_ids = [int(i) for i in (payload.ids or []) if int(i) > 0]
        if not raw_ids:
            raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất một tài khoản.")
        deleted = 0
        skipped: list[str] = []
        seen: set[int] = set()
        for uid in raw_ids:
            if uid in seen:
                continue
            seen.add(uid)
            if uid == user["id"]:
                skipped.append("Không thể tự xóa tài khoản của chính mình.")
                continue
            ok, msg = runtime.db.delete_admin_user(uid, actor_username=user["username"])
            if ok:
                deleted += 1
            else:
                skipped.append(msg)
        if deleted == 0:
            raise HTTPException(status_code=400, detail=skipped[0] if skipped else "Không có tài khoản nào được xóa.")
        runtime.push_admin_users_changed(0)
        summary = f"Đã xóa {deleted} tài khoản khỏi hệ thống."
        if skipped:
            summary += f" Bỏ qua {len(skipped)} tài khoản được bảo vệ."
        return {"ok": True, "deleted": deleted, "skipped": skipped, "message": summary}

    @app.get("/api/admin/audit-logs")
    def api_get_admin_audit_logs(
        user: Annotated[dict, Depends(require_user)],
        limit: int = Query(default=100, ge=1, le=200),
    ):
        _require_super_admin(user)
        raw_logs = runtime.db.get_admin_audit_logs(limit=limit)
        logs = []
        for entry in raw_logs:
            raw_act = str(entry.get("action") or "-")
            logs.append({
                "id": entry.get("id"),
                "timestamp": entry.get("timestamp") or "-",
                "timestamp_fmt": format_datetime_str(entry.get("timestamp") or "-"),
                "username": str(entry.get("username") or "-"),
                "action": raw_act,
                "action_label": ADMIN_AUDIT_ACTION_MAP.get(raw_act, raw_act),
                "details": str(entry.get("details") or "-"),
            })
        return {"logs": logs}

    return app


class EmbeddedWebServer:
    """Chạy máy chủ FastAPI + Uvicorn trên luồng nền nhúng bên trong app desktop PyQt6."""

    def __init__(
        self,
        runtime: WebappRuntime,
        host: str = "0.0.0.0",
        port: int = 8000,
        mdns_host: str = "webapp-smartclassroom.local",
        log_level: str = "warning",
    ):
        self.runtime = runtime
        self.host = host
        self.port = int(port)
        ok_wh, clean_wh, _ = normalize_web_host(mdns_host)
        self.mdns_host = clean_wh if ok_wh else "webapp-smartclassroom.local"
        self.log_level = log_level or "warning"
        self._server = None
        self._thread: threading.Thread | None = None
        self._zeroconf = None
        self._zc_info = None
        self._mdns_ips: list[str] = []
        self._mdns_lock = threading.Lock()
        self._mdns_stop_event = threading.Event()
        self._mdns_keepalive_thread: threading.Thread | None = None
        self._stopped = False
        self.last_error: str = ""

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._server and getattr(self._server, "started", False))

    def _warmup_dns_cache(self, mdns_host: str, port: int):
        try:
            socket.getaddrinfo(mdns_host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except OSError:
            pass

    def _mdns_keepalive_loop(self):
        # Phát lại bản tin mDNS định kỳ (5s sau khởi chạy rồi mỗi 45s) để làm mới TTL trên LAN và tự cập nhật khi đổi IP Wi-Fi
        wait_sec = 5.0
        while not self._mdns_stop_event.wait(wait_sec):
            wait_sec = 45.0
            if self._stopped or not self.is_running:
                break
            current_ips = get_lan_ips()
            with self._mdns_lock:
                zc = self._zeroconf
                info = self._zc_info
                prev_ips = list(self._mdns_ips)
            if zc is None or info is None or (current_ips and current_ips != prev_ips):
                self._start_mdns()
                continue
            try:
                zc.update_service(info)
            except Exception:
                pass

    def _start_mdns(self):
        with self._mdns_lock:
            self._stop_mdns_locked()
            if self._stopped or not self.mdns_host.endswith(".local"):
                return
            stem = self.mdns_host[:-6]
            if not stem or "." in stem:
                return
            try:
                from zeroconf import IPVersion, ServiceInfo, Zeroconf

                ips = get_lan_ips()
                addrs = []
                valid_ips = []
                for ip in ips:
                    try:
                        addrs.append(socket.inet_aton(ip))
                        valid_ips.append(ip)
                    except OSError:
                        pass
                if not addrs:
                    addrs = [socket.inet_aton("127.0.0.1")]
                try:
                    zc = (
                        Zeroconf(interfaces=valid_ips, ip_version=IPVersion.V4Only)
                        if valid_ips
                        else Zeroconf(ip_version=IPVersion.V4Only)
                    )
                except Exception:
                    zc = Zeroconf(ip_version=IPVersion.V4Only)
                info = ServiceInfo(
                    "_http._tcp.local.",
                    f"SmartClassroomWebapp-{self.port}._http._tcp.local.",
                    addresses=addrs,
                    port=self.port,
                    server=f"{self.mdns_host}.",
                )
                # cooperating_responders=True bỏ qua bước dò trùng lặp ~1s để phản hồi truy vấn DNS .local ngay lập tức
                zc.register_service(info, cooperating_responders=True, strict=False)
                self._zeroconf = zc
                self._zc_info = info
                self._mdns_ips = valid_ips
                self._mdns_stop_event.clear()
                if self._mdns_keepalive_thread is None or not self._mdns_keepalive_thread.is_alive():
                    self._mdns_keepalive_thread = threading.Thread(
                        target=self._mdns_keepalive_loop,
                        daemon=True,
                    )
                    self._mdns_keepalive_thread.start()
                threading.Thread(
                    target=self._warmup_dns_cache,
                    args=(self.mdns_host, self.port),
                    daemon=True,
                ).start()
            except Exception as ex:
                print(f"[Webapp LAN] Không đăng ký được mDNS {self.mdns_host}: {ex}")

    def _stop_mdns_locked(self):
        zc = getattr(self, "_zeroconf", None)
        info = getattr(self, "_zc_info", None)
        self._zeroconf = None
        self._zc_info = None
        self._mdns_ips = []
        if zc is not None:
            try:
                if info is not None:
                    zc.unregister_service(info)
            except Exception:
                pass
            try:
                zc.close()
            except Exception:
                pass

    def _stop_mdns(self):
        self._mdns_stop_event.set()
        with self._mdns_lock:
            self._stop_mdns_locked()

    def start(self) -> tuple[bool, str]:
        if self._thread and self._thread.is_alive():
            return True, f"Webapp LAN đang chạy tại cổng {self.port}."

        self._stopped = False

        # Kiểm tra nhanh cổng trước để tránh SystemExit từ uvicorn
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((self.host, self.port))
        except OSError as ex:
            self.last_error = f"Cổng {self.port} đang được sử dụng: {ex}"
            return False, self.last_error
        finally:
            try:
                probe.close()
            except Exception:
                pass

        import uvicorn

        fastapi_app = create_app(self.runtime)
        cfg_kwargs = {
            "host": self.host,
            "port": self.port,
            "log_level": self.log_level,
            "access_log": False,
            "use_colors": False,
        }
        if sys.stderr is None or sys.stdout is None:
            cfg_kwargs["log_config"] = None
        config = uvicorn.Config(fastapi_app, **cfg_kwargs)
        self._server = uvicorn.Server(config)

        def _serve():
            try:
                self._server.run()
            except BaseException as ex:
                self.last_error = str(ex)

        # Khởi tạo mDNS song song với Uvicorn để tên miền .local sẵn sàng ngay khi trình duyệt mở
        mdns_thread = threading.Thread(target=self._start_mdns, daemon=True)
        mdns_thread.start()

        self._thread = threading.Thread(target=_serve, daemon=True)
        self._thread.start()

        deadline = time.time() + 3.0
        while time.time() < deadline:
            if getattr(self._server, "started", False):
                mdns_thread.join(timeout=1.5)
                return True, f"Webapp LAN đã khởi chạy trên cổng {self.port}."
            if not self._thread.is_alive():
                self._stop_mdns()
                return False, self.last_error or f"Không thể khởi chạy Webapp LAN trên cổng {self.port}."
            time.sleep(0.05)
        mdns_thread.join(timeout=1.5)
        return True, f"Đang khởi chạy Webapp LAN trên cổng {self.port}."

    def update_mdns_host(self, mdns_host: str):
        ok_wh, clean_wh, _ = normalize_web_host(mdns_host)
        next_host = clean_wh if ok_wh else "webapp-smartclassroom.local"
        if next_host != self.mdns_host:
            self.mdns_host = next_host
            if self.is_running:
                self._start_mdns()

    def stop(self):
        self._stopped = True
        self._stop_mdns()
        if self._server is not None:
            self._server.should_exit = True
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._server = None
        self._thread = None
