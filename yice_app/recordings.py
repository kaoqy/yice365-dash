"""本地录音存储：每段录音独立文件、独立数据库行，永不覆盖旧录音。"""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from .db import Database, now_iso, utcnow

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class RecordingError(ValueError):
    pass


def _clean_id(value: str, label: str) -> str:
    value = str(value or "").strip()
    if not _SAFE_ID.match(value):
        raise RecordingError(f"{label} 格式不合法")
    return value


def parse_wav_info(data: bytes) -> dict[str, int]:
    """解析 RIFF/WAVE 头，返回 fmt 与 data 信息。"""
    if len(data) < 44 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise RecordingError("不是有效的 WAV 文件")
    pos = 12
    fmt = None
    data_size = None
    while pos + 8 <= len(data):
        chunk_id = data[pos : pos + 4]
        chunk_size = struct.unpack_from("<I", data, pos + 4)[0]
        body = pos + 8
        if chunk_id == b"fmt ":
            if chunk_size < 16 or body + 16 > len(data):
                raise RecordingError("WAV fmt 块损坏")
            audio_format, channels, sample_rate, _byte_rate, _block_align, bits = struct.unpack_from(
                "<HHIIHH", data, body
            )
            fmt = {
                "audio_format": audio_format,
                "channels": channels,
                "sample_rate": sample_rate,
                "bits": bits,
            }
        elif chunk_id == b"data":
            data_size = min(chunk_size, len(data) - body)
            break
        pos = body + chunk_size + (chunk_size & 1)
    if not fmt or data_size is None:
        raise RecordingError("WAV 缺少 fmt 或 data 块")
    if fmt["audio_format"] != 1 or fmt["bits"] != 16:
        raise RecordingError("录音需为 16-bit PCM WAV")
    if fmt["channels"] < 1 or fmt["sample_rate"] <= 0:
        raise RecordingError("WAV 参数异常")
    bytes_per_second = fmt["sample_rate"] * fmt["channels"] * 2
    duration_ms = int(round(data_size / bytes_per_second * 1000)) if bytes_per_second else 0
    fmt["data_size"] = data_size
    fmt["duration_ms"] = duration_ms
    return fmt


