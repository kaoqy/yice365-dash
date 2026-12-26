"""艺测学生端上游 API 客户端（纯标准库）。

接口约定见 FLOW.md：公共头 platform/version，Authorization 直接放 JWT（无 Bearer）。
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

from .settings import DEFAULT_UA


class UpstreamListCache:
    """短 TTL 的上游作业列表缓存，减少一次页面/提交中的重复 list 请求。"""

    def __init__(self, ttl: float = 15.0):
        self.ttl = float(ttl)
        self._lock = threading.Lock()
        self._items: dict[tuple[Any, ...], tuple[float, Any]] = {}

    def get(self, key: tuple[Any, ...]) -> Any | None:
        now = time.monotonic()
        with self._lock:
            item = self._items.get(key)
            if not item:
                return None
            expires, value = item
            if expires <= now:
                self._items.pop(key, None)
                return None
            return copy.deepcopy(value)

    def set(self, key: tuple[Any, ...], value: Any) -> None:
        with self._lock:
            self._items[key] = (time.monotonic() + self.ttl, copy.deepcopy(value))

    def invalidate(self, scope: Any = None) -> None:
        with self._lock:
            if scope is None:
                self._items.clear()
            else:
                self._items = {k: v for k, v in self._items.items() if k[0] != scope}

QUESTION_TYPES = {
    "single": "单选题",
    "multi": "多选题",
    "judge": "判断题",
    "gapfilling": "填空题",
    "pair": "连线题",
    "dnd": "拖拽题",
    "singing": "演唱题",
    "rhythm": "节奏题",
    "fillcolor": "填色题",
    "structural": "构图题",
    "subjective": "主观题",
    "performance": "演奏题",
    "newSuite": "套题",
    "suite": "套题",
    "perspective": "透视题",
    "pointLine": "点线题",
    "musicSuite": "操作题",
    "singingSuite": "演唱题(多选一)",
    "Jigsaw": "拼图题",
    "simpleDiscription": "简述题",
    "composing": "编创题",
    "puzzle": "拼谱题",
    "composition": "实践题",
    "IT": "信息操作",
    "matchcolour": "配色题",
    "modelsinging": "模唱题",
    "twopatterns": "二方纹样题",
    "fourpatterns": "四方纹样题",
    "sorting": "排序题",
    "word_hx": "Word",
    "excel_hx": "Excel",
}

SUBJECT_NAMES = {"mu": "音乐", "ar": "美术"}


class UpstreamError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, code: Any = None, payload: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.payload = payload


def cdn_url(path: str, cdn_base: str) -> str:
    """把题目里的资源路径拼成 CDN 绝对地址（逻辑同上游 fillCdnDomain）。"""
    if not path:
        return ""
    path = str(path)
    if path.startswith("http://") or path.startswith("https://"):
        return path
    suffix = path
    if ".com" in suffix:
        suffix = suffix[suffix.index(".com") + 4 :]
    elif ".cn" in suffix:
        suffix = suffix[suffix.index(".cn") + 3 :]
    if not suffix.startswith("/"):
        suffix = "/" + suffix
    return cdn_base.rstrip("/") + suffix


def proxy_media_url(abs_url: str) -> str:
    if not abs_url:
        return ""
    return "/api/media?url=" + urllib.parse.quote(abs_url, safe="")


def jwt_exp(token: str) -> int:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return int(data.get("exp") or 0)
    except Exception:
        return 0


def _multipart(fields: list[tuple[str, bytes]], files: list[tuple[str, str, bytes, str]]):
    boundary = "----WebKitFormBoundary" + uuid.uuid4().hex
    body = bytearray()
    for name, value in fields:
        body += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        body += value + b"\r\n"
    for name, filename, data, ctype in files:
        body += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'
        ).encode("utf-8")
        body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode("utf-8")
    return boundary, bytes(body)


class UpstreamClient:
    def __init__(
        self,
        base: str,
        cdn_base: str = "",
        user_agent: str = DEFAULT_UA,
        timeout: int = 25,
        list_cache: UpstreamListCache | None = None,
        cache_scope: Any = None,
    ):
        self.base = base.rstrip("/")
        self.cdn_base = cdn_base.rstrip("/")
        self.ua = user_agent
        self.timeout = timeout
        self.token = ""
        self.token_exp = 0
        self.list_cache = list_cache
        self.cache_scope = cache_scope

    # ---------- 基础请求 ----------
    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        *,
        token: bool = True,
        timeout: int | None = None,
        headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> Any:
        url = path if path.startswith("http") else self.base + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(clean)
        req_headers = {"platform": "11", "version": "1.0.0", "User-Agent": self.ua}
        if token and self.token:
            req_headers["Authorization"] = self.token
        if headers:
            req_headers.update(headers)
        data = raw_body
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                text = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            payload = None
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                pass
            msg = None
            if isinstance(payload, dict):
                msg = payload.get("error_msg") or payload.get("msg") or payload.get("message")
            if not msg:
                msg = f"HTTP {exc.code} {method} {path}: {raw[:160]}"
            raise UpstreamError(str(msg), status=exc.code, payload=payload) from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise UpstreamError(f"无法连接艺测服务器：{reason}") from exc
        except TimeoutError as exc:
            raise UpstreamError("连接艺测服务器超时，请稍后重试") from exc
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise UpstreamError(f"艺测返回了非 JSON 响应（{path}）") from exc
        if isinstance(payload, dict) and payload.get("code") not in (None, 200):
            raise UpstreamError(
                str(payload.get("msg") or payload.get("error_msg") or f"上游返回 code={payload.get('code')}"),
                code=payload.get("code"),
                payload=payload,
            )
        if isinstance(payload, dict) and "data" in payload:
            return payload["data"]
        return payload

    # ---------- 认证 ----------
    def login(self, login_name: str, password: str, school_id: str) -> dict[str, Any]:
        pw_md5 = hashlib.md5(password.encode("utf-8")).hexdigest()
        data = self._request(
            "POST",
            "/v2/sessions",
            body={
                "login_name": login_name,
                "password": pw_md5,
                "school_id": school_id,
                "type": 2,
            },
            token=False,
        )
        if not isinstance(data, dict) or not data.get("Authorization"):
            raise UpstreamError("艺测登录响应缺少 Authorization")
        self.token = data["Authorization"]
        self.token_exp = jwt_exp(self.token)
        return data

    # ---------- 基础数据 ----------
    def divisions(self) -> Any:
        return self._request("GET", "/v2/divisions", token=False)

    def schools(self, area_code: str) -> Any:
        return self._request("GET", "/v2/authorities", params={"ac3": area_code}, token=False)

    # ---------- 作业 ----------
    def homework_list(self, type_: int, subject: str | None = None) -> list[dict[str, Any]]:
        key = (self.cache_scope, int(type_), subject or "")
        if self.list_cache is not None:
            cached = self.list_cache.get(key)
            if cached is not None:
                return cached
        params: dict[str, Any] = {"type": type_}
        if subject:
            params["subject"] = subject
        data = self._request("GET", "/v2/homework/list", params=params)
        rows = data if isinstance(data, list) else []
        if self.list_cache is not None:
            self.list_cache.set(key, rows)
        return rows

    def questions(self, ids: list[str], type_: int = 1) -> list[dict[str, Any]]:
        data = self._request(
            "POST", "/v2/questions/getByIds", body={"ids": list(ids), "type": type_}
        )
        return data if isinstance(data, list) else []

    def get_submit(self, hw_id: str, s_id: str) -> dict[str, Any]:
        data = self._request(
            "GET", "/v2/homework/getSubmit", params={"hwId": hw_id, "sId": s_id}
        )
        return data if isinstance(data, dict) else {}

    def submit(
        self,
        hw_id: str,
        commits: dict[str, Any],
        type_: int = 1,
        *,
        device_info: str | None = None,
        question_count: int | None = None,
    ) -> Any:
        body: dict[str, Any] = {
            "commits": commits,
            "hwId": hw_id,
            "type": type_,
            "deviceInfo": device_info or self.ua,
        }
        if type_ == 2:
            body["score"] = -1
            body["qc"] = question_count if question_count is not None else len(commits)
            body["mc"] = 0
        return self._request("POST", "/v2/homework/submit", body=body)

    def sing_upload(self, qid: str, filename: str, data: bytes, ctype: str = "audio/wav") -> dict[str, Any]:
        boundary, body = _multipart(
            [("singId", qid.encode("utf-8"))],
            [("filename", filename, data, ctype)],
        )
        try:
            result = self._request(
                "POST",
                "/v3/exams/singupload",
                token=True,
                timeout=60,
                raw_body=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
        except UpstreamError:
            raise
        if not isinstance(result, dict) or not result.get("singurl"):
            raise UpstreamError("录音上传响应缺少 singurl")
        return result


class UpstreamSession:
    """绑定某个学生账号的上游会话：过期或 401/403 时自动重登一次。"""

    def __init__(self, app, session_row: dict[str, Any], account_row: dict[str, Any]):
        self.app = app
        self.session = session_row
        self.account = account_row
        self.client = UpstreamClient(
            app.cfg.upstream_base,
            app.cfg.cdn_base,
            app.cfg.user_agent,
            list_cache=getattr(app, "_upstream_list_cache", None),
            cache_scope=int(session_row.get("account_id") or 0),
        )
        self.client.token = session_row.get("upstream_token") or ""
        self.client.token_exp = int(session_row.get("upstream_exp") or 0)

    def _relogin(self) -> dict[str, Any]:
        from .crypto import decrypt_text

        password = decrypt_text(self.app.key, self.account["password_enc"])
        data = self.client.login(
            self.account["login_name"], password, self.account["school_id"]
        )
        self.app.update_student_upstream(
            self.session["token_hash"], self.client.token, self.client.token_exp
        )
        self.session["upstream_token"] = self.client.token
        self.session["upstream_exp"] = self.client.token_exp
        return data

    def call(self, fn):
        if not self.client.token or self.client.token_exp < time.time() + 90:
            self._relogin()
        try:
            return fn(self.client)
        except UpstreamError as exc:
            if exc.status in (401, 403):
                self._relogin()
                return fn(self.client)
            raise

    def login_fresh(self) -> dict[str, Any]:
        """新建客户端强制登录（用于管理员校验账号）。"""
        return self._relogin()
