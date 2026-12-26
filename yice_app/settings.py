"""运行配置。所有路径/上游地址均可通过环境变量覆盖，便于测试与部署。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)


@dataclass
class Config:
    data_dir: Path
    public_dir: Path = field(default_factory=lambda: BASE_DIR / "public")
    upstream_base: str = "https://yicestu.jsnje.cn"
    cdn_base: str = "https://yicecdn.jsnje.cn"
    allowed_media_hosts: set[str] = field(
        default_factory=lambda: {"yicecdn.jsnje.cn", "yicestu.jsnje.cn"}
    )
    host: str = "0.0.0.0"
    port: int = 8787
    default_admin_user: str = "admin"
    default_admin_password: str = "admin123"
    user_agent: str = DEFAULT_UA
    max_recording_bytes: int = 40 * 1024 * 1024
    session_days: int = 7

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def key_path(self) -> Path:
        return self.data_dir / "secret.key"

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def media_cache_dir(self) -> Path:
        return self.cache_dir / "media"

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.recordings_dir,
            self.cache_dir,
            self.media_cache_dir,
            self.public_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.data_dir, 0o700)
        except OSError:
            pass

    @classmethod
    def from_env(cls, data_dir: str | Path | None = None) -> "Config":
        raw_dir = data_dir or os.environ.get("YICE_DATA_DIR") or (BASE_DIR / "data")
        upstream = os.environ.get("YICE_UPSTREAM_BASE", "https://yicestu.jsnje.cn").rstrip("/")
        cdn = os.environ.get("YICE_CDN_BASE", "https://yicecdn.jsnje.cn").rstrip("/")
        hosts = {"yicecdn.jsnje.cn", "yicestu.jsnje.cn"}
        for base in (upstream, cdn):
            host = _hostname(base)
            if host:
                hosts.add(host)
        extra = os.environ.get("YICE_ALLOWED_MEDIA_HOSTS", "")
        for item in extra.split(","):
            if item.strip():
                hosts.add(item.strip().lower())
        return cls(
            data_dir=Path(raw_dir).expanduser().resolve(),
            public_dir=BASE_DIR / "public",
            upstream_base=upstream,
            cdn_base=cdn,
            allowed_media_hosts=hosts,
            host=os.environ.get("YICE_HOST", "0.0.0.0"),
            port=int(os.environ.get("YICE_PORT", "8787")),
            default_admin_user=os.environ.get("YICE_ADMIN_USER", "admin"),
            default_admin_password=os.environ.get("YICE_ADMIN_PASSWORD", "admin123"),
            max_recording_bytes=int(
                os.environ.get("YICE_MAX_RECORDING_BYTES", str(40 * 1024 * 1024))
            ),
        )


def _hostname(url: str) -> str:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