class RecordingStore:
    def __init__(self, cfg, db: Database):
        self.cfg = cfg
        self.db = db
        self.root = cfg.recordings_dir
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 保存 ----------
    def save(
        self,
        *,
        account_id: int,
        hw_id: str,
        q_id: str,
        data: bytes,
        duration_ms: int | None = None,
        label: str = "",
        song_name: str = "",
        hw_title: str = "",
        origin_label: str = "",
    ) -> dict[str, Any]:
        hw_id = _clean_id(hw_id, "作业 ID")
        q_id = _clean_id(q_id, "题目 ID")
        if not data:
            raise RecordingError("录音内容为空")
        if len(data) > self.cfg.max_recording_bytes:
            raise RecordingError("录音文件过大")

        info = None
        try:
            info = parse_wav_info(data)
        except RecordingError:
            info = None
        if info is None:
            # 非 WAV（如 MP3 / M4A）：尝试用 ffmpeg 转成 16kHz 单声道 WAV
            converted = self._convert_to_16k_mono(data)
            if converted is None:
                raise RecordingError(
                    "无法识别该音频格式。请上传 WAV 文件；MP3 / M4A 等格式可由页面自动转码，或需要服务器安装 ffmpeg。"
                )
            data = converted
            info = parse_wav_info(data)
        elif info["sample_rate"] != 16000 or info["channels"] != 1:
            converted = self._convert_to_16k_mono(data)
            if converted is None:
                raise RecordingError("录音需为 16kHz 单声道 WAV（服务器缺少 ffmpeg，无法自动转码）")
            data = converted
            info = parse_wav_info(data)

        if len(data) < 10_000:
            raise RecordingError("录音文件过小（不足 1 秒），请重新录制")
        if info["duration_ms"] < 500:
            raise RecordingError("录音太短，请至少录制 1 秒")

        account_dir = self.root / f"account_{int(account_id)}" / hw_id / q_id
        account_dir.mkdir(parents=True, exist_ok=True)
        stamp = utcnow().strftime("%Y%m%d-%H%M%S")
        filename = f"{stamp}_{uuid.uuid4().hex[:10]}.wav"
        dest = account_dir / filename
        tmp = account_dir / (filename + ".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
        rel = dest.resolve().relative_to(self.root.resolve()).as_posix()
        ts = now_iso()
        final_duration = int(duration_ms) if duration_ms and duration_ms > 0 else info["duration_ms"]
        # 以 WAV 头计算出的时长为准，避免前端计时误差
        final_duration = info["duration_ms"]
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO recordings(account_id, hw_id, q_id, rel_path, mime, size_bytes,"
                " duration_ms, sample_rate, channels, label, song_name, hw_title, origin_label,"
                " source, remote_url, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    int(account_id),
                    hw_id,
                    q_id,
                    rel,
                    "audio/wav",
                    len(data),
                    final_duration,
                    info["sample_rate"],
                    info["channels"],
                    label or "",
                    song_name or "",
                    hw_title or "",
                    origin_label or "",
                    "local",
                    "",
                    ts,
                ),
            )
            rid = cur.lastrowid
        return self.get(rid)

    def _convert_to_16k_mono(self, data: bytes) -> bytes | None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None
        with tempfile.TemporaryDirectory(prefix="yice-rec-") as tmp:
            src = Path(tmp) / "src.wav"
            dst = Path(tmp) / "dst.wav"
            src.write_bytes(data)
            try:
                proc = subprocess.run(
                    [
                        ffmpeg,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(src),
                        "-ac",
                        "1",
                        "-ar",
                        "16000",
                        "-sample_fmt",
                        "s16",
                        str(dst),
                    ],
                    capture_output=True,
                    timeout=60,
                )
            except Exception:
                return None
            if proc.returncode != 0 or not dst.exists():
                return None
            return dst.read_bytes()

    # ---------- 查询 ----------
    def get(self, recording_id: int) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM recordings WHERE id=?", (int(recording_id),)).fetchone()
        if not row:
            raise RecordingError("录音不存在")
        return dict(row)

    def abs_path(self, row: dict[str, Any]) -> Path:
        root = self.root.resolve()
        path = (root / row["rel_path"]).resolve()
        if not path.is_relative_to(root):
            raise RecordingError("录音路径异常")
        return path

    def list_for_question(self, account_id: int, hw_id: str, q_id: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM recordings WHERE account_id=? AND hw_id=? AND q_id=? ORDER BY id ASC",
                (int(account_id), hw_id, q_id),
            ).fetchall()
        out = []
        for idx, row in enumerate(rows, 1):
            item = dict(row)
            item["take_no"] = idx
            out.append(item)
        return out

    def list_for_homework(self, account_id: int, hw_id: str) -> dict[str, list[dict[str, Any]]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM recordings WHERE account_id=? AND hw_id=? ORDER BY id ASC",
                (int(account_id), hw_id),
            ).fetchall()
        by_q: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_q.setdefault(row["q_id"], []).append(dict(row))
        for qid, items in by_q.items():
            for idx, item in enumerate(items, 1):
                item["take_no"] = idx
            items.reverse()  # 新录音在前
        return by_q

    def list_all(self, account_id: int | None = None) -> list[dict[str, Any]]:
        sql = (
            "SELECT r.*,"
            " COALESCE(NULLIF(r.origin_label,''), a.label, a.student_name, a.login_name, '账号 ' || r.account_id) AS account_label,"
            " a.login_name AS account_login_name, a.school_name AS account_school_name,"
            " COALESCE(NULLIF(r.hw_title,''),"
            "   (SELECT s.hw_title FROM submissions s WHERE s.account_id=r.account_id AND s.hw_id=r.hw_id"
            "    ORDER BY s.id DESC LIMIT 1), '') AS hw_title"
            " FROM recordings r LEFT JOIN accounts a ON a.id=r.account_id"
        )
        params: list[Any] = []
        if account_id is not None:
            sql += " WHERE r.account_id=?"
            params.append(int(account_id))
        sql += " ORDER BY r.id DESC LIMIT 500"
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ---------- 共享录音库 ----------
    def _library_rows(self) -> list[dict[str, Any]]:
        sql = (
            "SELECT r.*, a.label AS account_label, a.student_name AS account_student_name,"
            " a.login_name AS account_login_name"
            " FROM recordings r LEFT JOIN accounts a ON a.id=r.account_id ORDER BY r.id ASC"
        )
        with self.db.connect() as conn:
            rows = conn.execute(sql).fetchall()
        out = []
        for idx, row in enumerate(rows, 1):
            item = dict(row)
            item["take_no"] = idx
            item["origin_account_label"] = (
                item.get("origin_label")
                or item.get("account_label")
                or item.get("account_student_name")
                or item.get("account_login_name")
                or f"账号 {item['account_id']}"
            )
            item["origin_hw_title"] = item.get("hw_title") or ""
            item["song_name"] = item.get("song_name") or ""
            out.append(item)
        return out

    def list_library(self) -> list[dict[str, Any]]:
        """所有账号、作业、题目共享的本地录音库（新录音在前，take_no 为全库顺序号）。"""
        rows = self._library_rows()
        rows.reverse()
        return rows

    def get_library_item(self, recording_id: int) -> dict[str, Any]:
        rows = self._library_rows()
        for row in rows:
            if int(row["id"]) == int(recording_id):
                return row
        raise RecordingError("录音不存在")

    def count_for_account(self, account_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM recordings WHERE account_id=?", (int(account_id),)
            ).fetchone()
        return int(row["n"] or 0)

    def stats(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes),0) AS bytes FROM recordings"
            ).fetchone()
        return {"count": int(row["n"] or 0), "bytes": int(row["bytes"] or 0)}

    # ---------- 远端地址（按题目缓存，支持同一录音用于不同题目/作业） ----------
    def get_remote_url(self, recording_id: int, q_id: str | None = None) -> str:
        with self.db.connect() as conn:
            if q_id:
                row = conn.execute(
                    "SELECT remote_url FROM recording_uploads WHERE recording_id=? AND q_id=?",
                    (int(recording_id), q_id),
                ).fetchone()
                if row and row["remote_url"]:
                    return str(row["remote_url"])
            any_upload = conn.execute(
                "SELECT 1 FROM recording_uploads WHERE recording_id=? LIMIT 1", (int(recording_id),)
            ).fetchone()
            rec = conn.execute(
                "SELECT q_id, remote_url FROM recordings WHERE id=?", (int(recording_id),)
            ).fetchone()
        # 仅旧数据（尚未建立按题目缓存）才回退到录音原始题目的 remote_url
        if not any_upload and rec and rec["remote_url"] and (not q_id or rec["q_id"] == q_id):
            return str(rec["remote_url"])
        return ""

    def set_remote_url(self, recording_id: int, remote_url: str, q_id: str | None = None) -> None:
        ts = now_iso()
        with self.db.connect() as conn:
            rec = conn.execute(
                "SELECT q_id FROM recordings WHERE id=?", (int(recording_id),)
            ).fetchone()
            target_q = q_id or (rec["q_id"] if rec else "")
            conn.execute(
                "UPDATE recordings SET remote_url=?, remote_uploaded_at=? WHERE id=?",
                (remote_url, ts, int(recording_id)),
            )
            if target_q:
                conn.execute(
                    "INSERT INTO recording_uploads(recording_id, q_id, remote_url, uploaded_at) VALUES(?,?,?,?)"
                    " ON CONFLICT(recording_id, q_id) DO UPDATE SET remote_url=excluded.remote_url, uploaded_at=excluded.uploaded_at",
                    (int(recording_id), target_q, remote_url, ts),
                )

    # ---------- 序列化给前端 ----------
    @staticmethod
    def public_dict(row: dict[str, Any], *, play_url_prefix: str = "/api/student/recordings") -> dict[str, Any]:
        return {
            "id": row["id"],
            "q_id": row["q_id"],
            "hw_id": row["hw_id"],
            "duration_ms": row["duration_ms"],
            "size_bytes": row["size_bytes"],
            "created_at": row["created_at"],
            "label": row.get("label") or "",
            "note": row.get("note") or "",
            "source": row.get("source") or "local",
            "remote_url": row.get("remote_url") or "",
            "uploaded": bool(row.get("remote_url")),
            "take_no": row.get("take_no"),
            "play_url": f"{play_url_prefix}/{row['id']}/audio",
        }

    @staticmethod
    def public_library_dict(row: dict[str, Any]) -> dict[str, Any]:
        """共享录音库条目（给答题页与管理员试听使用）。"""
        take_no = row.get("take_no") or row["id"]
        return {
            "id": row["id"],
            "take_no": take_no,
            "duration_ms": row["duration_ms"],
            "size_bytes": row["size_bytes"],
            "created_at": row["created_at"],
            "label": row.get("label") or "",
            "note": row.get("note") or "",
            "song_name": row.get("song_name") or "",
            "origin_q_id": row["q_id"],
            "origin_hw_id": row["hw_id"],
            "origin_hw_title": row.get("origin_hw_title") or row.get("hw_title") or "",
            "origin_account_id": row["account_id"],
            "origin_account_label": row.get("origin_account_label") or row.get("origin_label") or f"账号 {row['account_id']}",
            "remote_url": row.get("remote_url") or "",
            "uploaded": bool(row.get("remote_url")),
            "play_url": f"/api/student/recordings/{row['id']}/audio",
        }

    # ---------- 管理员管理录音：备注 / 删除 ----------
    def update_note(self, recording_id: int, note: str) -> dict[str, Any]:
        note = str(note or "").strip()
        if len(note) > 300:
            raise RecordingError("备注最多 300 个字")
        row = self.get(recording_id)
        with self.db.connect() as conn:
            conn.execute("UPDATE recordings SET note=? WHERE id=?", (note, int(row["id"])))
        return self.get(recording_id)

    def delete(self, recording_id: int) -> dict[str, Any]:
        """删除一段共享录音：数据库记录、各题目云端地址缓存与本地 WAV 文件。"""
        row = self.get(recording_id)
        path = self.abs_path(row)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM recording_uploads WHERE recording_id=?", (int(row["id"]),))
            conn.execute("DELETE FROM recordings WHERE id=?", (int(row["id"]),))
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
            root = self.root.resolve()
            parent = path.parent
            while parent != root and parent.is_relative_to(root):
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
        return row

    # ---------- 删除账号相关文件 ----------
    def delete_account_files(self, account_id: int) -> None:
        root = self.root.resolve()
        target = (root / f"account_{int(account_id)}").resolve()
        if target.parent != root:
            raise RecordingError("拒绝删除异常路径")
        if target.exists():
            shutil.rmtree(target)
