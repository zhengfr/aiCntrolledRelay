# relay_control —— 1路串口继电器 Python 调用包

依据《串口继电器指令表.xlsx》封装串口指令，默认串口 **COM68**（9600 / 8 / N / 1），供 AI 接口在控制台直接 import 调用。

---

## 一、目录结构

```
AI接口/
├── relay_control/          # Python package
│   ├── __init__.py         # 对外导出
│   ├── __main__.py         # 支持 python -m relay_control
│   ├── protocol.py         # 帧构造 / 校验 / 解析
│   ├── relay.py            # RelayBoard 高层封装（pyserial）
│   └── cli.py              # 命令行入口
├── example_usage.py        # 使用示例
├── setup.py                # 打包/安装配置
└── readme.md               # 本文件
```

---

## 二、协议说明（来自指令表）

帧格式（4 字节，16 进制）：

| 字节 | 含义 | 取值 |
|------|------|------|
| 数据1 | 起始标志 | 固定 `0xA0` |
| 数据2 | 开关地址码 | `0x01`–`0xFE`（1–254 路） |
| 数据3 | 操作数据 | 见下表 |
| 数据4 | 校验码（低8位） | `(数据1 + 数据2 + 数据3) % 0x100` |

操作码定义：

| 操作码 | 含义 |
|--------|------|
| `0x00` | 关（不反馈） |
| `0x01` | 开（不反馈） |
| `0x02` | 关（反馈） |
| `0x03` | 开（反馈） |
| `0x04` | 取反（反馈） |
| `0x05` | 查询状态（反馈） |

反馈帧格式与发送帧相同，其中数据3：`0x00`=关，`0x01`=开。

应用举例（已与指令表核对一致）：

- 打开第1路（不反馈）：`A0 01 01 A2`
- 关闭第1路（不反馈）：`A0 01 00 A1`
- 查询第1路：`A0 01 05 A6`

---

## 三、环境要求

- Python ≥ 3.8
- 依赖：`pyserial >= 3.5`

安装依赖：

```powershell
pip install pyserial
```

---

## 四、Python 中直接调用（AI 接口使用）

将 `AI接口` 目录加入 `sys.path` 后即可 import：

```python
import sys
sys.path.insert(0, r"e:\pcb\多路AI控制继电器\AI接口")

from relay_control import RelayBoard

# 默认 COM68 / 9600 / 8N1
with RelayBoard(port="COM68", default_addr=1) as rb:
    print(rb.query(1))   # 查询第1路状态  -> {'addr':1, 'state':'on'/'off', 'raw':...}
    rb.on(1)              # 打开第1路（带反馈）
    rb.off(1)            # 关闭第1路（带反馈）
    rb.toggle(1)         # 取反第1路
    rb.on(1, ack=False)  # 打开但不等待反馈
```

也可手动开关串口（不用 with）：

```python
rb = RelayBoard(port="COM68").open()
rb.query()
rb.close()
```

辅助函数：

```python
from relay_control import build_frame, parse_response, list_serial_ports

build_frame(1, 0x05)            # -> b'\xa0\x01\x05\xa6'
parse_response(b'\xa0\x01\x01\xa2')   # -> {'addr':1, 'state':'on', ...}
list_serial_ports()             # -> ['COM3', 'COM68', ...]
```

完整可运行示例见 [example_usage.py](example_usage.py)：

```powershell
cd e:\pcb\多路AI控制继电器\AI接口
python example_usage.py
```

---

## 五、命令行控制台使用（COM68）

```powershell
cd e:\pcb\多路AI控制继电器\AI接口

# 列出所有可用串口
python -m relay_control --list-ports

# 查询第1路状态（默认 COM68）
python -m relay_control query 1

# 打开 / 关闭 / 取反 第1路
python -m relay_control --port COM68 on 2
python -m relay_control --port COM68 off 1
python -m relay_control --port COM68 toggle 1

# on/off 不等待反馈
python -m relay_control --port COM68 on 1 --no-ack

# 其他路数（2-254）
python -m relay_control --port COM68 on 2
```

---

## 六、打包为 Python 可安装 package

### 方式 A：本地可编辑安装（开发推荐）

```powershell
cd e:\pcb\多路AI控制继电器\AI接口
pip install -e .
```

安装后任意目录下均可使用：

```powershell
python -c "from relay_control import RelayBoard; print(RelayBoard('COM68').open().query(1))"

# 并注册了控制台脚本
relay_control --port COM68 query 1.

python -c "from relay_control import RelayBoard; print(RelayBoard('COM68').open().on(2))"
```

### 方式 B：构建发行包（whl / tar.gz）

```powershell
cd e:\pcb\多路AI控制继电器\AI接口
pip install build
python -m build
```

产物位于 `dist/` 下：

- `relay_control-1.0.0-py3-none-any.whl`
- `relay_control-1.0.0.tar.gz`

其他机器安装：

```powershell
pip install dist\relay_control-1.0.0-py3-none-any.whl
```

### 方式 C：打包为独立 EXE（无需装 Python）

```powershell
cd e:\pcb\多路AI控制继电器\AI接口
pip install pyinstaller
pyinstaller -F -n relay_control --hidden-import pyserial cli.py
```

> 注：`cli.py` 内为相对包引用，打包时建议改为 `relay_control.cli:main` 入口；EXE 产物在 `dist\relay_control.exe`。
>
> 示例：`dist\relay_control.exe --port COM68 query 1`

---

## 七、AI 接口对接要点

1. **串口号**：默认 `COM68`，如控制台 COM 口变化，调用时显式传 `port=xxx`。
2. **串口占用**：同一时刻只能有一个进程打开 COM68；使用 `with RelayBoard(...)` 确保退出时释放。
3. **无反馈指令**（`ack=False`）返回 `None`；带反馈指令返回 dict 含 `state`（`on`/`off`）。
4. **反馈帧校验失败**会抛 `ValueError`，AI 层应捕获并提示用户检查接线/波特率。
5. **首帧延迟**：打开串口后已自动 `sleep(0.1)` 等模块就绪；如异常可加大 `RelayBoard(timeout=1.0)`。
