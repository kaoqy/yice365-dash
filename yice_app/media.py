"""本地媒体缓存：图片 / 音频 / 视频 / 乐谱等统一走本地代理并落盘缓存。"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .db import Database, now_iso

_EXT_WHITELIST = {
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".bmp",
    ".svg",
    ".mp3",
    ".wav",
    ".m4a",
    ".aac",
    ".ogg",
    ".mp4",
    ".webm",
    ".mov",
    ".xml",
    ".json",
    ".pdf",
}


class MediaError(RuntimeError):
    pass


class MediaCache:
    def __init__(self, cfg, db: Database):
        self.cfg = cfg
        self.db = db
        self.dir = cfg.media_cache_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._prefetch_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="media-prefetch")
        self._prefetching: set[str] = set()
        self._prefetch_guard = threading.Lock()
        self._meta_cache: dict[str, dict[str, Any]] = {}
        self._meta_lock = threading.Lock()

    # ---------- URL 校验 ----------
    def is_allowed(self, url: str) -> bool:
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return False
        if parts.scheme not in ("http", "https"):
            return False
        if not parts.hostname or parts.username or parts.password:
            return False
        host = parts.hostname.lower()
        return host in self.cfg.allowed_media_hosts

    # ---------- 路径与键 ----------
    @staticmethod
    def key_for(url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()

    @staticmethod
    def _ext_for(url: str) -> str:
        path = urllib.parse.urlsplit(url).path
        ext = Path(path).suffix.lower()
        if ext in _EXT_WHITELIST:
            return ext
        return ".bin"

    def _path_for(self, key: str, url: str) -> Path:
        return self.dir / key[:2] / (key + self._ext_for(url))

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            return lock

    def rel_path(self, path: Path) -> str:
        return path.resolve().relative_to(self.dir.resolve()).as_posix()

    # ---------- 查询 ----------
    def get_cached(self, url: str) -> dict[str, Any] | None:
        key = self.key_for(url)
        with self._meta_lock:
            meta = self._meta_cache.get(key)
        if meta is not None:
            if (self.dir / meta["rel_path"]).is_file():
                return dict(meta)
            with self._meta_lock:
                self._meta_cache.pop(key, None)
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM media_cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        path = self.dir / row["rel_path"]
        if not path.is_file():
            return None
        record = dict(row)
        with self._meta_lock:
            self._meta_cache[key] = record
        return dict(record)

    def cached_urls(self, urls: list[str]) -> set[str]:
        """一次查询批量判断哪些 URL 已缓存，避免逐条打开 SQLite。"""
        clean = list(dict.fromkeys(str(u) for u in (urls or []) if u))
        if not clean:
            return set()
        by_key = {self.key_for(u): u for u in clean}
        keys = list(by_key.keys())
        found: set[str] = set()
        with self.db.connect() as conn:
            for start in range(0, len(keys), 400):
                chunk = keys[start : start + 400]
                marks = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT key, rel_path FROM media_cache WHERE key IN ({marks})", chunk
                ).fetchall()
                for row in rows:
                    if (self.dir / row["rel_path"]).is_file():
                        found.add(by_key[row["key"]])
        return found

    def has(self, url: str) -> bool:
        return self.get_cached(url) is not None

    def cached_count(self, urls: list[str]) -> int:
        return len(self.cached_urls(urls))

    # ---------- 下载 ----------
    def _download(self, url: str, key: str) -> dict[str, Any]:
        if not self.is_allowed(url):
            raise MediaError("不允许代理该媒体地址")
        cache = self

        class SafeRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                if not cache.is_allowed(newurl):
                    raise MediaError("媒体重定向到了不允许的地址")
                return super().redirect_request(req, fp, code, msg, headers, newurl)

        opener = urllib.request.build_opener(SafeRedirect)
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": self.cfg.user_agent,
                "Accept": "*/*",
                "Referer": self.cfg.upstream_base + "/",
            },
            method="GET",
        )
        dest = self._path_for(key, url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + f".part-{uuid.uuid4().hex[:8]}")
        max_bytes = 256 * 1024 * 1024
        try:
            with opener.open(req, timeout=45) as resp:
                ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
                if not ctype or ctype == "application/octet-stream":
                    ctype = mimetypes.guess_type(url)[0] or "application/octet-stream"
                total = 0
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = resp.read(64 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise MediaError("媒体文件过大")
                        fh.write(chunk)
            if total == 0:
                raise MediaError("媒体文件为空")
            os.replace(tmp, dest)
        except MediaError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        except urllib.error.HTTPError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise MediaError(f"媒体源返回 HTTP {exc.code}") from exc
        except Exception as exc:  # noqa: BLE001
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise MediaError(f"媒体下载失败：{exc}") from exc

        ts = now_iso()
        rel = self.rel_path(dest)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO media_cache(key, url, rel_path, content_type, size_bytes, created_at, last_access_at, hits)"
                " VALUES(?,?,?,?,?,?,?,0)"
                " ON CONFLICT(key) DO UPDATE SET url=excluded.url, rel_path=excluded.rel_path,"
                " content_type=excluded.content_type, size_bytes=excluded.size_bytes,"
                " created_at=excluded.created_at, last_access_at=excluded.last_access_at, hits=0",
                (key, url, rel, ctype, total, ts, ts),
            )
            row = conn.execute("SELECT * FROM media_cache WHERE key=?", (key,)).fetchone()
        record = dict(row)
        with self._meta_lock:
            self._meta_cache[key] = record
        return record

    def fetch(self, url: str) -> tuple[dict[str, Any], bool]:
        """返回 (缓存记录, 是否命中缓存)。"""
        url = str(url or "").strip()
        if not url:
            raise MediaError("缺少媒体地址")
        cached = self.get_cached(url)
        if cached:
            self._touch(cached["key"])
            return cached, True
        key = self.key_for(url)
        lock = self._lock_for(key)
        with lock:
            cached = self.get_cached(url)
            if cached:
                self._touch(cached["key"])
                return cached, True
            record = self._download(url, key)
            return record, False

    def _touch(self, key: str) -> None:
        try:
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE media_cache SET hits=hits+1, last_access_at=? WHERE key=?",
                    (now_iso(), key),
                )
        except Exception:
            pass

    # ---------- 预取 ----------
    def prefetch(self, urls: list[str]) -> None:
        allowed = [u for u in dict.fromkeys(urls or []) if u and self.is_allowed(u)]
        cached = self.cached_urls(allowed)
        for url in allowed:
            if url in cached:
                continue
            key = self.key_for(url)
            with self._prefetch_guard:
                if key in self._prefetching:
                    continue
                self._prefetching.add(key)

            def work(u=url, k=key):
                try:
                    self.fetch(u)
                except Exception:
                    pass
                finally:
                    with self._prefetch_guard:
                        self._prefetching.discard(k)

            try:
                self._prefetch_pool.submit(work)
            except RuntimeError:
                with self._prefetch_guard:
                    self._prefetching.discard(key)

    # ---------- 统计与清理 ----------
    def stats(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS files, COALESCE(SUM(size_bytes),0) AS bytes,"
                " COALESCE(SUM(hits),0) AS hits FROM media_cache"
            ).fetchone()
        files = int(row["files"] or 0)
        size = int(row["bytes"] or 0)
        return {"files": files, "bytes": size, "hits": int(row["hits"] or 0)}

    def clear(self) -> dict[str, Any]:
        root = self.dir.resolve()
        if root.exists() and root.is_dir():
            # 仅删除缓存目录本身，路径已确认位于 data/cache/media
            shutil.rmtree(root)
        root.mkdir(parents=True, exist_ok=True)
        with self._meta_lock:
            self._meta_cache.clear()
        with self.db.connect() as conn:
            conn.execute("DELETE FROM media_cache")
        return self.stats()


# ---------- Range 文件响应 ----------
def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    if not header or not header.startswith("bytes="):
        return None
    spec = header[6:].split(",")[0].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    try:
        if start_s == "":
            length = int(end_s)
            if length <= 0:
                return None
            start = max(0, size - length)
            end = size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else size - 1
    except ValueError:
        return None
    if start < 0 or start >= size:
        return None
    end = min(end, size - 1)
    if end < start:
        return None
    return start, end


def serve_file_range(
    handler,
    path: Path,
    content_type: str,
    *,
    cache_control: str | None = None,
    extra_headers: dict[str, str] | None = None,
    filename: str | None = None,
) -> None:
    """为 BaseHTTPRequestHandler 输出支持 Range 的文件响应（音频拖动进度需要）。"""
    path = Path(path)
    if not path.is_file():
        handler.send_error_json(404, "文件不存在")
        return
    size = path.stat().st_size
    range_header = handler.headers.get("Range")
    byte_range = _parse_range(range_header, size) if range_header else None
    if range_header and byte_range is None:
        handler.send_response(416)
        handler.send_header("Content-Range", f"bytes */{size}")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return

    if byte_range:
        start, end = byte_range
        length = end - start + 1
        handler.send_response(206)
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    else:
        start, end = 0, size - 1
        length = size
        handler.send_response(200)

    handler.send_header("Content-Type", content_type or "application/octet-stream")
    handler.send_header("Content-Length", str(length))
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("X-Content-Type-Options", "nosniff")
    if cache_control:
        handler.send_header("Cache-Control", cache_control)
    if filename:
        safe = filename.replace('"', "")
        handler.send_header("Content-Disposition", f'inline; filename="{safe}"')
    if extra_headers:
        for k, v in extra_headers.items():
            handler.send_header(k, v)
    handler.end_headers()
    if handler.command == "HEAD":
        return
    try:
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                remaining -= len(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass
