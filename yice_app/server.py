"""HTTP 服务：静态文件 + JSON API + 媒体/录音 Range 响应。"""
from __future__ import annotations

import email.utils
import gzip
import json
import mimetypes
import re
import sys
import time
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .app import App
from .errors import ApiError
from .media import MediaError, serve_file_range
from .recordings import RecordingError
from .settings import Config
from .upstream import UpstreamError

ADMIN_COOKIE = "yice_admin"
STUDENT_COOKIE = "yice_student"
MAX_JSON_BYTES = 2 * 1024 * 1024

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "SAMEORIGIN",
}

CSP = (
    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
    "connect-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "font-src 'self'; base-uri 'none'; form-action 'self'"
)


def _cookie_header(name: str, value: str, max_age: int) -> str:
    return f"{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"


class YiceHandler(BaseHTTPRequestHandler):
    server_version = "YiceWorkbench/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    # ---------- 日志 ----------
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        try:
            text = fmt % args
            # 不把查询串（可能含短时令牌/媒体地址）写入日志
            if "?" in text:
                head, rest = text.split("?", 1)
                tail = rest.split(" ", 1)[1] if " " in rest else ""
                text = head + (" " + tail if tail else "")
            sys.stderr.write(
                f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.address_string()} {text}\n"
            )
        except Exception:
            pass

    # ---------- 基础响应 ----------
    def _drain_unread_body(self) -> None:
        """HTTP/1.1 长连接：响应前消费掉未读取的请求体，避免污染下一次请求。"""
        if getattr(self, "_body_consumed", True):
            return
        self._body_consumed = True
        raw = self.headers.get("Content-Length")
        if not raw:
            return
        try:
            length = int(raw)
        except (TypeError, ValueError):
            self.close_connection = True
            return
        if length <= 0:
            return
        if length > MAX_JSON_BYTES:
            self.close_connection = True
            return
        try:
            self.rfile.read(length)
        except Exception:  # noqa: BLE001
            self.close_connection = True

    def _accepts_gzip(self) -> bool:
        return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    @staticmethod
    def _compressible(content_type: str) -> bool:
        ctype = (content_type or "").lower()
        return (
            ctype.startswith("text/")
            or "json" in ctype
            or "javascript" in ctype
            or "xml" in ctype
            or "svg" in ctype
        )

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        headers: dict[str, str] | None = None,
        cookies: list[str] | None = None,
        compress: bool = True,
    ) -> None:
        self._drain_unread_body()
        hdrs = dict(headers or {})
        if (
            compress
            and len(body) >= 512
            and status not in (204, 304)
            and self._compressible(content_type)
            and "Content-Encoding" not in hdrs
            and self._accepts_gzip()
        ):
            body = gzip.compress(body, compresslevel=5)
            hdrs["Content-Encoding"] = "gzip"
            hdrs.setdefault("Vary", "Accept-Encoding")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        for k, v in hdrs.items():
            self.send_header(k, v)
        for cookie in cookies or []:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_json(
        self,
        status: int,
        data: Any,
        *,
        cookies: list[str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        hdrs = {"Cache-Control": "no-store"}
        if headers:
            hdrs.update(headers)
        self._send_bytes(status, body, "application/json; charset=utf-8", headers=hdrs, cookies=cookies)

    def send_error_json(self, status: int, message: str, extra: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"error": message}
        if extra:
            payload.update(extra)
        try:
            self.send_json(status, payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _cookies(self) -> dict[str, str]:
        raw = self.headers.get("Cookie") or ""
        out: dict[str, str] = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    def _read_body(self, max_bytes: int) -> bytes:
        length_raw = self.headers.get("Content-Length")
        if not length_raw:
            self._body_consumed = True
            return b""
        try:
            length = int(length_raw)
        except ValueError as exc:
            self._body_consumed = True
            self.close_connection = True
            raise ApiError(400, "Content-Length 不合法") from exc
        if length < 0:
            self._body_consumed = True
            self.close_connection = True
            raise ApiError(400, "Content-Length 不合法")
        if length > max_bytes:
            raise ApiError(413, "请求体过大")
        data = self.rfile.read(length)
        self._body_consumed = True
        if len(data) != length:
            self.close_connection = True
            raise ApiError(400, "请求体读取不完整")
        return data

    def _read_json(self, max_bytes: int = MAX_JSON_BYTES) -> dict[str, Any]:
        raw = self._read_body(max_bytes)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "请求体不是合法 JSON") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "请求体需为 JSON 对象")
        return data

    # ---------- 入口 ----------
    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Allow", "GET, HEAD, POST, PUT, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _dispatch(self, method: str) -> None:
        try:
            self._body_consumed = False
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            self._query_params = query
            if not path.startswith("/api/"):
                if method in ("GET", "HEAD"):
                    self._serve_static(path)
                else:
                    self.send_error_json(405, "不支持的请求方法")
                return
            self._dispatch_api(method, path, query)
        except ApiError as exc:
            self.send_error_json(exc.status, exc.message, exc.extra)
        except MediaError as exc:
            self.send_error_json(502, str(exc))
        except RecordingError as exc:
            self.send_error_json(400, str(exc))
        except UpstreamError as exc:
            self.send_error_json(502, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self.send_error_json(500, f"服务器内部错误：{exc.__class__.__name__}")

    # ---------- 静态文件 ----------
    def _serve_static(self, path: str) -> None:
        try:
            decoded = urllib.parse.unquote(path)
        except Exception:
            decoded = path
        if decoded in ("", "/"):
            rel = "index.html"
        else:
            rel = decoded.lstrip("/")
        root = self.app.cfg.public_dir.resolve()
        target = (root / rel).resolve()
        if not target.is_relative_to(root):
            self.send_error_json(403, "禁止访问")
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")
            return
        ctype = STATIC_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        try:
            stat = target.stat()
            mtime = stat.st_mtime
            etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
            last_modified = email.utils.formatdate(mtime, usegmt=True)
            # SECURITY_HEADERS 由 _send_bytes 统一追加，避免重复响应头
            extra: dict[str, str] = {}
            extra["ETag"] = etag
            extra["Last-Modified"] = last_modified
            extra["Cache-Control"] = "no-cache"
            if target.suffix.lower() == ".html":
                extra["Content-Security-Policy"] = CSP
            if self._compressible(ctype):
                extra["Vary"] = "Accept-Encoding"

            inm = self.headers.get("If-None-Match") or ""
            not_modified = bool(inm and (etag in inm or inm.strip() == "*"))
            if not not_modified:
                ims = self.headers.get("If-Modified-Since")
                if ims:
                    try:
                        since = email.utils.parsedate_to_datetime(ims)
                        if since and since.tzinfo is not None and int(mtime) <= int(since.timestamp()):
                            not_modified = True
                    except (TypeError, ValueError, OverflowError):
                        pass
            if not_modified:
                self._drain_unread_body()
                self.send_response(304)
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                return
            data = target.read_bytes()
            self._send_bytes(200, data, ctype, headers=extra)
        except OSError:
            self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")

    # ---------- 鉴权 ----------
    # Web 版用 HttpOnly Cookie；Fish Pocket Mini App 用请求头 / 媒体 URL 查询参数携带令牌
    def _query_first(self, name: str) -> str:
        q = getattr(self, "_query_params", None) or {}
        return str((q.get(name) or [""])[0])

    def _admin_token(self) -> str:
        return (
            self._cookies().get(ADMIN_COOKIE)
            or self.headers.get("X-Yice-Admin-Token")
            or self._query_first("admin_token")
            or ""
        ).strip()

    def _student_token(self) -> str:
        return (
            self._cookies().get(STUDENT_COOKIE)
            or self.headers.get("X-Yice-Student-Token")
            or self._query_first("student_token")
            or ""
        ).strip()

    def _admin(self, required: bool = True) -> dict[str, Any] | None:
        sess = self.app.get_admin_session(self._admin_token())
        if not sess and required:
            raise ApiError(401, "请先登录管理员后台")
        return sess

    def _student(self, required: bool = True) -> dict[str, Any] | None:
        sess = self.app.get_student_session(self._student_token())
        if not sess and required:
            raise ApiError(401, "登录已过期，请重新选择账号")
        return sess

    # ---------- API 分发 ----------
    def _dispatch_api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        app = self.app
        q1 = lambda name, default="": (query.get(name) or [default])[0]  # noqa: E731

        # 全站入口鉴权：除健康检查与管理登录/会话/退出外，所有接口都要求管理员会话。
        # 选号、答题、录音、媒体缓存既在前端登录后使用，也在后端强制校验，避免绕过页面直连。
        public_api_paths = {
            "/api/health",
            "/api/admin/login",
            "/api/admin/session",
            "/api/admin/logout",
        }
        if path not in public_api_paths:
            self._admin()

        # ---- 公共 ----
        if method == "GET" and path == "/api/health":
            self.send_json(
                200,
                {
                    "ok": True,
                    "name": "艺测作业台",
                    "version": __import__("yice_app").__version__,
                    "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
            )
            return
        if method == "GET" and path == "/api/public/accounts":
            self.send_json(200, {"accounts": app.public_accounts()})
            return

        # ---- 学生会话 ----
        if method == "GET" and path == "/api/student/session":
            sess = self._student(required=False)
            if not sess:
                self.send_json(200, {"authenticated": False})
            else:
                self.send_json(200, app.student_session_info(sess))
            return
        if method == "POST" and path == "/api/student/login":
            data = self._read_json()
            try:
                account_id = int(data.get("account_id"))
            except (TypeError, ValueError) as exc:
                raise ApiError(400, "请选择要登录的账号") from exc
            token, account, user = app.student_login(account_id)
            cookie = _cookie_header(STUDENT_COOKIE, token, app.cfg.session_days * 86400)
            self.send_json(200, {"ok": True, "token": token, "account": account, "user": user}, cookies=[cookie])
            return
        if method == "POST" and path == "/api/student/logout":
            app.student_logout(self._student_token())
            cookie = _cookie_header(STUDENT_COOKIE, "", 0)
            self.send_json(200, {"ok": True}, cookies=[cookie])
            return

        # ---- 学生作业 ----
        if method == "GET" and path == "/api/student/homeworks":
            sess = self._student()
            force_refresh = str(q1("refresh") or "").lower() in ("1", "true", "yes")
            self.send_json(200, app.student_homeworks(sess, force_refresh=force_refresh))
            return
        if method == "POST" and path == "/api/student/homeworks/batch-complete":
            sess = self._student()
            data = self._read_json()
            self.send_json(200, app.student_batch_complete(sess, data.get("hw_ids")))
            return
        m = re.match(r"^/api/student/homeworks/([^/]+)/result$", path)
        if method == "GET" and m:
            sess = self._student()
            self.send_json(200, app.student_get_result(sess, m.group(1)))
            return
        m = re.match(r"^/api/student/homeworks/([^/]+)/submit$", path)
        if method == "POST" and m:
            sess = self._student()
            data = self._read_json()
            self.send_json(200, app.student_submit(sess, m.group(1), data))
            return
        m = re.match(r"^/api/student/homeworks/([^/]+)/draft$", path)
        if method == "PUT" and m:
            sess = self._student()
            data = self._read_json()
            self.send_json(200, app.student_save_draft(sess, m.group(1), data))
            return
        m = re.match(r"^/api/student/homeworks/([^/]+)$", path)
        if method == "GET" and m:
            sess = self._student()
            self.send_json(200, app.student_homework_detail(sess, m.group(1)))
            return

        # ---- 录音 ----
        m = re.match(r"^/api/student/recordings/(\d+)/audio$", path)
        if method in ("GET", "HEAD") and m:
            sess = self._student()
            row, file_path = app.student_get_recording(sess, int(m.group(1)))
            serve_file_range(
                self,
                file_path,
                "audio/wav",
                cache_control="private, no-store",
                filename=f"take-{row['id']}.wav",
            )
            return
        if method == "POST" and path == "/api/student/recordings":
            sess = self._student()
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            allowed_audio_types = {
                "",
                "application/octet-stream",
                "audio/wav",
                "audio/x-wav",
                "audio/wave",
                "audio/vnd.wave",
                "audio/mpeg",
                "audio/mp3",
                "audio/mp4",
                "audio/x-m4a",
                "audio/m4a",
                "audio/aac",
                "audio/ogg",
                "audio/webm",
                "audio/flac",
                "audio/x-flac",
            }
            if ctype not in allowed_audio_types:
                raise ApiError(415, "录音仅支持常见音频文件（WAV / MP3 / M4A / AAC / OGG / FLAC / WebM）")
            body = self._read_body(app.cfg.max_recording_bytes)
            duration_ms = None
            try:
                if q1("duration_ms"):
                    duration_ms = int(float(q1("duration_ms")))
            except ValueError:
                duration_ms = None
            filename = q1("filename").strip()[:120]
            label = q1("label").strip() or filename
            rec = app.student_add_recording(
                sess,
                q1("hw_id"),
                q1("q_id"),
                body,
                duration_ms=duration_ms,
                label=label[:80],
                song_name=q1("song_name").strip(),
                hw_title=q1("hw_title").strip(),
            )
            self.send_json(200, {"ok": True, "recording": rec})
            return
        if method == "GET" and path == "/api/student/recordings":
            sess = self._student()
            hw_id = q1("hw_id")
            q_id = q1("q_id")
            library = app.recordings.list_library()
            if hw_id or q_id:
                library = [
                    r
                    for r in library
                    if (not hw_id or r["hw_id"] == hw_id) and (not q_id or r["q_id"] == q_id)
                ]
            self.send_json(
                200,
                {"recordings": [app.recordings.public_library_dict(r) for r in library]},
            )
            return

        # ---- 媒体缓存代理 ----
        if method in ("GET", "HEAD") and path == "/api/media":
            self._student()
            url = q1("url")
            if not url:
                raise ApiError(400, "缺少媒体地址")
            record, hit = app.media.fetch(url)
            file_path = app.media.dir / record["rel_path"]
            serve_file_range(
                self,
                file_path,
                record["content_type"] or "application/octet-stream",
                cache_control="private, max-age=31536000, immutable",
                extra_headers={"X-Cache": "HIT" if hit else "MISS"},
            )
            return

        # ---- 管理员 ----
        if method == "POST" and path == "/api/admin/login":
            data = self._read_json()
            token, admin = app.admin_login(str(data.get("username") or ""), str(data.get("password") or ""))
            cookie = _cookie_header(ADMIN_COOKIE, token, app.cfg.session_days * 86400)
            self.send_json(200, {"ok": True, "token": token, "admin": admin}, cookies=[cookie])
            return
        if method == "GET" and path == "/api/admin/session":
            admin = self._admin(required=False)
            if not admin:
                self.send_json(200, {"authenticated": False})
            else:
                self.send_json(
                    200,
                    {
                        "authenticated": True,
                        "admin": {
                            "username": admin["username"],
                            "must_change_password": admin["must_change_password"],
                        },
                    },
                )
            return
        if method == "POST" and path == "/api/admin/logout":
            app.admin_logout(self._admin_token())
            cookie = _cookie_header(ADMIN_COOKIE, "", 0)
            self.send_json(200, {"ok": True}, cookies=[cookie])
            return
        if method == "POST" and path == "/api/admin/password":
            admin = self._admin()
            data = self._read_json()
            app.admin_change_password(
                admin, str(data.get("current_password") or ""), str(data.get("new_password") or "")
            )
            self.send_json(200, {"ok": True})
            return
        if method == "GET" and path == "/api/admin/overview":
            admin = self._admin()
            self.send_json(200, app.admin_overview(admin))
            return
        if method == "GET" and path == "/api/admin/areas":
            self._admin()
            self.send_json(200, {"areas": app.admin_areas()})
            return
        if method == "GET" and path == "/api/admin/schools":
            self._admin()
            ac3 = q1("ac3")
            keyword = q1("q")
            self.send_json(200, {"schools": app.admin_schools(ac3, keyword)})
            return
        if method == "GET" and path == "/api/admin/accounts":
            self._admin()
            self.send_json(200, {"accounts": app.admin_list_accounts()})
            return
        if method == "POST" and path == "/api/admin/accounts":
            self._admin()
            data = self._read_json()
            self.send_json(200, app.admin_create_account(data))
            return
        m = re.match(r"^/api/admin/accounts/(\d+)/test$", path)
        if method == "POST" and m:
            self._admin()
            self.send_json(200, app.admin_test_account(int(m.group(1))))
            return
        m = re.match(r"^/api/admin/accounts/(\d+)$", path)
        if m and method == "PUT":
            self._admin()
            data = self._read_json()
            self.send_json(200, app.admin_update_account(int(m.group(1)), data))
            return
        if m and method == "DELETE":
            self._admin()
            app.admin_delete_account(int(m.group(1)))
            self.send_json(200, {"ok": True})
            return
        if method == "GET" and path == "/api/admin/recordings":
            self._admin()
            raw_acc = q1("account_id")
            acc_id = None
            if raw_acc:
                try:
                    acc_id = int(raw_acc)
                except ValueError as exc:
                    raise ApiError(400, "账号筛选参数不合法") from exc
            self.send_json(200, {"recordings": app.admin_list_recordings(acc_id)})
            return
        m = re.match(r"^/api/admin/recordings/(\d+)/audio$", path)
        if method in ("GET", "HEAD") and m:
            self._admin()
            row, file_path = app.admin_get_recording(int(m.group(1)))
            serve_file_range(
                self,
                file_path,
                "audio/wav",
                cache_control="private, no-store",
                filename=f"take-{row['id']}.wav",
            )
            return
        m = re.match(r"^/api/admin/recordings/(\d+)$", path)
        if m and method == "PUT":
            self._admin()
            data = self._read_json()
            self.send_json(200, app.admin_update_recording(int(m.group(1)), str(data.get("note") or "")))
            return
        if m and method == "DELETE":
            self._admin()
            self.send_json(200, app.admin_delete_recording(int(m.group(1))))
            return
        if method == "GET" and path == "/api/admin/presets":
            self._admin()
            self.send_json(200, app.admin_list_presets(q1("hw_id"), q1("q")))
            return
        if method == "POST" and path == "/api/admin/presets/sync":
            self._admin()
            data = self._read_json()
            raw_acc = data.get("account_id")
            acc_id = None
            if raw_acc not in (None, ""):
                try:
                    acc_id = int(raw_acc)
                except (TypeError, ValueError) as exc:
                    raise ApiError(400, "账号参数不合法") from exc
            self.send_json(200, app.admin_sync_presets(account_id=acc_id))
            return
        m = re.match(r"^/api/admin/presets/(\d+)/reset$", path)
        if method == "POST" and m:
            self._admin()
            self.send_json(200, app.admin_reset_preset(int(m.group(1))))
            return
        m = re.match(r"^/api/admin/presets/(\d+)$", path)
        if m and method == "PUT":
            self._admin()
            data = self._read_json()
            self.send_json(200, app.admin_update_preset(int(m.group(1)), data.get("answer")))
            return
        if m and method == "DELETE":
            self._admin()
            self.send_json(200, app.admin_delete_preset(int(m.group(1))))
            return
        if method == "POST" and path == "/api/admin/cache/clear":
            self._admin()
            stats = app.media.clear()
            self.send_json(200, {"ok": True, "media": stats})
            return

        raise ApiError(404, "接口不存在")


class YiceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], app: App):
        self.app = app
        super().__init__(addr, YiceHandler)


def create_server(cfg: Config | None = None) -> tuple[YiceServer, App]:
    cfg = cfg or Config.from_env()
    app = App(cfg)
    server = YiceServer((cfg.host, cfg.port), app)
    return server, app
