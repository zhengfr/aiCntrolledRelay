"""程序入口：启动图形界面 + 公开 HTTP API（默认 127.0.0.1:8765）。

用法：
    python app.py                     # 图形界面 + API
    python app.py --no-gui            # 仅 API（无界面）
    python app.py --no-api            # 仅图形界面
    python app.py --port 9000 --host 0.0.0.0
"""

from __future__ import annotations

import argparse
import sys
import time

from usbrelay.api_server import ApiServer
from usbrelay.controller import RelayController


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AI Relay 8CH + AIN8 上位机")
    parser.add_argument("--host", default="127.0.0.1",
                        help="API 监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765,
                        help="API 端口（默认 8765）")
    parser.add_argument("--api-key", default="",
                        help="可选 API Key（请求头 X-API-Key）")
    parser.add_argument("--no-api", action="store_true", help="不启动 HTTP API")
    parser.add_argument("--no-gui", action="store_true", help="只启动 API")
    parser.add_argument("--scpi", action="store_true",
                        help="同时启动 SCPI 兼容服务（TCP，默认 5025）")
    parser.add_argument("--scpi-port", type=int, default=5025,
                        help="SCPI 监听端口（默认 5025）")
    args = parser.parse_args(argv)

    controller = RelayController()

    api_url = ""
    server = None
    if not args.no_api:
        try:
            server = ApiServer(controller, host=args.host, port=args.port,
                               api_key=args.api_key).start()
            api_url = f"http://{args.host}:{args.port}"
            print(f"[API] {api_url}")
            print(f"[API] 文档 {api_url}/docs")
        except OSError as exc:
            print(f"[API] 启动失败：{exc}", file=sys.stderr)
            if args.no_gui:
                return 2

    scpi = None
    if args.scpi:
        from usbrelay.scpi_server import ScpiServer
        try:
            scpi = ScpiServer(controller, host=args.host,
                              port=args.scpi_port).start()
            print(f"[SCPI] {args.host}:{scpi.port}")
        except OSError as exc:
            print(f"[SCPI] 启动失败：{exc}", file=sys.stderr)

    if args.no_gui:
        print("[i] 仅 API 模式，Ctrl+C 退出")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        if server:
            server.stop()
        if scpi:
            scpi.stop()
        return 0

    try:
        from usbrelay.gui import run
        run(controller, api_url)
    finally:
        if server:
            server.stop()
        if scpi:
            scpi.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
