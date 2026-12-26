#!/usr/bin/env python3
"""艺测作业台启动入口。

用法:
    python3 server.py                 # 默认 0.0.0.0:8787，数据目录 ./data
    python3 server.py --port 9000
    YICE_ADMIN_PASSWORD=... python3 server.py
"""
from __future__ import annotations

import argparse
import os
import sys

from yice_app.settings import Config


def main() -> int:
    parser = argparse.ArgumentParser(description="艺测作业台")
    parser.add_argument("--host", default=None, help="监听地址（默认 0.0.0.0，可用 YICE_HOST 覆盖）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认 8787，可用 YICE_PORT 覆盖）")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认 ./data，可用 YICE_DATA_DIR 覆盖）")
    args = parser.parse_args()

    if args.host:
        os.environ["YICE_HOST"] = args.host
    if args.port:
        os.environ["YICE_PORT"] = str(args.port)
    if args.data_dir:
        os.environ["YICE_DATA_DIR"] = args.data_dir

    cfg = Config.from_env()
    from yice_app.server import create_server

    try:
        server, app = create_server(cfg)
    except OSError as exc:
        if getattr(exc, "errno", None) in (48, 98):  # macOS / Linux: Address already in use
            print(f"启动失败：端口 {cfg.port} 已被占用。", file=sys.stderr)
            print(f"如果服务已在运行，可直接访问 http://localhost:{cfg.port}/；", file=sys.stderr)
            print("否则请先停止占用该端口的旧进程，再重新运行 ./start.sh。", file=sys.stderr)
            return 1
        raise
    host, port = server.server_address[0], server.server_address[1]
    print("艺测作业台已启动")
    print(f"  前台:   http://localhost:{port}/")
    print(f"  后台:   http://localhost:{port}/#/admin")
    print(f"  监听:   {host}:{port}")
    print(f"  数据:   {cfg.data_dir}")
    with app.db.connect() as conn:
        row = conn.execute("SELECT username, must_change_password FROM admins LIMIT 1").fetchone()
        if row and row["must_change_password"]:
            print(f"  管理员: {row['username']} / {cfg.default_admin_password}（初始密码，请登录后台后修改）")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
