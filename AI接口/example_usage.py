"""
快速示例: 在 AI 接口中直接 import 使用
运行前请确认继电器接在 COM68
"""
from relay_control import RelayBoard

if __name__ == "__main__":
    # 默认 COM68 / 9600 / 8N1
    with RelayBoard(port="COM68", default_addr=1) as rb:
        print("查询第1路:", rb.query())
        rb.on(1)                 # 打开第1路
        print("查询第1路:", rb.query())
        rb.toggle(1)              # 取反
        print("查询第1路:", rb.query())
        rb.off(1)                 # 关闭第1路
        print("查询第1路:", rb.query())
