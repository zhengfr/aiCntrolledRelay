"""
命令行入口:
  python -m relay_control --port COM68 on 1
  python -m relay_control --port COM68 off 1
  python -m relay_control --port COM68 toggle 1
  python -m relay_control --port COM68 query 1
  python -m relay_control --list-ports
"""
from __future__ import annotations

import argparse
import sys

from .relay import RelayBoard, list_serial_ports


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="relay_control",
        description="1路串口继电器控制台 (默认 COM68 / 9600,8N1)",
    )
    p.add_argument("--port", default="COM68", help="串口号 (默认 COM68)")
    p.add_argument("--baud", type=int, default=9600, help="波特率 (默认 9600)")
    p.add_argument("--list-ports", action="store_true", help="列出本机可用串口后退出")
    p.add_argument("action", nargs="?", choices=["on", "off", "toggle", "query"],
                   help="操作: on/off/toggle/query")
    p.add_argument("addr", nargs="?", type=int, default=1, help="开关地址 (默认 1)")
    p.add_argument("--no-ack", action="store_true", help="on/off 不等待反馈")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    if args.list_ports:
        ports = list_serial_ports()
        if not ports:
            print("(未发现任何串口)")
        else:
            for p in ports:
                print(p)
        return 0

    if not args.action:
        build_parser().print_help()
        return 1

    try:
        with RelayBoard(port=args.port, baudrate=args.baud) as rb:
            if args.action == "on":
                r = rb.on(args.addr, ack=not args.no_ack)
            elif args.action == "off":
                r = rb.off(args.addr, ack=not args.no_ack)
            elif args.action == "toggle":
                r = rb.toggle(args.addr)
            elif args.action == "query":
                r = rb.query(args.addr)
            else:
                print(f"未知操作: {args.action}")
                return 2

            if r is None:
                print(f"[OK] {args.action} 第{args.addr}路 (无反馈模式)")
            else:
                print(f"[OK] 第{r['addr']}路 当前状态: {r['state']}  "
                      f"(反馈帧: {r['raw'].hex(' ').upper()})")
        return 0
    except Exception as e:
        print(f"[ERR] {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
