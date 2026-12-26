"""应用服务层：鉴权、账号管理、作业流程、录音与提交。"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from typing import Any

from . import __version__
from .crypto import decrypt_text, encrypt_text, hash_password, load_or_create_key, verify_password
from .db import Database, iso_in_days, now_iso
from .errors import ApiError
from .media import MediaCache
from .recordings import RecordingError, RecordingStore
from .services import (
    PRESET_ANSWER_KINDS,
    auto_fill_answer,
    build_homework_item,
    canonical_preset_answer,
    collect_raw_media_urls,
    fetch_homework_meta,
    fetch_remaining_homeworks,
    flatten_areas,
    initial_state_from_submission,
    is_homework_open,
    normalize_answer_for_submit,
    normalize_question,
    preset_question_snapshot,
    result_summary,
)
from .settings import Config
from .upstream import (
    SUBJECT_NAMES,
    UpstreamClient,
    UpstreamError,
    UpstreamListCache,
    UpstreamSession,
    cdn_url,
    proxy_media_url,
)

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _safe_id(value: str, label: str = "ID") -> str:
    value = str(value or "").strip()
    if not _SAFE_ID.match(value):
        raise ApiError(400, f"{label} 格式不合法")
    return value


def _json_loads(text: str | None, default: Any):
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        cfg.ensure_dirs()
        self.key = load_or_create_key(cfg.key_path)
        self.db = Database(cfg.db_path, self.key, cfg.default_admin_user, cfg.default_admin_password)
        self.media = MediaCache(cfg, self.db)
        self.recordings = RecordingStore(cfg, self.db)
        self.public_upstream = UpstreamClient(cfg.upstream_base, cfg.cdn_base, cfg.user_agent)
        # 性能缓存：上游作业列表短 TTL 缓存 + 学作业列表短 TTL 缓存 + 批量完成上下文
        self._upstream_list_cache = UpstreamListCache(ttl=15.0)
        self._homework_cache_lock = threading.Lock()
        self._homework_cache: dict[int, tuple[float, dict[str, Any]]] = {}
        self._homework_cache_ttl = 12.0
        self._batch_local = threading.local()
        self._backfill_recording_metadata()

    def _invalidate_student_caches(self, account_id: int) -> None:
        account_id = int(account_id)
        self._upstream_list_cache.invalidate(account_id)
        with self._homework_cache_lock:
            self._homework_cache.pop(account_id, None)

    def _backfill_recording_metadata(self) -> None:
        """为旧录音补齐曲目、作业标题、来源账号，并把旧 remote_url 迁入按题目缓存表。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT r.*, a.label AS alabel, a.student_name AS aname, a.login_name AS alogin"
                " FROM recordings r LEFT JOIN accounts a ON a.id=r.account_id"
                " WHERE r.song_name='' OR r.hw_title='' OR r.origin_label=''"
                " OR (r.remote_url<>'' AND NOT EXISTS (SELECT 1 FROM recording_uploads u WHERE u.recording_id=r.id))"
            ).fetchall()
            if not rows:
                return
            song_map: dict[str, str] = {}
            for kv in conn.execute("SELECT value_json FROM kv_cache WHERE key LIKE 'detail:%'").fetchall():
                meta = _json_loads(kv["value_json"], {})
                for raw_q in (meta or {}).get("questions_raw") or []:
                    if not isinstance(raw_q, dict):
                        continue
                    qid = str(raw_q.get("_id") or "")
                    if not qid or qid in song_map:
                        continue
                    name = ""
                    if raw_q.get("singing"):
                        singing = raw_q["singing"]
                        first = singing[0] if isinstance(singing, list) and singing else {}
                        if isinstance(first, dict):
                            name = str(first.get("lyricName") or "")
                    if not name:
                        name = str((raw_q.get("question") or {}).get("text") or "")
                    if name:
                        song_map[qid] = name[:80]
            hw_titles: dict[tuple[int, str], str] = {}
            for sub in conn.execute(
                "SELECT account_id, hw_id, hw_title FROM submissions WHERE hw_title<>'' ORDER BY id ASC"
            ).fetchall():
                hw_titles[(int(sub["account_id"]), str(sub["hw_id"]))] = str(sub["hw_title"])
            for row in rows:
                label = (
                    row["origin_label"]
                    or row["alabel"]
                    or row["aname"]
                    or row["alogin"]
                    or f"账号 {row['account_id']}"
                )
                hw_title = row["hw_title"] or hw_titles.get((int(row["account_id"]), str(row["hw_id"])), "")
                song_name = row["song_name"] or song_map.get(str(row["q_id"]), "")
                conn.execute(
                    "UPDATE recordings SET origin_label=?, hw_title=?, song_name=? WHERE id=?",
                    (label, hw_title, song_name, row["id"]),
                )
                if row["remote_url"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO recording_uploads(recording_id, q_id, remote_url, uploaded_at)"
                        " VALUES(?,?,?,?)",
                        (row["id"], row["q_id"], row["remote_url"], row["remote_uploaded_at"] or now_iso()),
                    )

    # ================= 通用 =================
    def _kv_get(self, key: str) -> Any:
        with self.db.connect() as conn:
            row = conn.execute("SELECT value_json FROM kv_cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        return _json_loads(row["value_json"], None)

    def _kv_set(self, key: str, value: Any) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO kv_cache(key, value_json, updated_at) VALUES(?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), now_iso()),
            )

    def _friendly_upstream(self, exc: UpstreamError) -> str:
        msg = exc.message or str(exc)
        if exc.code == 300012 or "密码错误" in msg:
            return "学号或密码错误，请到管理员后台检查账号配置"
        if "无法连接" in msg or "超时" in msg:
            return msg
        return f"艺测服务返回错误：{msg}"

    @staticmethod
    def _normalize_user(data: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": data.get("_id") or data.get("id") or "",
            "name": data.get("name") or "",
            "sn": data.get("sn") or "",
            "school": data.get("aName") or data.get("school") or "",
            "school_id": data.get("aId") or data.get("school_id") or "",
            "grade": data.get("grade"),
            "klass": data.get("klass"),
            "idn": data.get("idn") or "",
        }

    # ================= 管理员会话 =================
    def admin_login(self, username: str, password: str) -> tuple[str, dict[str, Any]]:
        username = (username or "").strip()
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM admins WHERE username=?", (username,)).fetchone()
        if not row or not verify_password(password or "", row["password_hash"]):
            raise ApiError(401, "管理员账号或密码错误")
        token = secrets.token_urlsafe(32)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO admin_sessions(token_hash, username, created_at, expires_at) VALUES(?,?,?,?)",
                (_hash_token(token), username, now_iso(), iso_in_days(self.cfg.session_days)),
            )
        return token, self._admin_public(row)

    @staticmethod
    def _admin_public(row: Any) -> dict[str, Any]:
        return {
            "username": row["username"],
            "must_change_password": bool(row["must_change_password"]),
        }

    def get_admin_session(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        token_hash = _hash_token(token)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT s.token_hash, s.expires_at, a.username, a.must_change_password"
                " FROM admin_sessions s JOIN admins a ON a.username=s.username"
                " WHERE s.token_hash=?",
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] <= now_iso():
                conn.execute("DELETE FROM admin_sessions WHERE token_hash=?", (token_hash,))
                return None
        return {
            "token_hash": row["token_hash"],
            "username": row["username"],
            "must_change_password": bool(row["must_change_password"]),
        }

    def admin_logout(self, token: str | None) -> None:
        if token:
            with self.db.connect() as conn:
                conn.execute("DELETE FROM admin_sessions WHERE token_hash=?", (_hash_token(token),))

    def admin_change_password(self, admin: dict[str, Any], current: str, new: str) -> None:
        if not isinstance(new, str) or len(new) < 6:
            raise ApiError(400, "新密码至少需要 6 位")
        if new == current:
            raise ApiError(400, "新密码不能与当前密码相同")
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM admins WHERE username=?", (admin["username"],)).fetchone()
            if not row or not verify_password(current or "", row["password_hash"]):
                raise ApiError(400, "当前密码不正确")
            conn.execute(
                "UPDATE admins SET password_hash=?, must_change_password=0, updated_at=? WHERE username=?",
                (hash_password(new), now_iso(), admin["username"]),
            )
            conn.execute(
                "DELETE FROM admin_sessions WHERE username=? AND token_hash<>?",
                (admin["username"], admin["token_hash"]),
            )

    # ================= 学生账号（后台配置） =================
    def _account_row(self, account_id: int) -> Any:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id=?", (int(account_id),)).fetchone()
        if not row:
            raise ApiError(404, "账号不存在")
        return row

    @staticmethod
    def _account_public(row: Any, *, admin: bool = False) -> dict[str, Any]:
        label = (row["label"] or "").strip()
        student_name = (row["student_name"] or "").strip()
        display = label or student_name or row["login_name"]
        out = {
            "id": row["id"],
            "label": row["label"] or "",
            "display_name": display,
            "login_name": row["login_name"],
            "school_id": row["school_id"],
            "school_name": row["school_name"] or "",
            "area_code": row["area_code"] or "",
            "student_name": student_name,
            "student_sn": row["student_sn"] or "",
            "grade": row["grade"] or "",
            "klass": row["klass"] or "",
            "last_login_at": row["last_login_at"],
        }
        if admin:
            out.update(
                {
                    "remark": row["remark"] or "",
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "has_password": bool(row["password_enc"]),
                }
            )
        return out

    def _verify_student(self, login_name: str, password: str, school_id: str) -> dict[str, Any]:
        client = UpstreamClient(self.cfg.upstream_base, self.cfg.cdn_base, self.cfg.user_agent)
        try:
            data = client.login(login_name, password, school_id)
        except UpstreamError as exc:
            status = 400 if exc.status in (400, 401, 403) or exc.code == 300012 else 502
            raise ApiError(status, f"艺测登录校验失败：{self._friendly_upstream(exc)}") from exc
        return self._normalize_user(data)

    def admin_list_accounts(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
            rec_counts = {
                r["account_id"]: r["n"]
                for r in conn.execute(
                    "SELECT account_id, COUNT(*) AS n FROM recordings GROUP BY account_id"
                ).fetchall()
            }
            sub_counts = {
                r["account_id"]: r["n"]
                for r in conn.execute(
                    "SELECT account_id, COUNT(*) AS n FROM submissions GROUP BY account_id"
                ).fetchall()
            }
        out = []
        for row in rows:
            item = self._account_public(row, admin=True)
            item["recording_count"] = int(rec_counts.get(row["id"], 0))
            item["submission_count"] = int(sub_counts.get(row["id"], 0))
            out.append(item)
        return out

    def admin_create_account(self, data: dict[str, Any]) -> dict[str, Any]:
        login_name = str(data.get("login_name") or "").strip()
        password = str(data.get("password") or "")
        school_id = str(data.get("school_id") or "").strip()
        school_name = str(data.get("school_name") or "").strip()
        area_code = str(data.get("area_code") or "").strip()
        label = str(data.get("label") or "").strip()[:60]
        remark = str(data.get("remark") or "").strip()[:300]
        if not login_name:
            raise ApiError(400, "请填写学号或手机号")
        if not password:
            raise ApiError(400, "请填写登录密码")
        if not school_id:
            raise ApiError(400, "请选择或填写学校")
        user = self._verify_student(login_name, password, school_id)
        ts = now_iso()
        enc = encrypt_text(self.key, password)
        try:
            with self.db.connect() as conn:
                cur = conn.execute(
                    "INSERT INTO accounts(label, login_name, password_enc, school_id, school_name, area_code,"
                    " remark, student_name, student_sn, grade, klass, created_at, updated_at, last_login_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        label,
                        login_name,
                        enc,
                        school_id,
                        school_name or user.get("school") or "",
                        area_code,
                        remark,
                        user.get("name") or "",
                        user.get("sn") or login_name,
                        str(user.get("grade") if user.get("grade") is not None else ""),
                        str(user.get("klass") if user.get("klass") is not None else ""),
                        ts,
                        ts,
                        None,
                    ),
                )
                account_id = cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ApiError(409, "该学校下已存在相同学号的账号") from exc
        row = self._account_row(account_id)
        return {"account": self._account_public(row, admin=True), "verification": user}

    def admin_update_account(self, account_id: int, data: dict[str, Any]) -> dict[str, Any]:
        row = self._account_row(account_id)
        login_name = str(data.get("login_name") or row["login_name"]).strip()
        school_id = str(data.get("school_id") or row["school_id"]).strip()
        school_name = str(data.get("school_name") if data.get("school_name") is not None else row["school_name"]).strip()
        area_code = str(data.get("area_code") if data.get("area_code") is not None else row["area_code"]).strip()
        label = str(data.get("label") if data.get("label") is not None else row["label"]).strip()[:60]
        remark = str(data.get("remark") if data.get("remark") is not None else row["remark"]).strip()[:300]
        new_password = data.get("password")
        has_new_password = isinstance(new_password, str) and new_password != ""
        old_password = decrypt_text(self.key, row["password_enc"])
        password_for_verify = new_password if has_new_password else old_password
        if not login_name:
            raise ApiError(400, "请填写学号或手机号")
        if not school_id:
            raise ApiError(400, "请选择或填写学校")

        creds_changed = (
            login_name != row["login_name"]
            or school_id != row["school_id"]
            or has_new_password
        )
        user = None
        if creds_changed:
            user = self._verify_student(login_name, password_for_verify, school_id)
        enc = encrypt_text(self.key, password_for_verify) if has_new_password else row["password_enc"]
        ts = now_iso()
        student_name = (user.get("name") if user else row["student_name"]) or ""
        student_sn = (user.get("sn") if user else row["student_sn"]) or login_name
        grade = str(user.get("grade") if user and user.get("grade") is not None else row["grade"] or "")
        klass = str(user.get("klass") if user and user.get("klass") is not None else row["klass"] or "")
        try:
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE accounts SET label=?, login_name=?, password_enc=?, school_id=?, school_name=?,"
                    " area_code=?, remark=?, student_name=?, student_sn=?, grade=?, klass=?, updated_at=?"
                    " WHERE id=?",
                    (
                        label,
                        login_name,
                        enc,
                        school_id,
                        school_name or (user.get("school") if user else "") or row["school_name"] or "",
                        area_code,
                        remark,
                        student_name,
                        student_sn,
                        grade,
                        klass,
                        ts,
                        int(account_id),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ApiError(409, "该学校下已存在相同学号的账号") from exc
        updated = self._account_row(account_id)
        return {"account": self._account_public(updated, admin=True), "verification": user}

    def admin_delete_account(self, account_id: int) -> None:
        row = self._account_row(account_id)
        account_id = int(row["id"])
        # 注意：本地音频是共享录音库，删除账号时保留录音文件与记录（origin_label 已保存来源快照）
        with self.db.connect() as conn:
            conn.execute("DELETE FROM student_sessions WHERE account_id=?", (account_id,))
            conn.execute("DELETE FROM drafts WHERE account_id=?", (account_id,))
            conn.execute("DELETE FROM submissions WHERE account_id=?", (account_id,))
            conn.execute("DELETE FROM kv_cache WHERE key LIKE ? OR key LIKE ?", (f"homeworks:{account_id}", f"detail:{account_id}:%"))
            conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))

    def admin_test_account(self, account_id: int) -> dict[str, Any]:
        row = self._account_row(account_id)
        password = decrypt_text(self.key, row["password_enc"])
        client = UpstreamClient(self.cfg.upstream_base, self.cfg.cdn_base, self.cfg.user_agent)
        try:
            data = client.login(row["login_name"], password, row["school_id"])
        except UpstreamError as exc:
            status = 400 if exc.status in (400, 401, 403) or exc.code == 300012 else 502
            raise ApiError(status, f"测试登录失败：{self._friendly_upstream(exc)}") from exc
        user = self._normalize_user(data)
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE accounts SET student_name=?, student_sn=?, grade=?, klass=?, updated_at=? WHERE id=?",
                (
                    user.get("name") or row["student_name"],
                    user.get("sn") or row["student_sn"],
                    str(user.get("grade") if user.get("grade") is not None else row["grade"]),
                    str(user.get("klass") if user.get("klass") is not None else row["klass"]),
                    now_iso(),
                    int(account_id),
                ),
            )
        return {"ok": True, "user": user}

    def admin_areas(self) -> list[dict[str, str]]:
        cached = self._kv_get("areas")
        try:
            raw = self.public_upstream.divisions()
            areas = flatten_areas(raw)
            if areas:
                self._kv_set("areas", areas)
                return areas
        except UpstreamError as exc:
            if cached:
                return cached
            raise ApiError(502, self._friendly_upstream(exc)) from exc
        return cached or []

    def admin_schools(self, ac3: str, q: str = "") -> list[dict[str, Any]]:
        ac3 = str(ac3 or "").strip()
        if not re.match(r"^\d{4,12}$", ac3):
            raise ApiError(400, "区县代码不合法")
        cache_key = f"schools:{ac3}"
        cached = self._kv_get(cache_key)
        schools = cached
        if not schools:
            try:
                raw = self.public_upstream.schools(ac3)
            except UpstreamError as exc:
                raise ApiError(502, self._friendly_upstream(exc)) from exc
            schools = []
            for item in raw or []:
                if not isinstance(item, dict):
                    continue
                schools.append(
                    {
                        "id": str(item.get("_id") or ""),
                        "name": str(item.get("name") or ""),
                        "period": item.get("period"),
                        "ac3": str(item.get("ac3") or ac3),
                    }
                )
            if schools:
                self._kv_set(cache_key, schools)
        keyword = (q or "").strip().lower()
        if keyword:
            schools = [s for s in schools if keyword in s["name"].lower()]
        return schools

    def admin_overview(self, admin: dict[str, Any]) -> dict[str, Any]:
        with self.db.connect() as conn:
            account_count = conn.execute("SELECT COUNT(*) AS n FROM accounts").fetchone()["n"]
            submission_count = conn.execute("SELECT COUNT(*) AS n FROM submissions").fetchone()["n"]
            active_sessions = conn.execute(
                "SELECT COUNT(*) AS n FROM student_sessions WHERE expires_at>?", (now_iso(),)
            ).fetchone()["n"]
            rows = conn.execute(
                "SELECT s.*, a.label AS account_label, a.login_name AS account_login_name,"
                " a.student_name AS account_student_name, a.school_name AS account_school_name"
                " FROM submissions s LEFT JOIN accounts a ON a.id=s.account_id"
                " ORDER BY s.id DESC LIMIT 12"
            ).fetchall()
        recent = []
        for row in rows:
            score_json = _json_loads(row["score_json"], {})
            commits = score_json.get("commits") if isinstance(score_json, dict) else None
            total = None
            full = None
            pending = False
            if isinstance(commits, dict) and commits:
                total = 0.0
                full = 0.0
                for c in commits.values():
                    if not isinstance(c, dict):
                        continue
                    if isinstance(c.get("score"), (int, float)) and c["score"] >= 0:
                        total += float(c["score"])
                    elif c.get("isAnswered"):
                        pending = True
                    if isinstance(c.get("fullScore"), (int, float)):
                        full += float(c["fullScore"])
                total = round(total, 2)
                full = round(full, 2)
            elif isinstance(score_json, dict) and isinstance(score_json.get("score"), (int, float)):
                total = round(float(score_json["score"]), 2)
            recent.append(
                {
                    "id": row["id"],
                    "account_id": row["account_id"],
                    "account_label": row["account_label"] or row["account_student_name"] or row["account_login_name"] or f"账号 {row['account_id']}",
                    "account_login_name": row["account_login_name"] or "",
                    "hw_id": row["hw_id"],
                    "hw_title": row["hw_title"] or row["hw_id"],
                    "submitted_at": row["submitted_at"],
                    "total_score": total,
                    "full_score": full,
                    "score_pending": pending if isinstance(commits, dict) and commits else False,
                }
            )
        return {
            "admin": admin,
            "version": __version__,
            "data_dir": str(self.cfg.data_dir),
            "stats": {
                "accounts": int(account_count),
                "active_student_sessions": int(active_sessions),
                "submissions": int(submission_count),
                "recordings": self.recordings.stats(),
                "media": self.media.stats(),
            },
            "recent_submissions": recent,
        }

    def _admin_recording_item(self, row: Any) -> dict[str, Any]:
        item = self.recordings.public_dict(row, play_url_prefix="/api/admin/recordings")
        item.update(
            {
                "account_id": row["account_id"],
                "account_label": row.get("account_label") or row.get("origin_label") or f"账号 {row['account_id']}",
                "origin_label": row.get("origin_label") or row.get("account_label") or f"账号 {row['account_id']}",
                "account_login_name": row.get("account_login_name") or "",
                "account_school_name": row.get("account_school_name") or "",
                "hw_title": row.get("hw_title") or row["hw_id"],
                "song_name": row.get("song_name") or "",
                "note": row.get("note") or "",
                "origin_q_id": row["q_id"],
                "origin_hw_id": row["hw_id"],
                "origin_account_id": row["account_id"],
            }
        )
        return item

    def admin_list_recordings(self, account_id: int | None = None) -> list[dict[str, Any]]:
        rows = self.recordings.list_all(account_id)
        return [self._admin_recording_item(row) for row in rows]

    def admin_update_recording(self, recording_id: int, note: str) -> dict[str, Any]:
        try:
            row = self.recordings.update_note(int(recording_id), note)
        except RecordingError as exc:
            status = 404 if "不存在" in str(exc) else 400
            raise ApiError(status, str(exc)) from exc
        # 返回更新后的完整管理端条目，方便前端局部刷新
        for item in self.admin_list_recordings(None):
            if int(item["id"]) == int(row["id"]):
                return {"ok": True, "recording": item}
        return {"ok": True, "note": row.get("note") or ""}

    def admin_delete_recording(self, recording_id: int) -> dict[str, Any]:
        try:
            row = self.recordings.delete(int(recording_id))
        except RecordingError as exc:
            raise ApiError(404, str(exc)) from exc
        return {"ok": True, "id": int(row["id"])}

    # ================= 题库预设答案 =================
    def _preset_row(self, preset_id: int) -> Any:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM question_presets WHERE id=?", (int(preset_id),)
            ).fetchone()
        if not row:
            raise ApiError(404, "预设不存在")
        return row

    @staticmethod
    def _preset_public(row: Any) -> dict[str, Any]:
        question = _json_loads(row["question_json"], {})
        answer = _json_loads(row["answer_json"], None)
        standard = _json_loads(row["standard_answer_json"], None)
        customized = answer is not None and answer != standard
        return {
            "id": row["id"],
            "hw_id": row["hw_id"],
            "hw_title": row["hw_title"],
            "subject": row["subject"],
            "subject_name": row["subject_name"],
            "q_id": row["q_id"],
            "q_order": row["q_order"],
            "q_type": row["q_type"],
            "q_type_name": row["q_type_name"],
            "question_text": row["question_text"],
            "question": question,
            "answer": answer,
            "standard_answer": standard,
            "customized": customized,
            "has_answer": answer is not None,
            "source": row["source"],
            "note": row["note"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _presets_for_homework(self, hw_id: str) -> dict[str, dict[str, Any]]:
        """返回某份作业下已设置的预设答案，按 q_id 索引。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT q_id, answer_json, standard_answer_json, updated_at"
                " FROM question_presets WHERE hw_id=?",
                (str(hw_id),),
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            answer = _json_loads(row["answer_json"], None)
            if answer is None:
                continue
            out[str(row["q_id"])] = {
                "answer": answer,
                "standard_answer": _json_loads(row["standard_answer_json"], None),
                "updated_at": row["updated_at"],
            }
        return out

    def admin_list_presets(self, hw_id: str = "", query: str = "") -> dict[str, Any]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM question_presets"
                " ORDER BY subject_name ASC, hw_title ASC, hw_id ASC, q_order ASC, id ASC"
            ).fetchall()
        all_items = [self._preset_public(r) for r in rows]
        homeworks: dict[str, dict[str, Any]] = {}
        for item in all_items:
            hid = item["hw_id"]
            grp = homeworks.get(hid)
            if not grp:
                grp = {
                    "hw_id": hid,
                    "hw_title": item["hw_title"] or hid,
                    "subject": item["subject"],
                    "subject_name": item["subject_name"] or "作业",
                    "count": 0,
                    "answered_count": 0,
                    "customized_count": 0,
                    "updated_at": item["updated_at"],
                }
                homeworks[hid] = grp
            grp["count"] += 1
            if item["has_answer"]:
                grp["answered_count"] += 1
            if item["customized"]:
                grp["customized_count"] += 1
            if item["updated_at"] and item["updated_at"] > (grp["updated_at"] or ""):
                grp["updated_at"] = item["updated_at"]
        keyword = (query or "").strip().lower()
        hw_filter = (hw_id or "").strip()
        items = all_items
        if hw_filter:
            items = [x for x in items if x["hw_id"] == hw_filter]
        if keyword:
            def matches(x: dict[str, Any]) -> bool:
                hay = " ".join(
                    [
                        str(x.get("hw_title") or ""),
                        str(x.get("hw_id") or ""),
                        str(x.get("q_id") or ""),
                        str(x.get("question_text") or ""),
                    ]
                ).lower()
                return keyword in hay
            items = [x for x in items if matches(x)]
        stats = {
            "total": len(all_items),
            "homeworks": len(homeworks),
            "answered": sum(1 for x in all_items if x["has_answer"]),
            "unanswered": sum(1 for x in all_items if not x["has_answer"]),
            "customized": sum(1 for x in all_items if x["customized"]),
            "updated_at": max((x["updated_at"] for x in all_items if x["updated_at"]), default=None),
        }
        return {
            "presets": items,
            "homeworks": list(homeworks.values()),
            "stats": stats,
        }

    def admin_update_preset(self, preset_id: int, answer: Any) -> dict[str, Any]:
        row = self._preset_row(preset_id)
        question = _json_loads(row["question_json"], {})
        try:
            value = canonical_preset_answer(question, answer)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE question_presets SET answer_json=?, source='manual', updated_at=? WHERE id=?",
                (json.dumps(value, ensure_ascii=False), now_iso(), int(preset_id)),
            )
        return {"ok": True, "preset": self._preset_public(self._preset_row(preset_id))}

    def admin_reset_preset(self, preset_id: int) -> dict[str, Any]:
        row = self._preset_row(preset_id)
        standard = _json_loads(row["standard_answer_json"], None)
        if standard is None:
            raise ApiError(400, "该题没有可恢复的题目标准答案")
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE question_presets SET answer_json=?, source='sync', updated_at=? WHERE id=?",
                (json.dumps(standard, ensure_ascii=False), now_iso(), int(preset_id)),
            )
        return {"ok": True, "preset": self._preset_public(self._preset_row(preset_id))}

    def admin_delete_preset(self, preset_id: int) -> dict[str, Any]:
        self._preset_row(preset_id)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM question_presets WHERE id=?", (int(preset_id),))
        return {"ok": True, "id": int(preset_id)}

    def admin_sync_presets(
        self, account_id: int | None = None, hw_ids: list[str] | None = None
    ) -> dict[str, Any]:
        """从艺测开放中的作业同步题目与标准答案到题库预设。

        - 新增题目：预设答案取题目标准答案（无标准答案则为空，可在后台补填）。
        - 已有题目：更新题干与标准答案；若管理员已自定义预设答案，则保留自定义答案。
        """
        with self.db.connect() as conn:
            if account_id is not None:
                accounts = conn.execute(
                    "SELECT * FROM accounts WHERE id=?", (int(account_id),)
                ).fetchall()
                if not accounts:
                    raise ApiError(404, "账号不存在")
            else:
                accounts = conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
        if not accounts:
            raise ApiError(400, "还没有配置学生账号，无法从艺测同步题库")

        warnings: list[str] = []
        discovered: dict[str, dict[str, Any]] = {}
        clients: dict[int, UpstreamClient] = {}
        wanted = {str(x) for x in (hw_ids or [])} if hw_ids else None
        for acc in accounts:
            acc_label = acc["label"] or acc["student_name"] or acc["login_name"]
            try:
                password = decrypt_text(self.key, acc["password_enc"])
                client = UpstreamClient(
                    self.cfg.upstream_base, self.cfg.cdn_base, self.cfg.user_agent
                )
                client.login(acc["login_name"], password, acc["school_id"])
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"账号「{acc_label}」登录失败：{exc}")
                continue
            clients[int(acc["id"])] = client
            for type_ in (3, 4):
                try:
                    rows = client.homework_list(type_, None) or []
                except UpstreamError as exc:
                    warnings.append(f"账号「{acc_label}」读取作业列表失败：{exc.message or exc}")
                    continue
                for hw in rows:
                    if not isinstance(hw, dict) or not hw.get("_id"):
                        continue
                    hid = str(hw["_id"])
                    if wanted is not None and hid not in wanted:
                        continue
                    if not is_homework_open(hw):
                        continue
                    if hid in discovered:
                        if len(hw.get("questions") or []) > len(
                            discovered[hid]["hw"].get("questions") or []
                        ):
                            discovered[hid]["hw"] = hw
                        continue
                    discovered[hid] = {
                        "hw": hw,
                        "account_id": int(acc["id"]),
                        "source_type": type_,
                    }
        if not discovered:
            detail = "；".join(warnings[:3])
            raise ApiError(502, "未能从艺测读取到开放中的作业" + (f"（{detail}）" if detail else ""))

        added = updated = kept_custom = skipped = synced_homeworks = 0
        ts = now_iso()
        with self.db.connect() as conn:
            existing = {
                (str(r["hw_id"]), str(r["q_id"])): r
                for r in conn.execute("SELECT * FROM question_presets").fetchall()
            }
            for hid, info in discovered.items():
                hw = info["hw"]
                client = clients.get(int(info["account_id"]))
                if not client:
                    continue
                qrefs = [
                    x
                    for x in (hw.get("questions") or [])
                    if isinstance(x, dict) and x.get("qId")
                ]
                qids = [str(x.get("qId")) for x in qrefs]
                if not qids:
                    continue
                try:
                    raw_questions = client.questions(qids, hw.get("type", 1)) or []
                except UpstreamError as exc:
                    warnings.append(
                        f"作业「{hw.get('title') or hid}」题目读取失败：{exc.message or exc}"
                    )
                    continue
                raw_by_id = {
                    str(q.get("_id")): q for q in raw_questions if isinstance(q, dict)
                }
                score_by_id = {str(x.get("qId")): x.get("score") for x in qrefs}
                hw_title = str(hw.get("title") or hid)
                subject = str(hw.get("subject") or "")
                subject_name = SUBJECT_NAMES.get(subject, subject or "作业")
                synced_any = False
                for idx, qid in enumerate(qids):
                    raw_q = raw_by_id.get(qid)
                    if not raw_q:
                        skipped += 1
                        continue
                    normalized = normalize_question(
                        raw_q,
                        self.cfg,
                        order=idx,
                        score=score_by_id.get(qid, raw_q.get("score")),
                    )
                    kind = normalized.get("answer_kind")
                    if kind not in PRESET_ANSWER_KINDS:
                        skipped += 1
                        continue
                    standard = auto_fill_answer({**normalized, "preset_answer": None})
                    standard_json = json.dumps(standard, ensure_ascii=False)
                    snapshot_json = json.dumps(
                        preset_question_snapshot(normalized), ensure_ascii=False
                    )
                    q_text = str(normalized.get("text") or "").strip()
                    key = (hid, qid)
                    old = existing.get(key)
                    if old is None:
                        conn.execute(
                            "INSERT INTO question_presets("
                            " hw_id, hw_title, subject, subject_name, q_id, q_order, q_type,"
                            " q_type_name, question_text, question_json, standard_answer_json,"
                            " answer_json, source, note, created_at, updated_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                hid,
                                hw_title,
                                subject,
                                subject_name,
                                qid,
                                idx + 1,
                                kind,
                                normalized.get("type_name") or kind,
                                q_text,
                                snapshot_json,
                                standard_json,
                                standard_json,
                                "sync",
                                "",
                                ts,
                                ts,
                            ),
                        )
                        added += 1
                        existing[key] = {
                            "answer_json": standard_json,
                            "standard_answer_json": standard_json,
                            "source": "sync",
                        }
                    else:
                        old_answer = _json_loads(old["answer_json"], None)
                        old_standard = _json_loads(old["standard_answer_json"], None)
                        if old_answer is None or old_answer == old_standard:
                            answer_json = standard_json
                            source = "sync"
                            updated += 1
                        else:
                            answer_json = old["answer_json"]
                            source = old["source"] or "manual"
                            kept_custom += 1
                        conn.execute(
                            "UPDATE question_presets SET"
                            " hw_title=?, subject=?, subject_name=?, q_order=?, q_type=?,"
                            " q_type_name=?, question_text=?, question_json=?,"
                            " standard_answer_json=?, answer_json=?, source=?, updated_at=?"
                            " WHERE hw_id=? AND q_id=?",
                            (
                                hw_title,
                                subject,
                                subject_name,
                                idx + 1,
                                kind,
                                normalized.get("type_name") or kind,
                                q_text,
                                snapshot_json,
                                standard_json,
                                answer_json,
                                source,
                                ts,
                                hid,
                                qid,
                            ),
                        )
                        existing[key] = {
                            "answer_json": answer_json,
                            "standard_answer_json": standard_json,
                            "source": source,
                        }
                    synced_any = True
                if synced_any:
                    synced_homeworks += 1
        return {
            "ok": True,
            "homeworks": synced_homeworks,
            "added": added,
            "updated": updated,
            "custom_kept": kept_custom,
            "skipped": skipped,
            "warnings": warnings[:8],
        }

    # ================= 学生登录与会话 =================
    def public_accounts(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
        return [self._account_public(r, admin=False) for r in rows]

    def student_login(self, account_id: int) -> tuple[str, dict[str, Any], dict[str, Any]]:
        row = self._account_row(account_id)
        password = decrypt_text(self.key, row["password_enc"])
        client = UpstreamClient(self.cfg.upstream_base, self.cfg.cdn_base, self.cfg.user_agent)
        try:
            data = client.login(row["login_name"], password, row["school_id"])
        except UpstreamError as exc:
            status = 401 if exc.status in (400, 401, 403) or exc.code == 300012 else 502
            raise ApiError(status, self._friendly_upstream(exc)) from exc
        user = self._normalize_user(data)
        token = secrets.token_urlsafe(32)
        ts = now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO student_sessions(token_hash, account_id, upstream_token, upstream_exp, user_json, created_at, expires_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (
                    _hash_token(token),
                    int(row["id"]),
                    client.token,
                    int(client.token_exp),
                    json.dumps(user, ensure_ascii=False),
                    ts,
                    iso_in_days(self.cfg.session_days),
                ),
            )
            conn.execute(
                "UPDATE accounts SET last_login_at=?, student_name=?, student_sn=?, grade=?, klass=?, updated_at=? WHERE id=?",
                (
                    ts,
                    user.get("name") or row["student_name"],
                    user.get("sn") or row["student_sn"],
                    str(user.get("grade") if user.get("grade") is not None else row["grade"]),
                    str(user.get("klass") if user.get("klass") is not None else row["klass"]),
                    ts,
                    int(row["id"]),
                ),
            )
        updated = self._account_row(account_id)
        return token, self._account_public(updated), user

    def get_student_session(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        token_hash = _hash_token(token)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT s.token_hash, s.account_id, s.upstream_token, s.upstream_exp, s.user_json, s.expires_at,"
                " a.* FROM student_sessions s JOIN accounts a ON a.id=s.account_id WHERE s.token_hash=?",
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] <= now_iso():
                conn.execute("DELETE FROM student_sessions WHERE token_hash=?", (token_hash,))
                return None
        user = _json_loads(row["user_json"], {})
        account = {
            "id": row["id"],
            "label": row["label"],
            "display_name": (row["label"] or row["student_name"] or row["login_name"]),
            "login_name": row["login_name"],
            "password_enc": row["password_enc"],
            "school_id": row["school_id"],
            "school_name": row["school_name"],
            "area_code": row["area_code"],
            "student_name": row["student_name"],
            "student_sn": row["student_sn"],
            "grade": row["grade"],
            "klass": row["klass"],
            "last_login_at": row["last_login_at"],
        }
        return {
            "token_hash": row["token_hash"],
            "account_id": row["account_id"],
            "upstream_token": row["upstream_token"],
            "upstream_exp": row["upstream_exp"],
            "expires_at": row["expires_at"],
            "user": user,
            "account": account,
        }

    def student_logout(self, token: str | None) -> None:
        if token:
            with self.db.connect() as conn:
                conn.execute("DELETE FROM student_sessions WHERE token_hash=?", (_hash_token(token),))

    def update_student_upstream(self, token_hash: str, upstream_token: str, upstream_exp: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE student_sessions SET upstream_token=?, upstream_exp=? WHERE token_hash=?",
                (upstream_token, int(upstream_exp), token_hash),
            )

    def _student_upstream(self, sess: dict[str, Any]) -> UpstreamSession:
        return UpstreamSession(self, sess, sess["account"])

    def student_session_info(self, sess: dict[str, Any]) -> dict[str, Any]:
        return {
            "authenticated": True,
            "account": self._account_public(sess["account"], admin=False),
            "user": sess["user"],
        }

    # ================= 剩余作业 =================
    def _homework_response(
        self,
        sess: dict[str, Any],
        payload: dict[str, Any],
        *,
        cached: bool,
        stale: bool,
        warning: str | None,
    ) -> dict[str, Any]:
        return {
            "account": self._account_public(sess["account"], admin=False),
            "user": sess["user"],
            "homeworks": payload.get("homeworks") or [],
            "fetched_at": payload.get("fetched_at") or now_iso(),
            "cached": cached,
            "stale": stale,
            "warning": warning,
            "definition": "只列出开放时间内（开始时间 ≤ 现在 ≤ 截止时间）且仍可提交或重新作答的作业，包含已完成但可“重新作答”的作业；已截止或未开始的作业不会出现。",
        }

    def student_homeworks(self, sess: dict[str, Any], force_refresh: bool = False) -> dict[str, Any]:
        account_id = int(sess["account_id"])
        user_id = str(sess["user"].get("id") or "")
        if not force_refresh:
            with self._homework_cache_lock:
                cached_item = self._homework_cache.get(account_id)
            if cached_item and cached_item[0] > time.monotonic():
                payload = cached_item[1]
                warning = "；".join(payload.get("warnings") or []) or None
                return self._homework_response(
                    sess, payload, cached=True, stale=False, warning=warning
                )
        else:
            # 手动刷新时同时绕过上游列表短缓存，读取最新状态
            self._upstream_list_cache.invalidate(account_id)
        us = self._student_upstream(sess)
        warnings: list[str] = []
        try:
            homeworks = fetch_remaining_homeworks(us.call, user_id, warnings=warnings)
            payload = {
                "homeworks": homeworks,
                "fetched_at": now_iso(),
                "warnings": warnings,
            }
            self._kv_set(f"homeworks:{account_id}", payload)
            with self._homework_cache_lock:
                self._homework_cache[account_id] = (
                    time.monotonic() + self._homework_cache_ttl,
                    payload,
                )
            cached = False
            stale = False
            warning = "；".join(warnings) if warnings else None
        except UpstreamError as exc:
            cached_payload = self._kv_get(f"homeworks:{account_id}")
            if cached_payload:
                payload = cached_payload
                cached = True
                stale = True
                warning = f"艺测服务暂时不可用，显示的是上次缓存结果：{self._friendly_upstream(exc)}"
            else:
                raise ApiError(502, self._friendly_upstream(exc)) from exc
        return self._homework_response(
            sess, payload, cached=cached, stale=stale, warning=warning
        )

    def _cached_detail_meta(self, account_id: int, hw_id: str) -> dict[str, Any] | None:
        return self._kv_get(f"detail:{account_id}:{hw_id}")

    def _save_detail_meta(self, account_id: int, hw_id: str, meta: dict[str, Any]) -> None:
        self._kv_set(f"detail:{account_id}:{hw_id}", meta)

    def _last_submission_row(self, account_id: int, hw_id: str) -> Any:
        with self.db.connect() as conn:
            return conn.execute(
                "SELECT * FROM submissions WHERE account_id=? AND hw_id=? ORDER BY id DESC LIMIT 1",
                (int(account_id), hw_id),
            ).fetchone()

    def _persist_submit_snapshot(self, account_id: int, hw_id: str, submit_data: Any) -> None:
        """把最新 getSubmit 快照写回最近一次提交，管理员概览等无需再实时拉取。"""
        if not isinstance(submit_data, dict):
            return
        if not (submit_data.get("commits") or submit_data.get("u") or submit_data.get("_id")):
            return
        try:
            raw = json.dumps(submit_data, ensure_ascii=False)
        except (TypeError, ValueError):
            return
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM submissions WHERE account_id=? AND hw_id=? ORDER BY id DESC LIMIT 1",
                (int(account_id), hw_id),
            ).fetchone()
            if row:
                conn.execute("UPDATE submissions SET score_json=? WHERE id=?", (raw, row["id"]))

    def _load_questions_and_meta(
        self,
        sess: dict[str, Any],
        us: UpstreamSession,
        hw_id: str,
        *,
        require_live: bool = False,
        warnings: list[str] | None = None,
    ) -> tuple[dict[str, Any], int, list[dict[str, Any]], dict[str, Any]]:
        account_id = int(sess["account_id"])
        user_id = str(sess["user"].get("id") or "")
        cache = self._cached_detail_meta(account_id, hw_id)
        subject_hint = (cache or {}).get("subject") if cache else None
        hw, source_type = fetch_homework_meta(us.call, hw_id, subject_hint)
        if hw is None:
            raise ApiError(404, "该作业已不在可作答列表中（可能已截止或已下线）")
        if not is_homework_open(hw):
            raise ApiError(403, "该作业已截止或尚未开始，无法继续作答")
        qids = [str(x.get("qId")) for x in (hw.get("questions") or []) if x.get("qId")]
        raw_questions: list[dict[str, Any]] | None = None
        cached_questions = False
        try:
            raw_questions = us.call(lambda c: c.questions(qids, hw.get("type", 1)))
            if not isinstance(raw_questions, list):
                raw_questions = []
        except UpstreamError as exc:
            if require_live:
                raise ApiError(502, self._friendly_upstream(exc)) from exc
            fallback = (cache or {}).get("questions_raw")
            if isinstance(fallback, list):
                raw_questions = fallback
                cached_questions = True
                if warnings is not None:
                    warnings.append(f"题目实时读取失败，已使用本地缓存：{self._friendly_upstream(exc)}")
            else:
                raise ApiError(502, self._friendly_upstream(exc)) from exc
        raw_by_id = {str(q.get("_id")): q for q in raw_questions or [] if isinstance(q, dict)}
        ordered_raw = [raw_by_id[qid] for qid in qids if qid in raw_by_id]
        if len(ordered_raw) < len(qids) and warnings is not None:
            warnings.append(f"有 {len(qids) - len(ordered_raw)} 道题目未从艺测返回")
        score_by_id = {
            str(x.get("qId")): x.get("score") for x in (hw.get("questions") or []) if x.get("qId")
        }
        submit_data: dict[str, Any] = {}
        try:
            submit_data = us.call(lambda c: c.get_submit(hw_id, user_id)) or {}
        except UpstreamError as exc:
            last = self._last_submission_row(account_id, hw_id)
            if last:
                submit_data = _json_loads(last["score_json"], {})
            if warnings is not None:
                warnings.append(f"提交记录读取失败：{self._friendly_upstream(exc)}")
        self._persist_submit_snapshot(account_id, hw_id, submit_data)
        hw_item = build_homework_item(hw, source_type or 3, user_id, submit_data)
        if not cached_questions:
            self._save_detail_meta(
                account_id,
                hw_id,
                {
                    "subject": hw.get("subject") or "",
                    "questions_raw": raw_questions or [],
                    "saved_at": now_iso(),
                },
            )
        return hw, source_type or 3, ordered_raw, {
            "hw_item": hw_item,
            "qids": qids,
            "score_by_id": score_by_id,
            "submit_data": submit_data,
            "cached_questions": cached_questions,
            "subject": hw.get("subject") or "",
        }

    def student_homework_detail(self, sess: dict[str, Any], hw_id: str) -> dict[str, Any]:
        hw_id = _safe_id(hw_id, "作业 ID")
        account_id = int(sess["account_id"])
        warnings: list[str] = []
        us = self._student_upstream(sess)
        hw, source_type, ordered_raw, extra = self._load_questions_and_meta(
            sess, us, hw_id, warnings=warnings
        )
        batch_items = getattr(self._batch_local, "items", None)
        if isinstance(batch_items, dict):
            # 批量完成时复用同一份上游题目/作业数据，避免提交阶段再次拉取
            batch_items[hw_id] = (hw, source_type, ordered_raw, extra)
        qids = extra["qids"]
        score_by_id = extra["score_by_id"]
        submit_data = extra["submit_data"]
        normalized_questions = []
        for idx, raw_q in enumerate(ordered_raw):
            qid = str(raw_q.get("_id"))
            order = qids.index(qid) if qid in qids else idx
            normalized_questions.append(
                normalize_question(raw_q, self.cfg, order=order, score=score_by_id.get(qid, raw_q.get("score")))
            )
        normalized_questions.sort(key=lambda q: q.get("order", 0))

        # 题库预设答案：后台维护的预设优先于题目自带标准答案，仅用于“一键填入”
        presets = self._presets_for_homework(hw_id)
        for q in normalized_questions:
            preset = presets.get(str(q["id"]))
            q["preset_answer"] = preset["answer"] if preset else None
            q["preset_updated_at"] = preset["updated_at"] if preset else None
            q["preset_customized"] = bool(
                preset and preset["answer"] != preset["standard_answer"]
            )

        # 媒体预取
        raw_urls: list[str] = []
        for raw_q in ordered_raw:
            raw_urls.extend(collect_raw_media_urls(raw_q, self.cfg))
        raw_urls = list(dict.fromkeys(raw_urls))
        cached_count = self.media.cached_count(raw_urls)
        self.media.prefetch(raw_urls)

        # 初始答案：先取上次提交，再用本地草稿覆盖
        answers, remote_singing = initial_state_from_submission(normalized_questions, submit_data, self.cfg)
        draft_updated_at = None
        draft = None
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT data_json, updated_at FROM drafts WHERE account_id=? AND hw_id=?",
                (account_id, hw_id),
            ).fetchone()
        if row:
            draft = _json_loads(row["data_json"], {})
            draft_updated_at = row["updated_at"]
            if isinstance(draft, dict):
                d_answers = draft.get("answers")
                if isinstance(d_answers, dict):
                    answers.update(d_answers)

        # 共享本地录音库：所有账号、作业、题目共用同一份本地音频
        library_rows = self.recordings.list_library()
        recording_library = [self.recordings.public_library_dict(r) for r in library_rows]
        library_ids = {int(r["id"]) for r in recording_library}
        singing_questions = [q for q in normalized_questions if q["answer_kind"] == "singing"]
        selected: dict[str, Any] = {}
        if isinstance(draft, dict) and isinstance(draft.get("selected_recordings"), dict):
            selected = dict(draft["selected_recordings"])
        for q in singing_questions:
            qid = q["id"]
            remote = remote_singing.get(qid)
            cur = selected.get(qid)
            if isinstance(cur, str) and cur.isdigit():
                cur = int(cur)
            valid_local = isinstance(cur, int) and cur in library_ids
            valid_remote = isinstance(cur, str) and remote and cur == "remote:" + remote["url"]
            if valid_local or valid_remote:
                selected[qid] = cur
                continue
            chosen: Any = None
            # 1) 上次提交的云端录音若能对应到本地共享录音，优先选中它
            if remote:
                match = next((r for r in recording_library if r.get("remote_url") == remote["url"]), None)
                if match:
                    chosen = match["id"]
            # 2) 否则只自动选择“同曲 / 同题”的共享录音，避免把别的作业的录音误选进本题
            if chosen is None:
                song_name = str((q.get("singing") or {}).get("lyricName") or "")
                match = next(
                    (
                        r
                        for r in recording_library
                        if (song_name and r.get("song_name") == song_name)
                        or r.get("origin_q_id") == qid
                    ),
                    None,
                )
                if match:
                    chosen = match["id"]
            # 3) 否则沿用上次提交的云端录音
            if chosen is None and remote:
                chosen = "remote:" + remote["url"]
            selected[qid] = chosen
        # 只保留仍属于该作业的 qid
        valid_qids = {q["id"] for q in normalized_questions}
        selected = {k: v for k, v in selected.items() if k in valid_qids}

        result = result_summary(normalized_questions, submit_data)
        last_submit = None
        if isinstance(submit_data, dict) and (submit_data.get("u") or submit_data.get("_id")):
            last_submit = {
                "id": submit_data.get("_id"),
                "submit_time": result.get("submit_time"),
                "total_score": result.get("total_score"),
                "full_score": result.get("full_score"),
                "score_pending": result.get("score_pending"),
            }
        return {
            "account": self._account_public(sess["account"], admin=False),
            "user": sess["user"],
            "homework": extra["hw_item"],
            "questions": normalized_questions,
            "answers": answers,
            "selected_recordings": selected,
            "recording_library": recording_library,
            "remote_singing_by_q": remote_singing,
            "last_submit": last_submit,
            "result": result,
            "draft_updated_at": draft_updated_at,
            "media_stats": {"total": len(raw_urls), "cached": cached_count},
            "cached_questions": extra["cached_questions"],
            "warnings": warnings,
        }

    # ================= 草稿 =================
    def student_save_draft(self, sess: dict[str, Any], hw_id: str, data: dict[str, Any]) -> dict[str, Any]:
        hw_id = _safe_id(hw_id, "作业 ID")
        if not isinstance(data, dict):
            raise ApiError(400, "草稿数据格式不正确")
        answers = data.get("answers")
        selected = data.get("selected_recordings")
        if answers is None:
            answers = {}
        if selected is None:
            selected = {}
        if not isinstance(answers, dict) or not isinstance(selected, dict):
            raise ApiError(400, "草稿数据格式不正确")
        payload = {"answers": answers, "selected_recordings": selected}
        raw = json.dumps(payload, ensure_ascii=False)
        if len(raw.encode("utf-8")) > 2 * 1024 * 1024:
            raise ApiError(413, "草稿过大")
        ts = now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO drafts(account_id, hw_id, data_json, updated_at) VALUES(?,?,?,?)"
                " ON CONFLICT(account_id, hw_id) DO UPDATE SET data_json=excluded.data_json, updated_at=excluded.updated_at",
                (int(sess["account_id"]), hw_id, raw, ts),
            )
        return {"ok": True, "updated_at": ts}

    # ================= 录音 =================
    def student_add_recording(
        self,
        sess: dict[str, Any],
        hw_id: str,
        q_id: str,
        data: bytes,
        duration_ms: int | None = None,
        label: str = "",
        song_name: str = "",
        hw_title: str = "",
    ) -> dict[str, Any]:
        account_id = int(sess["account_id"])
        account = sess.get("account") or {}
        origin_label = (
            account.get("label")
            or account.get("student_name")
            or account.get("login_name")
            or f"账号 {account_id}"
        )
        try:
            rec = self.recordings.save(
                account_id=account_id,
                hw_id=hw_id,
                q_id=q_id,
                data=data,
                duration_ms=duration_ms,
                label=label,
                song_name=song_name[:80],
                hw_title=hw_title[:120],
                origin_label=str(origin_label)[:60],
            )
        except RecordingError as exc:
            raise ApiError(400, str(exc)) from exc
        item = self.recordings.get_library_item(rec["id"])
        return self.recordings.public_library_dict(item)

    def student_get_recording(self, sess: dict[str, Any], recording_id: int) -> tuple[dict[str, Any], Any]:
        # 共享录音库：任何已登录（管理员 + 学生会话）的账号都可试听任意一段本地录音
        try:
            row = self.recordings.get(int(recording_id))
        except RecordingError as exc:
            raise ApiError(404, str(exc)) from exc
        try:
            path = self.recordings.abs_path(row)
        except RecordingError as exc:
            raise ApiError(404, str(exc)) from exc
        if not path.is_file():
            raise ApiError(404, "录音文件不存在")
        return row, path

    def admin_get_recording(self, recording_id: int) -> tuple[dict[str, Any], Any]:
        try:
            row = self.recordings.get(int(recording_id))
            path = self.recordings.abs_path(row)
        except RecordingError as exc:
            raise ApiError(404, str(exc)) from exc
        if not path.is_file():
            raise ApiError(404, "录音文件不存在")
        return row, path

    # ================= 提交与结果 =================
    def student_get_result(self, sess: dict[str, Any], hw_id: str) -> dict[str, Any]:
        hw_id = _safe_id(hw_id, "作业 ID")
        account_id = int(sess["account_id"])
        user_id = str(sess["user"].get("id") or "")
        us = self._student_upstream(sess)
        warnings: list[str] = []
        try:
            hw, source_type, ordered_raw, extra = self._load_questions_and_meta(
                sess, us, hw_id, warnings=warnings
            )
        except ApiError:
            # 已截止的作业仍可查看上次结果
            cache = self._cached_detail_meta(account_id, hw_id)
            last = self._last_submission_row(account_id, hw_id)
            if not last:
                raise
            submit_data = _json_loads(last["score_json"], {})
            raw_qs = (cache or {}).get("questions_raw") or []
            normalized = [normalize_question(q, self.cfg, order=i) for i, q in enumerate(raw_qs)]
            return {"result": result_summary(normalized, submit_data), "warnings": warnings}
        score_by_id = extra["score_by_id"]
        normalized = [
            normalize_question(q, self.cfg, order=extra["qids"].index(str(q.get("_id"))) if str(q.get("_id")) in extra["qids"] else i, score=score_by_id.get(str(q.get("_id"))))
            for i, q in enumerate(ordered_raw)
        ]
        normalized.sort(key=lambda q: q.get("order", 0))
        try:
            submit_data = us.call(lambda c: c.get_submit(hw_id, user_id)) or {}
        except UpstreamError as exc:
            last = self._last_submission_row(account_id, hw_id)
            if last:
                submit_data = _json_loads(last["score_json"], {})
            warnings.append(f"分数读取失败：{self._friendly_upstream(exc)}")
        self._persist_submit_snapshot(account_id, hw_id, submit_data)
        return {"result": result_summary(normalized, submit_data), "warnings": warnings}

    def student_batch_complete(self, sess: dict[str, Any], hw_ids: Any) -> dict[str, Any]:
        """批量完成作业：后端按预设/标准答案填入、提交并读取每份作业得分。"""
        if not isinstance(hw_ids, list):
            raise ApiError(400, "请提供要完成的作业列表")
        ids: list[str] = []
        for raw in hw_ids:
            hid = _safe_id(str(raw or ""), "作业 ID")
            if hid not in ids:
                ids.append(hid)
        if not ids:
            raise ApiError(400, "请先勾选要完成的作业")
        if len(ids) > 20:
            raise ApiError(400, "一次最多选择 20 份作业")
        account_id = int(sess["account_id"])
        cached = self._kv_get(f"homeworks:{account_id}") or {}
        titles = {
            str(h.get("id")): str(h.get("title") or h.get("id"))
            for h in (cached.get("homeworks") or [])
            if isinstance(h, dict) and h.get("id")
        }
        results: list[dict[str, Any]] = []
        self._batch_local.items = {}
        try:
            for hid in ids:
                results.append(self._batch_complete_one(sess, hid, titles))
        finally:
            self._batch_local.items = None
            self._invalidate_student_caches(account_id)
        completed = sum(1 for r in results if r.get("ok"))
        failed = len(results) - completed
        return {
            "ok": failed == 0,
            "completed": completed,
            "failed": failed,
            "results": results,
        }

    def _batch_complete_one(
        self, sess: dict[str, Any], hid: str, titles: dict[str, str]
    ) -> dict[str, Any]:
        try:
            detail = self.student_homework_detail(sess, hid)
            questions = detail.get("questions") or []
            existing_answers = detail.get("answers") or {}
            answers: dict[str, Any] = {}
            filled = 0
            for q in questions:
                value = auto_fill_answer(q)
                if value is not None:
                    answers[q.get("id")] = value
                    filled += 1
                elif q.get("id") in existing_answers:
                    answers[q.get("id")] = existing_answers[q.get("id")]
            selected = detail.get("selected_recordings") or {}
            title = str((detail.get("homework") or {}).get("title") or titles.get(hid) or hid)
            submitted = self.student_submit(
                sess,
                hid,
                {"answers": answers, "selected_recordings": selected},
            )
            result = submitted.get("result") or {}
            if result.get("total_score") is None or result.get("score_pending"):
                try:
                    refreshed = self.student_get_result(sess, hid)
                    if isinstance(refreshed.get("result"), dict):
                        result = refreshed["result"]
                except Exception:  # noqa: BLE001
                    pass
            return {
                "hw_id": hid,
                "title": title,
                "ok": True,
                "filled": filled,
                "question_count": len(questions),
                "score": result.get("total_score"),
                "full_score": result.get("full_score"),
                "score_pending": bool(result.get("score_pending")),
                "submitted_at": submitted.get("submitted_at"),
                "result": result,
            }
        except ApiError as exc:
            return {
                "hw_id": hid,
                "title": titles.get(hid, hid),
                "ok": False,
                "error": exc.message,
                "status": exc.status,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "hw_id": hid,
                "title": titles.get(hid, hid),
                "ok": False,
                "error": f"处理失败：{exc.__class__.__name__}",
            }

    def student_submit(self, sess: dict[str, Any], hw_id: str, data: dict[str, Any]) -> dict[str, Any]:
        hw_id = _safe_id(hw_id, "作业 ID")
        account_id = int(sess["account_id"])
        user_id = str(sess["user"].get("id") or "")
        if not isinstance(data, dict):
            raise ApiError(400, "提交数据格式不正确")
        answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
        selected = data.get("selected_recordings") if isinstance(data.get("selected_recordings"), dict) else {}
        device_info = str(data.get("device_info") or self.cfg.user_agent)[:300]

        us = self._student_upstream(sess)
        batch_items = getattr(self._batch_local, "items", None)
        preloaded = batch_items.pop(hw_id, None) if isinstance(batch_items, dict) else None
        if preloaded:
            # 批量完成：复用详情阶段已读取的作业/题目/提交记录
            hw, source_type, ordered_raw, extra = preloaded
        else:
            hw, source_type, ordered_raw, extra = self._load_questions_and_meta(
                sess, us, hw_id, require_live=True
            )
        if not is_homework_open(hw):
            raise ApiError(403, "该作业已截止或尚未开始，无法提交")
        qids = extra["qids"]
        score_by_id = extra["score_by_id"]
        raw_by_id = {str(q.get("_id")): q for q in ordered_raw}
        normalized: list[dict[str, Any]] = []
        for qid in qids:
            raw_q = raw_by_id.get(qid)
            if raw_q:
                normalized.append(
                    normalize_question(
                        raw_q,
                        self.cfg,
                        order=qids.index(qid),
                        score=score_by_id.get(qid, raw_q.get("score")),
                    )
                )
        commits: dict[str, Any] = {qid: {"answer": {}} for qid in qids}
        rec_map: dict[str, Any] = {}
        for q in normalized:
            qid = q["id"]
            kind = q["answer_kind"]
            if kind == "singing":
                sel = selected.get(qid)
                remote_url = ""
                rec_id = None
                if isinstance(sel, int) or (isinstance(sel, str) and sel.isdigit()):
                    rec_id = int(sel)
                    try:
                        rec = self.recordings.get(rec_id)
                    except RecordingError as exc:
                        raise ApiError(400, "所选录音不存在") from exc
                    # 共享录音库：允许选择任何本地录音；按当前题目复用或上传对应的云端副本
                    remote_url = self.recordings.get_remote_url(rec_id, qid)
                    if not remote_url:
                        path = self.recordings.abs_path(rec)
                        if not path.is_file():
                            raise ApiError(400, "本地录音文件不存在，请重新录制或上传")
                        raw_bytes = path.read_bytes()
                        try:
                            upload = us.call(
                                lambda c, qid=qid, rec_id=rec_id, raw_bytes=raw_bytes: c.sing_upload(
                                    qid, f"recording-{rec_id}.wav", raw_bytes
                                )
                            )
                        except UpstreamError as exc:
                            raise ApiError(502, f"录音上传失败：{self._friendly_upstream(exc)}") from exc
                        remote_url = str(upload.get("singurl") or "")
                        if not remote_url:
                            raise ApiError(502, "录音上传失败：未返回 singurl")
                        self.recordings.set_remote_url(rec_id, remote_url, qid)
                elif isinstance(sel, str) and sel.startswith("remote:"):
                    remote_url = sel[len("remote:") :]
                if remote_url:
                    commits[qid] = {"answer": [{"url": remote_url, "qId": qid, "qIndex": 0}]}
                    rec_map[qid] = {"recording_id": rec_id, "remote_url": remote_url}
            else:
                val, empty = normalize_answer_for_submit(q, answers.get(qid))
                if not empty:
                    commits[qid] = {"answer": val}

        payload_type = int(hw.get("type") or 1)
        try:
            response = us.call(
                lambda c: c.submit(
                    hw_id,
                    commits,
                    payload_type,
                    device_info=device_info,
                    question_count=len(qids),
                )
            )
        except UpstreamError as exc:
            raise ApiError(502, f"提交失败：{self._friendly_upstream(exc)}") from exc

        # 重新查询提交结果（算分可能异步）
        submit_data: dict[str, Any] = {}
        try:
            submit_data = us.call(lambda c: c.get_submit(hw_id, user_id)) or {}
        except UpstreamError:
            submit_data = {}
        result = result_summary(normalized, submit_data)
        ts = now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO submissions(account_id, hw_id, hw_title, submitted_at, payload_json, response_json,"
                " score_json, recording_map_json) VALUES(?,?,?,?,?,?,?,?)",
                (
                    account_id,
                    hw_id,
                    hw.get("title") or "",
                    ts,
                    json.dumps({"commits": commits, "type": payload_type}, ensure_ascii=False),
                    json.dumps(response, ensure_ascii=False) if response is not None else "{}",
                    json.dumps(submit_data, ensure_ascii=False),
                    json.dumps(rec_map, ensure_ascii=False),
                ),
            )
            conn.execute("DELETE FROM drafts WHERE account_id=? AND hw_id=?", (account_id, hw_id))
        self._invalidate_student_caches(account_id)
        return {
            "ok": True,
            "result": result,
            "submitted_at": ts,
            "warning": None if submit_data else "已提交，但暂时无法读取最新分数，请稍后刷新。",
        }
