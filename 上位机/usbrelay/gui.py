"""深色科技风图形界面（Tkinter，零第三方 UI 依赖）。"""

from __future__ import annotations

import collections
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from . import protocol as P
from .controller import RelayController, app_dir

# ---------------- 主题 ----------------

BG = "#070B14"
PANEL = "#0C1523"
CARD = "#0C1626"
CARD_ON = "#0B1F2A"
BORDER = "#1A2E44"
CYAN = "#00E5FF"
GREEN = "#00FFA3"
MAGENTA = "#FF3D9A"
AMBER = "#FFB020"
TEXT = "#E6F1FF"
MUTED = "#6E879E"
DIM = "#3B5570"

FONT = "Microsoft YaHei UI"
MONO = "Consolas"


def rounded(canvas: tk.Canvas, x1, y1, x2, y2, r=10, **kw):
    """在 Canvas 上画圆角矩形（平滑多边形）。"""
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


class NeonButton(tk.Canvas):
    """圆角霓虹按钮。"""

    def __init__(self, master, text: str, command: Callable[[], None],
                 width=110, height=30, color=CYAN, bg=PANEL,
                 style: str = "solid", font_size=9):
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, cursor="hand2")
        self._cw, self._ch = width, height
        self._text = text
        self._command = command
        self._color = color
        self._style = style
        self._enabled = True
        self._hover = False
        self._font = (FONT, font_size, "bold")
        self._draw()
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _draw(self):
        self.delete("all")
        w, h = self._cw, self._ch
        if self._style == "solid":
            fill = self._color if self._enabled else "#20303F"
            fg = "#04121A" if self._enabled else DIM
            if self._hover and self._enabled:
                fill = "#FFFFFF"
            rounded(self, 1, 1, w - 1, h - 1, 9, fill=fill, outline="")
        else:
            fill = "#0F2233" if self._hover and self._enabled else "#0B1725"
            fg = self._color if self._enabled else DIM
            rounded(self, 1, 1, w - 1, h - 1, 9,
                    fill=fill, outline=self._color if self._enabled else DIM,
                    width=1)
        self.create_text(w / 2, h / 2 + 1, text=self._text,
                         fill=fg, font=self._font)

    def _click(self, _event):
        if self._enabled and self._command:
            self._command()

    def _enter(self, _event):
        self._hover = True
        self._draw()

    def _leave(self, _event):
        self._hover = False
        self._draw()

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        self._draw()

    def set_text(self, text: str):
        self._text = text
        self._draw()


class ToggleSwitch(tk.Canvas):
    """开关（自绘，带发光效果）。"""

    def __init__(self, master, command: Callable[[bool], None],
                 width=58, height=28, bg=CARD):
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, cursor="hand2")
        self._cw, self._ch = width, height
        self._command = command
        self._on = False
        self._enabled = True
        self._draw()
        self.bind("<Button-1>", self._click)

    def _draw(self):
        self.delete("all")
        w, h = self._cw, self._ch
        pad = 2
        track = GREEN if self._on else "#16293C"
        if self._enabled and self._on:
            rounded(self, 0, 0, w, h, h / 2, fill="#0F3B33", outline="")
        rounded(self, pad, pad, w - pad, h - pad, (h - 2 * pad) / 2,
                fill=track, outline="")
        knob_r = (h - 2 * pad) / 2 - 2
        cx = (w - pad - knob_r - 2) if self._on else (pad + knob_r + 2)
        cy = h / 2
        self.create_oval(cx - knob_r, cy - knob_r, cx + knob_r, cy + knob_r,
                         fill="#FFFFFF" if self._on else "#7C93A8", outline="")

    def _click(self, _event):
        if not self._enabled:
            return
        self._on = not self._on
        self._draw()
        if self._command:
            self._command(self._on)

    def set_state(self, on: bool, enabled: bool = True):
        self._on = bool(on)
        self._enabled = enabled
        self._draw()


class ChannelCard(tk.Canvas):
    """单个继电器通道卡片。"""

    W, H = 248, 184

    def __init__(self, master, channel: int, controller: RelayController,
                 log: Callable[[str, str], None]):
        super().__init__(master, width=self.W, height=self.H, bg=BG,
                         highlightthickness=0)
        self.channel = channel
        self.controller = controller
        self._log = log
        self._info = P.ChannelInfo(channel)
        self._pulse = 0
        self._online = False
        self._build()

    # ---------------- 构建 ----------------

    def _build(self):
        w, h = self.W, self.H
        port, net, pin = P.PIN_MAP[self.channel - 1]

        self.border_id = rounded(self, 1, 1, w - 1, h - 1, 12,
                                 fill=CARD, outline=BORDER, width=1)
        self.glow_id = rounded(self, 3, 3, w - 3, h - 3, 10,
                               fill="", outline=BORDER, width=1)

        self.create_text(12, 10, anchor="nw", text=f"CH{self.channel}",
                         fill=TEXT, font=(MONO, 15, "bold"))
        self.create_text(12, 34, anchor="nw",
                         text=f"{port} · {net}/{pin}",
                         fill=MUTED, font=(FONT, 7))

        self.status_dot = self.create_oval(w - 82, 16, w - 72, 26,
                                           fill=DIM, outline="")

        self.toggle = ToggleSwitch(self, command=self._on_toggle, bg=CARD,
                                   width=50, height=24)
        self.create_window(w - 10, 10, anchor="ne", window=self.toggle)

        self.create_line(10, 50, w - 10, 50, fill="#16283C")

        # 吸合 / 断开时间 / 循环次数
        self.create_text(10, 58, anchor="nw", text="通ms", fill=MUTED,
                         font=(FONT, 7))
        self.entry_on = self._entry(42, 54, 50)
        self.create_text(100, 58, anchor="nw", text="断ms", fill=MUTED,
                         font=(FONT, 7))
        self.entry_off = self._entry(132, 54, 50)
        self.create_text(190, 58, anchor="nw", text="次", fill=MUTED,
                         font=(FONT, 7))
        self.entry_repeat = self._entry(206, 54, 34)
        self.create_text(210, 84, anchor="nw", text="0=∞", fill=DIM,
                         font=(FONT, 6))

        # 操作按钮
        self.btn_start = NeonButton(self, "循环", self._on_start,
                                    width=74, height=26, color=CYAN,
                                    bg=CARD, style="solid", font_size=8)
        self.create_window(10, 96, anchor="nw", window=self.btn_start)
        self.btn_pulse = NeonButton(self, "脉冲", self._on_pulse,
                                    width=62, height=26, color=GREEN,
                                    bg=CARD, style="ghost", font_size=8)
        self.create_window(90, 96, anchor="nw", window=self.btn_pulse)
        self.btn_stop = NeonButton(self, "停止", self._on_stop,
                                   width=54, height=26, color=MUTED,
                                   bg=CARD, style="ghost", font_size=8)
        self.create_window(158, 96, anchor="nw", window=self.btn_stop)

        # 进度条
        self.create_rectangle(10, 146, w - 10, 150, fill="#122031", outline="")
        self.progress_id = self.create_rectangle(10, 146, 10, 150,
                                                 fill=CYAN, outline="")

        self.state_text = self.create_text(10, 158, anchor="nw",
                                           text="离线", fill=DIM,
                                           font=(FONT, 7))

    def _entry(self, x, y, width=56) -> tk.Entry:
        e = tk.Entry(self, width=6, justify="center", bg="#081120",
                     fg=TEXT, insertbackground=CYAN, relief="flat",
                     highlightthickness=1, highlightbackground="#1A2E44",
                     highlightcolor=CYAN, font=(MONO, 10))
        self.create_window(x, y, anchor="nw", window=e, width=width, height=26)
        e.bind("<Return>", lambda _e: self._on_start())
        return e

    # ---------------- 交互 ----------------

    def _on_toggle(self, on: bool):
        self._run(lambda: self.controller.set_channel(self.channel, on))

    def _read_timing(self) -> tuple[int, int, int]:
        try:
            on_ms = int(float(self.entry_on.get() or "500"))
        except ValueError:
            on_ms = 500
        try:
            off_ms = int(float(self.entry_off.get() or "500"))
        except ValueError:
            off_ms = 500
        try:
            repeat = int(float(self.entry_repeat.get() or "0"))
        except ValueError:
            repeat = 0
        on_ms = max(1, min(on_ms, 3600000))
        off_ms = max(0, min(off_ms, 3600000))
        repeat = max(0, min(repeat, 65535))
        return on_ms, off_ms, repeat

    def _on_start(self):
        on_ms, off_ms, repeat = self._read_timing()
        self._run(lambda: self.controller.set_cycle(
            self.channel, on_ms, off_ms, repeat, start_on=True))

    def _on_pulse(self):
        on_ms, off_ms, _repeat = self._read_timing()
        self._run(lambda: self.controller.set_cycle(
            self.channel, on_ms, off_ms, 1, start_on=True))

    def _on_stop(self):
        self._run(lambda: self.controller.stop_cycle(self.channel))

    def _run(self, action):
        def worker():
            try:
                action()
            except Exception as exc:
                self._log("error", f"CH{self.channel}: {exc}")
        threading.Thread(target=worker, daemon=True).start()

    # ---------------- 刷新 ----------------

    def update_info(self, info: P.ChannelInfo, online: bool, pulse: int):
        self._info = info
        self._online = online
        self._pulse = pulse

        if self.focus_get() is not self.entry_on:
            self.entry_on.delete(0, "end")
            self.entry_on.insert(0, str(info.on_ms))
        if self.focus_get() is not self.entry_off:
            self.entry_off.delete(0, "end")
            self.entry_off.insert(0, str(info.off_ms))
        if self.focus_get() is not self.entry_repeat:
            self.entry_repeat.delete(0, "end")
            self.entry_repeat.insert(0, str(info.repeat))

        self.toggle.set_state(info.state, enabled=online)

        if not online:
            self.itemconfig(self.border_id, fill=CARD, outline=BORDER)
            self.itemconfig(self.status_dot, fill=DIM)
            self.itemconfig(self.state_text, text="离线", fill=DIM)
            self.coords(self.progress_id, 10, 146, 10, 150)
            self.itemconfig(self.progress_id, fill=DIM)
            self.btn_start.set_enabled(False)
            self.btn_pulse.set_enabled(False)
            self.btn_stop.set_enabled(False)
            return

        self.btn_start.set_enabled(True)
        self.btn_pulse.set_enabled(True)
        self.btn_stop.set_enabled(True)

        if info.active:
            color = CYAN if info.phase else AMBER
            glow = "#12455A" if (pulse % 2 == 0) else "#0E3247"
            self.itemconfig(self.border_id, fill=CARD, outline=color)
            self.itemconfig(self.glow_id, outline=glow)
            self.itemconfig(self.status_dot, fill=color)

            duration = info.on_ms if info.phase else info.off_ms
            left = max(0, info.phase_left_ms)
            frac = 0.0 if duration <= 0 else max(0.0, min(1.0, 1 - left / duration))
            x2 = 10 + (self.W - 20) * frac
            self.coords(self.progress_id, 10, 146, max(10, x2), 150)
            self.itemconfig(self.progress_id, fill=color)

            remain = "∞" if info.repeat == 0 else info.remain
            phase = "吸合" if info.phase else "断开"
            self.itemconfig(
                self.state_text,
                text=f"{phase}中 · 剩余 {left}ms · 剩 {remain} 次",
                fill=color)
        elif info.state:
            self.itemconfig(self.border_id, fill=CARD, outline=GREEN)
            self.itemconfig(self.glow_id, outline="#0F3B33")
            self.itemconfig(self.status_dot, fill=GREEN)
            self.coords(self.progress_id, 10, 146, self.W - 10, 150)
            self.itemconfig(self.progress_id, fill=GREEN)
            self.itemconfig(self.state_text, text="稳态 · 吸合 ON", fill=GREEN)
        else:
            self.itemconfig(self.border_id, fill=CARD, outline=BORDER)
            self.itemconfig(self.glow_id, outline=BORDER)
            self.itemconfig(self.status_dot, fill="#25384D")
            self.coords(self.progress_id, 10, 146, 10, 150)
            self.itemconfig(self.progress_id, fill=DIM)
            self.itemconfig(self.state_text, text="稳态 · 断开 OFF", fill=MUTED)


class TimelinePanel(tk.Canvas):
    """8 路通断时间线（逻辑分析仪风格）。"""

    H = 176
    MAX_POINTS = 48

    def __init__(self, master, width=1048):
        super().__init__(master, width=width, height=self.H, bg="#070D18",
                         highlightthickness=1, highlightbackground=BORDER)
        self._cw = width
        self.history = [collections.deque(maxlen=self.MAX_POINTS)
                        for _ in range(P.CHANNELS)]
        self.create_text(12, 10, anchor="nw", text="通断时间线",
                         fill=TEXT, font=(FONT, 8, "bold"))
        self.create_text(width - 12, 10, anchor="ne",
                         text=f"最近 {self.MAX_POINTS * 0.3:.0f}s",
                         fill=DIM, font=(FONT, 7))

    def push(self, snap: P.Snapshot):
        for i in range(P.CHANNELS):
            state = 0
            if i < len(snap.channels):
                state = 1 if snap.channels[i].state else 0
            self.history[i].append(state)

    def redraw(self, snap: P.Snapshot):
        self.delete("dyn")
        x0, x1 = 42, self._cw - 14
        step = (x1 - x0) / self.MAX_POINTS
        online = snap.connected and snap.mode == "app"

        for i in range(P.CHANNELS):
            y = 28 + i * 18
            self.create_line(x0, y, x1, y, fill="#101E2E", tags="dyn")
            self.create_text(10, y, anchor="w", text=f"CH{i + 1}",
                             fill=MUTED if online else DIM,
                             font=(MONO, 7), tags="dyn")

            hist = list(self.history[i])
            active = bool(snap.channels[i].active) if i < len(snap.channels) else False
            color = CYAN if active else GREEN
            start = None
            for idx, val in enumerate(hist):
                if val and start is None:
                    start = idx
                elif not val and start is not None:
                    self._seg(x0 + start * step, x0 + idx * step, y, color)
                    start = None
            if start is not None:
                self._seg(x0 + start * step, x0 + len(hist) * step, y, color)

        for k in range(0, self.MAX_POINTS, 8):
            gx = x0 + k * step
            self.create_line(gx, 24, gx, 168, fill="#0C1826", tags="dyn")

    def _seg(self, xa, xb, y, color):
        if xb - xa < 1:
            xb = xa + 1
        self.create_line(xa, y, xb, y, fill=color, width=4, tags="dyn")


class AinWindow(tk.Toplevel):
    """AIN0~AIN7 扩展接口面板：ADC / 数字 IO / SPI / I2C / UART。"""

    MODES = (("ADC", "adc"), ("DIN", "din"), ("DOUT", "dout"))

    def __init__(self, master, controller: RelayController,
                 log: Callable[[str, str], None]):
        super().__init__(master)
        self.controller = controller
        self._log = log
        self._closing = False
        self._rows = []
        self._data_q = queue.Queue()
        self._msg_q = queue.Queue()

        self.title("AIN0~AIN7 扩展接口 · ADC / GPIO / 总线 / 逻辑分析仪 / 电压表")
        self.configure(bg=BG)
        self.geometry("1060x760")
        self.minsize(980, 700)
        self._logic_result: Optional[dict] = None
        self._logic_marks: list = []
        self._cap_start = 0.0
        self._volt_stats: list[dict] = []
        self._volt_auto = False
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(200, self._poll)

    # ---------------- 构建 ----------------

    def _build(self):
        head = tk.Canvas(self, height=64, bg=BG, highlightthickness=0)
        head.pack(fill="x")
        head.create_rectangle(0, 0, 1060, 64, fill="#080E19", outline="")
        head.create_line(0, 63, 1060, 63, fill="#12233A")
        head.create_text(22, 18, anchor="nw", text="AIN0 ~ AIN7 扩展接口",
                         fill=TEXT, font=(FONT, 16, "bold"))
        head.create_text(24, 42, anchor="nw",
                         text="PA0~PA7 · 12 位 ADC · 数字 IO · SPI1 主/从 · 软件 I2C 主/从 · "
                              "USART2 · 8 通道逻辑分析仪 · 电压表",
                         fill=MUTED, font=(FONT, 8))

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Ain.TNotebook", background=BG, borderwidth=0)
        style.configure("Ain.TNotebook.Tab", background="#0C1626", foreground=MUTED,
                        padding=(14, 6), font=(FONT, 9, "bold"), borderwidth=0)
        style.map("Ain.TNotebook.Tab",
                  background=[("selected", "#12283C")],
                  foreground=[("selected", CYAN)])

        nb = ttk.Notebook(self, style="Ain.TNotebook")
        nb.pack(fill="both", expand=True, padx=10, pady=(8, 0))
        self.nb = nb

        tab_pins = tk.Frame(nb, bg=BG)
        tab_logic = tk.Frame(nb, bg=BG)
        tab_volt = tk.Frame(nb, bg=BG)
        tab_slave = tk.Frame(nb, bg=BG)
        tab_meter = tk.Frame(nb, bg=BG)
        nb.add(tab_pins, text="  引脚与总线  ")
        nb.add(tab_logic, text="  逻辑分析仪  ")
        nb.add(tab_volt, text="  电压表  ")
        nb.add(tab_slave, text="  从机 SPI / I2C  ")
        nb.add(tab_meter, text="  计数 / PWM / 通断  ")

        self._build_pins_tab(tab_pins)
        self._build_logic_tab(tab_logic)
        self._build_volt_tab(tab_volt)
        self._build_slave_tab(tab_slave)
        self._build_meter_tab(tab_meter)

        self.status = tk.Label(self, text="就绪", bg="#080E19", fg=AMBER,
                               font=(FONT, 8), anchor="w")
        self.status.pack(fill="x", side="bottom", padx=16, pady=4)

    def _build_pins_tab(self, body):

        pins = tk.Frame(body, bg=PANEL, highlightthickness=1,
                        highlightbackground=BORDER)
        pins.pack(fill="x")
        tk.Label(pins, text="引脚模式与实时值", bg=PANEL, fg=TEXT,
                 font=(FONT, 10, "bold")).grid(row=0, column=0, columnspan=5,
                                               sticky="w", padx=12, pady=(8, 6))

        for i in range(P.AIN_COUNT):
            self._rows.append(self._build_pin_row(pins, i, i + 1))

        buses = tk.Frame(body, bg=BG)
        buses.pack(fill="both", expand=True, pady=(10, 0))
        for idx, builder in enumerate((self._build_spi, self._build_i2c,
                                       self._build_uart)):
            panel = tk.Frame(buses, bg=PANEL, highlightthickness=1,
                             highlightbackground=BORDER)
            panel.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 6, 0))
            builder(panel)
            buses.columnconfigure(idx, weight=1)
        buses.rowconfigure(0, weight=1)

    def _build_pin_row(self, parent, index: int, row: int):
        net, pin = P.AIN_PIN_MAP[index]
        tk.Label(parent, text=f"{net}", bg=PANEL, fg=CYAN,
                 font=(MONO, 10, "bold")).grid(row=row, column=0, sticky="w",
                                               padx=(14, 2), pady=3)
        tk.Label(parent, text=pin, bg=PANEL, fg=MUTED,
                 font=(MONO, 9)).grid(row=row, column=1, sticky="w", padx=(0, 12))

        var = tk.StringVar(value="ADC")
        menu = tk.OptionMenu(parent, var, *[m[0] for m in self.MODES],
                             command=lambda label, i=index: self._set_mode(i, label))
        menu.configure(bg="#081120", fg=TEXT, activebackground="#12283C",
                       activeforeground=CYAN, relief="flat", highlightthickness=1,
                       highlightbackground=BORDER, font=(FONT, 9, "bold"),
                       width=6)
        menu["menu"].configure(bg="#0C1626", fg=TEXT, activebackground=CYAN,
                               activeforeground="#04121A", font=(FONT, 9))
        menu.grid(row=row, column=2, sticky="w", padx=(0, 12))

        value = tk.Label(parent, text="--", bg=PANEL, fg=MUTED, width=24,
                         anchor="w", font=(MONO, 9))
        value.grid(row=row, column=3, sticky="w")

        cell = tk.Frame(parent, bg=PANEL)
        cell.grid(row=row, column=4, sticky="w", padx=(6, 14), pady=2)
        b_hi = NeonButton(cell, "高", lambda i=index: self._write(i, True),
                          width=46, height=24, color=GREEN, bg=PANEL,
                          style="ghost", font_size=8)
        b_hi.pack(side="left", padx=(0, 4))
        b_lo = NeonButton(cell, "低", lambda i=index: self._write(i, False),
                          width=46, height=24, color=MAGENTA, bg=PANEL,
                          style="ghost", font_size=8)
        b_lo.pack(side="left")
        b_hi.set_enabled(False)
        b_lo.set_enabled(False)
        return {"var": var, "value": value, "hi": b_hi, "lo": b_lo, "mode": "adc"}

    def _build_spi(self, parent):
        tk.Label(parent, text="SPI1 主机", bg=PANEL, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        tk.Label(parent, text="SCK=AIN5  MISO=AIN6  MOSI=AIN7", bg=PANEL,
                 fg=DIM, font=(FONT, 7)).pack(anchor="w", padx=12)

        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(8, 2))
        self.spi_presc = tk.StringVar(value="/16")
        self._option(row, self.spi_presc,
                     ["/2", "/4", "/8", "/16", "/32", "/64", "/128", "/256"], 8)
        tk.Label(row, text=" 片选", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.spi_cs = tk.StringVar(value="AIN4")
        self._option(row, self.spi_cs,
                     ["AIN4", "AIN0", "AIN1", "AIN2", "AIN3", "无"], 7)

        self.spi_tx = self._entry(parent, "9F000000")
        NeonButton(parent, "收发", self._spi_xfer, width=90, height=28,
                   color=CYAN, bg=PANEL).pack(anchor="w", padx=12, pady=(6, 4))
        self.spi_rx = tk.Label(parent, text="接收：--", bg=PANEL, fg=GREEN,
                               font=(MONO, 9), wraplength=300, justify="left")
        self.spi_rx.pack(anchor="w", padx=12, pady=(0, 10))

    def _build_i2c(self, parent):
        tk.Label(parent, text="软件 I2C 主机", bg=PANEL, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        tk.Label(parent, text="任意两个 AIN 作 SCL/SDA（需外部上拉）", bg=PANEL,
                 fg=DIM, font=(FONT, 7)).pack(anchor="w", padx=12)

        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(row, text="SCL", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        self.i2c_scl = tk.StringVar(value="AIN0")
        self._option(row, self.i2c_scl, [f"AIN{i}" for i in range(8)], 6)
        tk.Label(row, text=" SDA", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        self.i2c_sda = tk.StringVar(value="AIN1")
        self._option(row, self.i2c_sda, [f"AIN{i}" for i in range(8)], 6)

        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(2, 2))
        tk.Label(row, text="地址", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        self.i2c_addr = self._small_entry(row, "0x50", 6)
        tk.Label(row, text=" 操作", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        self.i2c_op = tk.StringVar(value="写后读")
        self._option(row, self.i2c_op, ["写", "读", "写后读"], 6)

        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(2, 2))
        tk.Label(row, text="写", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        self.i2c_wr = self._small_entry(row, "00", 8)
        tk.Label(row, text=" 读len", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.i2c_len = self._small_entry(row, "2", 4)

        NeonButton(parent, "执行", self._i2c_xfer, width=90, height=28,
                   color=CYAN, bg=PANEL).pack(anchor="w", padx=12, pady=(6, 4))
        self.i2c_rx = tk.Label(parent, text="接收：--", bg=PANEL, fg=GREEN,
                               font=(MONO, 9), wraplength=300, justify="left")
        self.i2c_rx.pack(anchor="w", padx=12, pady=(0, 10))

    def _build_uart(self, parent):
        tk.Label(parent, text="USART2", bg=PANEL, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        tk.Label(parent, text="TX=AIN2(PA2)  RX=AIN3(PA3)  8N1", bg=PANEL,
                 fg=DIM, font=(FONT, 7)).pack(anchor="w", padx=12)

        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(row, text="波特率", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.uart_baud = self._small_entry(row, "115200", 8)

        self.uart_tx = self._entry(parent, "Hello")
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(6, 4))
        NeonButton(row, "配置", self._uart_cfg, width=62, height=26,
                   color=AMBER, bg=PANEL, style="ghost").pack(side="left", padx=(0, 4))
        NeonButton(row, "发送", self._uart_tx_send, width=62, height=26,
                   color=CYAN, bg=PANEL).pack(side="left", padx=(0, 4))
        NeonButton(row, "读取", self._uart_rx_read, width=62, height=26,
                   color=GREEN, bg=PANEL, style="ghost").pack(side="left")

        self.uart_rx = tk.Label(parent, text="接收：--", bg=PANEL, fg=GREEN,
                                font=(MONO, 9), wraplength=300, justify="left")
        self.uart_rx.pack(anchor="w", padx=12, pady=(0, 10))

    # ---------------- 逻辑分析仪页 ----------------

    LA_RATES = [("1 Hz", 1), ("10 Hz", 10), ("100 Hz", 100), ("1 kHz", 1000),
                ("10 kHz", 10000), ("50 kHz", 50000), ("100 kHz", 100000),
                ("200 kHz", 200000), ("500 kHz", 500000), ("1 MHz", 1000000)]

    LA_COLORS = (CYAN, GREEN, MAGENTA, AMBER, "#7C6BFF", "#00B3FF",
                 "#FF7A45", "#B4FF3D")

    def _build_logic_tab(self, tab):
        bar = tk.Frame(tab, bg=PANEL, highlightthickness=1,
                       highlightbackground=BORDER)
        bar.pack(fill="x")

        row = tk.Frame(bar, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(row, text="采样率", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.la_rate = tk.StringVar(value="1 kHz")
        self._option(row, self.la_rate, [n for n, _ in self.LA_RATES], 8)
        tk.Label(row, text=" 点数", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.la_len = self._small_entry(row, "1024", 6)
        tk.Label(row, text=" （16~1024）", bg=PANEL, fg=DIM,
                 font=(FONT, 7)).pack(side="left")

        row = tk.Frame(bar, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(0, 10))
        NeonButton(row, "开始采样", self._logic_capture, width=100, height=28,
                   color=CYAN, bg=PANEL).pack(side="left", padx=(0, 6))
        NeonButton(row, "停止", self._logic_stop, width=66, height=28,
                   color=MAGENTA, bg=PANEL, style="ghost").pack(side="left",
                                                                padx=(0, 6))
        NeonButton(row, "刷新", self._logic_refresh, width=66, height=28,
                   color=GREEN, bg=PANEL, style="ghost").pack(side="left")
        self.la_info = tk.Label(tab, text="提示：采样前请把待测信号接到 AIN 引脚；"
                                          "ADC 模式引脚会自动切为数字输入，采完恢复。",
                                bg=BG, fg=DIM, font=(FONT, 8), anchor="w")
        self.la_info.pack(fill="x", padx=6, pady=(6, 2))

        self.la_canvas = tk.Canvas(tab, bg="#050A12", highlightthickness=1,
                                   highlightbackground=BORDER)
        self.la_canvas.pack(fill="both", expand=True, padx=4, pady=(0, 6))
        self.la_canvas.bind("<Configure>", lambda _e: self._draw_logic())

    def _build_volt_tab(self, tab):
        bar = tk.Frame(tab, bg=PANEL, highlightthickness=1,
                       highlightbackground=BORDER)
        bar.pack(fill="x")
        row = tk.Frame(bar, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(10, 10))
        tk.Label(row, text="每脚采样次数", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.volt_samples = self._small_entry(row, "8", 4)
        tk.Label(row, text=" （1~32） ", bg=PANEL, fg=DIM,
                 font=(FONT, 7)).pack(side="left")
        NeonButton(row, "刷新", self._volt_refresh, width=66, height=28,
                   color=CYAN, bg=PANEL).pack(side="left", padx=(8, 6))
        self.volt_auto_var = tk.BooleanVar(value=False)
        chk = tk.Checkbutton(row, text="连续刷新 (1s)", variable=self.volt_auto_var,
                             command=self._volt_toggle_auto, bg=PANEL, fg=MUTED,
                             activebackground=PANEL, activeforeground=CYAN,
                             selectcolor="#081120", font=(FONT, 8),
                             highlightthickness=0, bd=0)
        chk.pack(side="left")

        self.volt_canvas = tk.Canvas(tab, bg="#050A12", highlightthickness=1,
                                     highlightbackground=BORDER)
        self.volt_canvas.pack(fill="both", expand=True, padx=4, pady=(8, 6))
        self.volt_canvas.bind("<Configure>", lambda _e: self._draw_volt())

    def _build_slave_tab(self, tab):
        wrap = tk.Frame(tab, bg=BG)
        wrap.pack(fill="both", expand=True)
        wrap.columnconfigure(0, weight=1)
        wrap.columnconfigure(1, weight=1)
        wrap.rowconfigure(0, weight=1)

        spi = tk.Frame(wrap, bg=PANEL, highlightthickness=1,
                       highlightbackground=BORDER)
        spi.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        tk.Label(spi, text="SPI1 从机", bg=PANEL, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        tk.Label(spi, text="SCK=AIN5  MISO=AIN6  MOSI=AIN7 · 软件片选", bg=PANEL,
                 fg=DIM, font=(FONT, 7)).pack(anchor="w", padx=12)

        row = tk.Frame(spi, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(row, text="CPOL", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.sl_cpol = tk.StringVar(value="0")
        self._option(row, self.sl_cpol, ["0", "1"], 3)
        tk.Label(row, text=" CPHA", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.sl_cpha = tk.StringVar(value="0")
        self._option(row, self.sl_cpha, ["0", "1"], 3)
        tk.Label(row, text=" NSS", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.sl_nss = tk.StringVar(value="AIN4")
        self._option(row, self.sl_nss,
                     ["无", "AIN0", "AIN1", "AIN2", "AIN3", "AIN4"], 6)
        self.sl_nss_active = tk.StringVar(value="低有效")
        self._option(row, self.sl_nss_active, ["低有效", "高有效"], 7)

        tk.Label(spi, text="预装发送数据（十六进制）", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(anchor="w", padx=12, pady=(8, 0))
        self.sl_tx = self._entry(spi, "A1B2C3")
        row = tk.Frame(spi, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(6, 4))
        NeonButton(row, "配置", self._slave_spi_cfg, width=62, height=26,
                   color=AMBER, bg=PANEL, style="ghost").pack(side="left", padx=(0, 4))
        NeonButton(row, "装TX", self._slave_spi_tx, width=62, height=26,
                   color=CYAN, bg=PANEL).pack(side="left", padx=(0, 4))
        NeonButton(row, "读RX", self._slave_spi_rx, width=62, height=26,
                   color=GREEN, bg=PANEL, style="ghost").pack(side="left")
        self.sl_spi_out = tk.Label(spi, text="接收：--", bg=PANEL, fg=GREEN,
                                   font=(MONO, 9), wraplength=420,
                                   justify="left")
        self.sl_spi_out.pack(anchor="w", padx=12, pady=(0, 10))

        i2c = tk.Frame(wrap, bg=PANEL, highlightthickness=1,
                       highlightbackground=BORDER)
        i2c.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        tk.Label(i2c, text="软件 I2C 从机", bg=PANEL, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        tk.Label(i2c, text="任选两个 AIN 作 SCL/SDA（需外部上拉）", bg=PANEL,
                 fg=DIM, font=(FONT, 7)).pack(anchor="w", padx=12)

        row = tk.Frame(i2c, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(row, text="SCL", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.sl_scl = tk.StringVar(value="AIN0")
        self._option(row, self.sl_scl, [f"AIN{i}" for i in range(8)], 6)
        tk.Label(row, text=" SDA", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.sl_sda = tk.StringVar(value="AIN1")
        self._option(row, self.sl_sda, [f"AIN{i}" for i in range(8)], 6)
        tk.Label(row, text=" 地址", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self.sl_addr = self._small_entry(row, "0x20", 6)

        tk.Label(i2c, text="预装发送数据（十六进制）", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(anchor="w", padx=12, pady=(8, 0))
        self.sl_i2c_tx = self._entry(i2c, "0102")
        row = tk.Frame(i2c, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(6, 4))
        NeonButton(row, "配置", self._slave_i2c_cfg, width=62, height=26,
                   color=AMBER, bg=PANEL, style="ghost").pack(side="left", padx=(0, 4))
        NeonButton(row, "装TX", self._slave_i2c_tx, width=62, height=26,
                   color=CYAN, bg=PANEL).pack(side="left", padx=(0, 4))
        NeonButton(row, "读RX", self._slave_i2c_rx, width=62, height=26,
                   color=GREEN, bg=PANEL, style="ghost").pack(side="left")
        self.sl_i2c_out = tk.Label(i2c, text="接收：--", bg=PANEL, fg=GREEN,
                                   font=(MONO, 9), wraplength=420,
                                   justify="left")
        self.sl_i2c_out.pack(anchor="w", padx=12, pady=(0, 10))

    # ---------------- 小部件 ----------------

    # ---------------- 计数 / PWM / 通断 / 寿命（v1.3） ----------------

    def _build_meter_tab(self, tab):
        names = [f"AIN{i}" for i in range(P.AIN_COUNT)]
        wrap = tk.Frame(tab, bg=BG)
        wrap.pack(fill="both", expand=True)
        for idx in range(3):
            wrap.columnconfigure(idx, weight=1)

        def panel(col, title):
            frame = tk.Frame(wrap, bg=PANEL, highlightthickness=1,
                             highlightbackground=BORDER)
            frame.grid(row=0, column=col, sticky="nsew",
                       padx=(0 if col == 0 else 6, 0))
            tk.Label(frame, text=title, bg=PANEL, fg=TEXT,
                     font=(FONT, 10, "bold")).pack(anchor="w", padx=12,
                                                  pady=(10, 6))
            return frame

        def pin_row(parent, var):
            row = tk.Frame(parent, bg=PANEL)
            row.pack(fill="x", padx=12, pady=2)
            tk.Label(row, text="引脚", bg=PANEL, fg=MUTED,
                     font=(FONT, 9)).pack(side="left")
            self._option(row, var, names, 6)
            return row

        # 频率计 / 计数器
        p1 = panel(0, "频率计 / 脉冲计数器")
        self.cnt_pin = tk.StringVar(value="AIN0")
        pin_row(p1, self.cnt_pin)
        row = tk.Frame(p1, bg=PANEL)
        row.pack(fill="x", padx=12, pady=2)
        tk.Label(row, text="模式", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self.cnt_mode = tk.StringVar(value="freq")
        self._option(row, self.cnt_mode, ("freq", "count", "stop"), 6)
        tk.Label(row, text="闸门ms", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).pack(side="left", padx=(8, 2))
        self.cnt_gate = self._small_entry(row, "1000", 6)
        row = tk.Frame(p1, bg=PANEL)
        row.pack(fill="x", padx=12, pady=6)
        NeonButton(row, "配置", self._counter_cfg, width=86, height=28,
                   color=CYAN, bg=PANEL).pack(side="left", padx=(0, 6))
        NeonButton(row, "读取", self._counter_read, width=86, height=28,
                   color=GREEN, bg=PANEL).pack(side="left")
        self.cnt_out = tk.Label(p1, text="频率模式按闸门周期更新；count 为累计边沿数",
                                bg=PANEL, fg=MUTED, font=(FONT, 8),
                                justify="left", wraplength=280)
        self.cnt_out.pack(anchor="w", padx=12, pady=(0, 10))

        # 软件 PWM
        p2 = panel(1, "软件 PWM / 方波")
        self.pwm_pin = tk.StringVar(value="AIN1")
        pin_row(p2, self.pwm_pin)
        row = tk.Frame(p2, bg=PANEL)
        row.pack(fill="x", padx=12, pady=2)
        tk.Label(row, text="频率Hz", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self.pwm_freq = self._small_entry(row, "100", 6)
        tk.Label(row, text="占空比%", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).pack(side="left", padx=(8, 2))
        self.pwm_duty = self._small_entry(row, "50", 5)
        row = tk.Frame(p2, bg=PANEL)
        row.pack(fill="x", padx=12, pady=6)
        NeonButton(row, "启动", self._pwm_start, width=86, height=28,
                   color=GREEN, bg=PANEL).pack(side="left", padx=(0, 6))
        NeonButton(row, "停止", self._pwm_stop, width=86, height=28,
                   color=MAGENTA, bg=PANEL, style="ghost").pack(side="left")
        self.pwm_out = tk.Label(p2, text="1~500Hz · 1ms 节拍 · 最多 4 路同时输出",
                                bg=PANEL, fg=MUTED, font=(FONT, 8),
                                justify="left", wraplength=280)
        self.pwm_out.pack(anchor="w", padx=12, pady=(0, 10))

        # 通断测试 + 继电器寿命
        p3 = panel(2, "通断测试 / 继电器寿命")
        self.cont_pin = tk.StringVar(value="AIN2")
        pin_row(p3, self.cont_pin)
        row = tk.Frame(p3, bg=PANEL)
        row.pack(fill="x", padx=12, pady=6)
        NeonButton(row, "通断测试", self._cont_test, width=96, height=28,
                   color=AMBER, bg=PANEL).pack(side="left")
        self.cont_out = tk.Label(p3, text="内部上拉粗测：对地导通判为 closed",
                                 bg=PANEL, fg=MUTED, font=(FONT, 8),
                                 justify="left", wraplength=280)
        self.cont_out.pack(anchor="w", padx=12, pady=(0, 8))
        tk.Frame(p3, bg=BORDER, height=1).pack(fill="x", padx=12, pady=4)
        row = tk.Frame(p3, bg=PANEL)
        row.pack(fill="x", padx=12, pady=4)
        NeonButton(row, "刷新寿命统计", self._stats_refresh, width=120,
                   height=28, color=CYAN, bg=PANEL,
                   style="ghost").pack(side="left")
        self.stats_out = tk.Label(p3, text="吸合次数：设备本次上电 / 上位机累计",
                                  bg=PANEL, fg=MUTED, font=(MONO, 8),
                                  justify="left")
        self.stats_out.pack(anchor="w", padx=12, pady=(0, 10))

    def _counter_cfg(self):
        pin = self._pick_pin(self.cnt_pin.get())
        mode = self.cnt_mode.get()
        try:
            gate = int(self.cnt_gate.get())
        except ValueError:
            self.status.configure(text="闸门时间格式错误", fg=MAGENTA)
            return
        self._run(lambda: self.controller.counter_config(pin, mode, gate),
                  lambda _: self.cnt_out.configure(
                      text=f"AIN{pin} 已配置 {mode}（闸门 {gate}ms）", fg=GREEN))

    def _counter_read(self):
        pin = self._pick_pin(self.cnt_pin.get())
        self._run(lambda: self.controller.counter_read(pin),
                  lambda d: self.cnt_out.configure(
                      text=f"频率 {d['freq_hz']} Hz · 闸门计数 {d['gate_count']}"
                           f" · 累计 {d['total']}", fg=CYAN))

    def _pwm_start(self):
        pin = self._pick_pin(self.pwm_pin.get())
        try:
            freq = int(self.pwm_freq.get())
            duty = int(self.pwm_duty.get())
        except ValueError:
            self.status.configure(text="频率/占空比格式错误", fg=MAGENTA)
            return
        self._run(lambda: self.controller.pwm_config(pin, freq, duty, True),
                  lambda _: self.pwm_out.configure(
                      text=f"AIN{pin} 输出 {freq}Hz · {duty}%", fg=GREEN))

    def _pwm_stop(self):
        pin = self._pick_pin(self.pwm_pin.get())
        self._run(lambda: self.controller.pwm_config(pin, enable=False),
                  lambda _: self.pwm_out.configure(
                      text=f"AIN{pin} PWM 已停止", fg=AMBER))

    def _cont_test(self):
        pin = self._pick_pin(self.cont_pin.get())
        self._run(lambda: self.controller.continuity_test(pin),
                  lambda d: self.cont_out.configure(
                      text=f"AIN{pin}：" + ("对地导通 closed" if d["closed"]
                                            else "断开 open"),
                      fg=GREEN if d["closed"] else MUTED))

    def _stats_refresh(self):
        def show(data):
            dev = data["device"]["counts"]
            total = data["lifetime"]["counts"]
            self.stats_out.configure(
                text="本次上电：" + "  ".join(f"CH{i + 1}={v}" for i, v in enumerate(dev))
                     + "\n历史累计：" + "  ".join(f"CH{i + 1}={v}"
                                                for i, v in enumerate(total)),
                fg=CYAN)
        self._run(self.controller.lifetime_stats, show)

    def _option(self, parent, var, values, width):
        menu = tk.OptionMenu(parent, var, *values)
        menu.configure(bg="#081120", fg=TEXT, activebackground="#12283C",
                       activeforeground=CYAN, relief="flat", highlightthickness=1,
                       highlightbackground=BORDER, font=(FONT, 8), width=width)
        menu["menu"].configure(bg="#0C1626", fg=TEXT, activebackground=CYAN,
                               activeforeground="#04121A", font=(FONT, 9))
        menu.pack(side="left")
        return menu

    def _entry(self, parent, default: str) -> tk.Entry:
        e = tk.Entry(parent, bg="#081120", fg=TEXT, insertbackground=CYAN,
                     relief="flat", highlightthickness=1,
                     highlightbackground=BORDER, highlightcolor=CYAN,
                     font=(MONO, 10))
        e.insert(0, default)
        e.pack(fill="x", padx=12, pady=(2, 0))
        return e

    def _small_entry(self, parent, default: str, width: int) -> tk.Entry:
        e = tk.Entry(parent, width=width, bg="#081120", fg=TEXT,
                     insertbackground=CYAN, relief="flat", highlightthickness=1,
                     highlightbackground=BORDER, highlightcolor=CYAN,
                     font=(MONO, 9), justify="center")
        e.insert(0, default)
        e.pack(side="left")
        return e

    # ---------------- 交互 ----------------

    def _run(self, action, on_ok=None):
        def worker():
            try:
                self._msg_q.put(("ok", action(), on_ok))
            except Exception as exc:
                self._msg_q.put(("err", str(exc), None))
        threading.Thread(target=worker, daemon=True).start()

    def _set_mode(self, index: int, label: str):
        mode = dict(self.MODES)[label]
        arg = 7 if mode == "adc" else (1 if mode == "din" else 0)
        self._run(lambda: self.controller.ain_set_mode(index, mode, arg))

    def _write(self, index: int, value: bool):
        self._run(lambda: self.controller.ain_write(index, value))

    @staticmethod
    def _pick_pin(text: str) -> int:
        return int(text.replace("AIN", ""))

    def _spi_xfer(self):
        presc = {"/2": 0, "/4": 1, "/8": 2, "/16": 3, "/32": 4,
                 "/64": 5, "/128": 6, "/256": 7}[self.spi_presc.get()]
        cs_text = self.spi_cs.get()
        cs = -1 if cs_text == "无" else self._pick_pin(cs_text)
        try:
            tx = bytes.fromhex(self.spi_tx.get().strip().replace(" ", ""))
        except ValueError:
            self.status.configure(text="SPI 发送数据必须是十六进制", fg=MAGENTA)
            return

        def action():
            self.controller.spi_config(presc, 0, 0, cs, 0)
            return self.controller.spi_transfer(tx)

        self._run(action, lambda rx: self.spi_rx.configure(
            text="接收：" + rx.hex(" ").upper()))

    def _i2c_xfer(self):
        scl = self._pick_pin(self.i2c_scl.get())
        sda = self._pick_pin(self.i2c_sda.get())
        op = {"写": 0, "读": 1, "写后读": 2}[self.i2c_op.get()]
        try:
            addr = int(self.i2c_addr.get(), 0)
            wr = bytes.fromhex(self.i2c_wr.get().strip().replace(" ", ""))
            rd_len = int(self.i2c_len.get() or "0")
        except ValueError:
            self.status.configure(text="I2C 参数格式错误", fg=MAGENTA)
            return

        def action():
            self.controller.i2c_config(scl, sda, 100)
            return self.controller.i2c_transfer(addr, op, wr, rd_len)

        self._run(action, lambda rx: self.i2c_rx.configure(
            text="接收：" + (rx.hex(" ").upper() if rx else "（无）")))

    def _uart_cfg(self):
        try:
            baud = int(self.uart_baud.get())
        except ValueError:
            self.status.configure(text="波特率格式错误", fg=MAGENTA)
            return
        self._run(lambda: self.controller.uart_config(baud))

    def _uart_tx_send(self):
        data = self.uart_tx.get().encode("utf-8")
        if not data:
            return
        self._run(lambda: self.controller.uart_tx(data))

    def _uart_rx_read(self):
        self._run(lambda: self.controller.uart_rx(P.MAX_DATA),
                  lambda rx: self.uart_rx.configure(
                      text="接收：" + (rx.decode("utf-8", "replace")
                                      if rx else "（无）")))

    # ---------------- 逻辑分析仪交互 ----------------

    def _la_rate_hz(self) -> int:
        return dict(self.LA_RATES)[self.la_rate.get()]

    def _logic_capture(self):
        try:
            rate = self._la_rate_hz()
            length = int(self.la_len.get())
        except ValueError:
            self.status.configure(text="采样率/点数格式错误", fg=MAGENTA)
            return
        self.la_info.configure(text="采样中，请稍候…", fg=AMBER)
        self._cap_start = time.time()
        self._run(lambda: self.controller.logic_capture(rate, length),
                  self._on_logic_result)

    def _on_logic_result(self, result):
        self._logic_result = result
        # 采样窗口内的通道动作/协议事件 -> 波形上的竖直打标线
        end = time.time()
        rate = max(result["rate_hz"], 1)
        self._logic_marks = []
        for t, _lv, msg in list(self.controller.events):
            if self._cap_start <= t <= end:
                idx = (t - self._cap_start) * rate
                if 0 <= idx < max(result["count"], 1):
                    self._logic_marks.append((idx, msg))
        self._logic_marks = self._logic_marks[-24:]
        self._draw_logic()
        dur = result["count"] * 1000.0 / max(result["rate_hz"], 1)
        mark_text = f" · {len(self._logic_marks)} 个事件标记" if self._logic_marks else ""
        self.la_info.configure(
            text=f"已采样 {result['count']} 点 @ {result['rate_hz']} Hz"
                 f"（时窗 {dur:.3f} ms）{mark_text}", fg=GREEN)

    def _logic_refresh(self):
        if not self._logic_result:
            self.status.configure(text="还没有采样数据", fg=AMBER)
            return
        self._draw_logic()
        edges = [sum(1 for i in range(1, len(ch)) if ch[i] and not ch[i - 1])
                 for ch in self._logic_result["channels"]]
        text = "上升沿计数：" + "  ".join(f"AIN{i}={e}" for i, e in enumerate(edges))
        if self._logic_marks:
            brief = "；".join(f"[{k + 1}]{msg}" for k, (_i, msg)
                              in enumerate(self._logic_marks[:3]))
            text += f"　事件：{brief}"
        self.la_info.configure(text=text, fg=CYAN)

    def _logic_stop(self):
        self._run(self.controller.logic_stop)

    def _draw_logic(self):
        cv = self.la_canvas
        cv.delete("all")
        w = max(cv.winfo_width(), 420)
        h = max(cv.winfo_height(), 220)

        if not self._logic_result:
            cv.create_text(w / 2, h / 2, fill=DIM, font=(FONT, 10),
                           text="点击「开始采样」采集 AIN0~AIN7 波形")
            return

        samples = self._logic_result["samples"]
        n = len(samples)
        if n == 0:
            return

        rate = max(self._logic_result["rate_hz"], 1)
        dur_ms = n * 1000.0 / rate
        left, right = 62, w - 16
        top, bottom = 28, h - 18
        row_h = (bottom - top) / P.AIN_COUNT

        cv.create_text(left, 13, anchor="w", text="0 ms", fill=DIM,
                       font=(MONO, 7))
        cv.create_text(right, 13, anchor="e", text=f"{dur_ms:.3f} ms",
                       fill=DIM, font=(MONO, 7))

        def px(idx: int) -> float:
            return left + idx * (right - left) / n

        for ch in range(P.AIN_COUNT):
            y_hi = top + ch * row_h + 5
            y_low = top + (ch + 1) * row_h - 6
            color = self.LA_COLORS[ch]
            cv.create_text(left - 8, (y_hi + y_low) / 2, anchor="e",
                           text=f"AIN{ch}", fill=color, font=(MONO, 8, "bold"))
            cv.create_line(left, y_low, right, y_low, fill="#12233A")

            values = [(samples[i] >> ch) & 1 for i in range(n)]
            i = 0
            while i < n:
                if not values[i]:
                    i += 1
                    continue
                j = i
                while j < n and values[j]:
                    j += 1
                cv.create_line(px(i), y_hi, px(j), y_hi, fill=color, width=2)
                cv.create_line(px(i), y_low, px(i), y_hi, fill=color)
                if j < n:
                    cv.create_line(px(j), y_low, px(j), y_hi, fill=color)
                i = j

        # 事件打标：与波形同一时间轴上的通道动作 / 总线事务
        for k, (idx, _msg) in enumerate(self._logic_marks):
            x = px(min(int(idx), n - 1))
            cv.create_line(x, top - 14, x, bottom, fill=AMBER, dash=(3, 3))
            cv.create_text(x + 3, top - 16, anchor="w", text=f"[{k + 1}]",
                           fill=AMBER, font=(MONO, 7, "bold"))

    # ---------------- 电压表交互 ----------------

    def _volt_refresh(self):
        try:
            samples = int(self.volt_samples.get())
        except ValueError:
            self.status.configure(text="采样次数格式错误", fg=MAGENTA)
            return
        self._run(lambda: self.controller.voltage_read(0xFF, samples),
                  self._on_volt)

    def _on_volt(self, stats):
        self._volt_stats = stats
        self._draw_volt()

    def _volt_toggle_auto(self):
        self._volt_auto = bool(self.volt_auto_var.get())
        if self._volt_auto and not getattr(self, "_volt_chain", False):
            self._volt_chain = True
            self._volt_tick()

    def _volt_tick(self):
        if self._closing:
            return
        if not self._volt_auto:
            self._volt_chain = False
            return
        self._volt_refresh()
        self.after(1000, self._volt_tick)

    def _draw_volt(self):
        cv = self.volt_canvas
        cv.delete("all")
        w = max(cv.winfo_width(), 520)
        h = max(cv.winfo_height(), 260)

        if not self._volt_stats:
            cv.create_text(w / 2, h / 2, fill=DIM, font=(FONT, 10),
                           text="点击「刷新」读取 AIN0~AIN7 电压统计")
            return

        scale_max = 3300
        for s in self._volt_stats:
            scale_max = max(scale_max, s["max_mv"])

        cv.create_text(66, 16, anchor="w", text="通道", fill=DIM, font=(MONO, 8))
        cv.create_text(160, 16, anchor="w", text="平均", fill=DIM, font=(MONO, 8))
        cv.create_text(250, 16, anchor="w", text="最小", fill=DIM, font=(MONO, 8))
        cv.create_text(330, 16, anchor="w", text="最大", fill=DIM, font=(MONO, 8))
        cv.create_text(410, 16, anchor="w", text="纹波", fill=DIM, font=(MONO, 8))
        cv.create_line(56, 26, w - 16, 26, fill="#12233A")

        bar_x = 470
        bar_w = max(80, w - bar_x - 24)
        row_h = (h - 44) / P.AIN_COUNT

        for s in self._volt_stats:
            i = s["index"]
            y = 32 + i * row_h
            color = self.LA_COLORS[i]
            text_y = y + row_h / 2 - 3
            cv.create_text(66, text_y, anchor="w", text=f"AIN{i}", fill=color,
                           font=(MONO, 9, "bold"))
            cv.create_text(160, text_y, anchor="w",
                           text=f"{s['avg_mv']} mV", fill=TEXT, font=(MONO, 9))
            cv.create_text(250, text_y, anchor="w",
                           text=f"{s['min_mv']}", fill=MUTED, font=(MONO, 9))
            cv.create_text(330, text_y, anchor="w",
                           text=f"{s['max_mv']}", fill=MUTED, font=(MONO, 9))
            cv.create_text(410, text_y, anchor="w",
                           text=f"{s['ripple_mv']}", fill=AMBER, font=(MONO, 9))

            bar_h = max(8.0, row_h - 12)
            cv.create_rectangle(bar_x, text_y - bar_h / 2,
                                bar_x + bar_w, text_y + bar_h / 2,
                                outline="#12233A")
            frac = min(1.0, s["avg_mv"] / scale_max)
            if frac > 0:
                cv.create_rectangle(bar_x, text_y - bar_h / 2,
                                    bar_x + bar_w * frac,
                                    text_y + bar_h / 2,
                                    fill=color, outline="")

    # ---------------- 从机交互 ----------------

    def _slave_spi_cfg(self):
        nss = self.sl_nss.get()
        nss_pin = -1 if nss == "无" else self._pick_pin(nss)
        active = 0 if self.sl_nss_active.get() == "低有效" else 1
        cpol = int(self.sl_cpol.get())
        cpha = int(self.sl_cpha.get())
        self._run(lambda: self.controller.spi_slave_config(
            cpol, cpha, nss_pin, active))

    def _slave_spi_tx(self):
        try:
            tx = bytes.fromhex(self.sl_tx.get().strip().replace(" ", ""))
        except ValueError:
            self.status.configure(text="SPI 从机数据必须是十六进制", fg=MAGENTA)
            return
        if not tx:
            self.status.configure(text="SPI 从机数据不能为空", fg=MAGENTA)
            return
        self._run(lambda: self.controller.spi_slave_load_tx(tx),
                  lambda _r: self.sl_spi_out.configure(
                      text=f"已预装 {len(tx)} 字节，等待主机读取"))

    def _slave_spi_rx(self):
        self._run(lambda: (self.controller.spi_slave_read_rx(),
                           self.controller.spi_slave_status()),
                  lambda r: self.sl_spi_out.configure(
                      text="接收：" + (r[0].hex(" ").upper() if r[0] else "（空）")
                           + f"\n状态：帧={r[1]['frames']} 溢出="
                             f"{'是' if r[1]['overflow'] else '否'}"))

    def _slave_i2c_cfg(self):
        scl = self._pick_pin(self.sl_scl.get())
        sda = self._pick_pin(self.sl_sda.get())
        try:
            addr = int(self.sl_addr.get(), 0)
        except ValueError:
            self.status.configure(text="I2C 从机地址格式错误", fg=MAGENTA)
            return
        self._run(lambda: self.controller.i2c_slave_config(scl, sda, addr))

    def _slave_i2c_tx(self):
        try:
            tx = bytes.fromhex(self.sl_i2c_tx.get().strip().replace(" ", ""))
        except ValueError:
            self.status.configure(text="I2C 从机数据必须是十六进制", fg=MAGENTA)
            return
        if not tx:
            self.status.configure(text="I2C 从机数据不能为空", fg=MAGENTA)
            return
        self._run(lambda: self.controller.i2c_slave_load_tx(tx),
                  lambda _r: self.sl_i2c_out.configure(
                      text=f"已预装 {len(tx)} 字节，等待主机读取"))

    def _slave_i2c_rx(self):
        self._run(lambda: (self.controller.i2c_slave_read_rx(),
                           self.controller.i2c_slave_status()),
                  lambda r: self.sl_i2c_out.configure(
                      text="接收：" + (r[0].hex(" ").upper() if r[0] else "（空）")
                           + f"\n状态：{r[1]['state']} 帧={r[1]['frames']}"))

    # ---------------- 轮询 ----------------

    def _poll(self):
        try:
            if self._closing or not self.winfo_exists():
                return
        except tk.TclError:
            return

        # 主线程消费工作线程结果
        try:
            while True:
                kind, payload, callback = self._msg_q.get_nowait()
                if kind == "ok":
                    if callback:
                        callback(payload)
                    self.status.configure(text="完成", fg=GREEN)
                else:
                    self._log("error", f"AIN: {payload}")
                    self.status.configure(text=f"失败：{payload}", fg=MAGENTA)
        except queue.Empty:
            pass

        try:
            while True:
                self._apply(self._data_q.get_nowait())
        except queue.Empty:
            pass

        def worker():
            try:
                self._data_q.put(self.controller.ain_read_all())
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()
        self.after(700, self._poll)

    def _apply(self, pins):
        if self._closing:
            return
        for i, pin in enumerate(pins):
            row = self._rows[i]
            row["mode"] = pin.mode
            if pin.mode == "adc":
                row["var"].set("ADC")
                row["value"].configure(
                    text=f"{pin.mv} mV  ({pin.raw})", fg=CYAN)
                row["hi"].set_enabled(False)
                row["lo"].set_enabled(False)
            elif pin.mode == "din":
                row["var"].set("DIN")
                row["value"].configure(
                    text="高电平 HIGH" if pin.level else "低电平 LOW",
                    fg=GREEN if pin.level else MUTED)
                row["hi"].set_enabled(False)
                row["lo"].set_enabled(False)
            elif pin.mode == "dout":
                row["var"].set("DOUT")
                row["value"].configure(
                    text="输出高" if pin.level else "输出低",
                    fg=GREEN if pin.level else MAGENTA)
                row["hi"].set_enabled(True)
                row["lo"].set_enabled(True)
            else:
                names = {"spi": "SPI1", "i2c": "I2C", "uart": "UART"}
                row["var"].set(names.get(pin.mode, pin.mode.upper()))
                row["value"].configure(text="总线占用", fg=AMBER)
                row["hi"].set_enabled(False)
                row["lo"].set_enabled(False)

    def _close(self):
        self._closing = True
        self.destroy()


class SequenceWindow(tk.Toplevel):
    """JSON 测试序列：加载 -> 运行/停止 -> 导出 HTML 报告与波形 CSV。"""

    def __init__(self, master, controller: RelayController,
                 log: Callable[[str, str], None]):
        super().__init__(master)
        self.controller = controller
        self._log = log
        self._runner = None
        self._result: Optional[dict] = None
        self._q = queue.Queue()
        self._closing = False

        self.title("测试序列 · 可复现实验")
        self.configure(bg=BG)
        self.geometry("880x660")
        self.minsize(760, 560)

        examples = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "examples")

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=14, pady=(12, 4))
        tk.Label(head, text="测试序列", bg=BG, fg=TEXT,
                 font=(FONT, 15, "bold")).pack(anchor="w")
        tk.Label(head, text="JSON 描述「通断 → 采集 → 协议 → 断言」，支持循环嵌套；"
                            "运行后可导出带波形与事件打标的 HTML 报告",
                 bg=BG, fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(2, 0))

        row = tk.Frame(self, bg=BG)
        row.pack(fill="x", padx=14, pady=6)
        self.path = tk.Entry(row, bg="#081120", fg=TEXT, relief="flat",
                             insertbackground=CYAN, font=(MONO, 9))
        self.path.pack(side="left", fill="x", expand=True, ipady=4)
        self.path.insert(0, os.path.join(examples, "basic_cycle.json"))
        NeonButton(row, "浏览", self._browse, width=70, height=28,
                   color=CYAN, bg=BG, style="ghost").pack(side="left", padx=(6, 0))

        row = tk.Frame(self, bg=BG)
        row.pack(fill="x", padx=14, pady=(0, 6))
        self.btn_run = NeonButton(row, "运行", self._start, width=88, height=30,
                                  color=GREEN, bg=BG)
        self.btn_run.pack(side="left")
        NeonButton(row, "停止", self._stop, width=88, height=30,
                   color=MAGENTA, bg=BG, style="ghost").pack(side="left", padx=6)
        NeonButton(row, "导出 HTML 报告", self._export_html, width=130, height=30,
                   color=CYAN, bg=BG).pack(side="left", padx=6)
        NeonButton(row, "导出波形 CSV", self._export_csv, width=130, height=30,
                   color=MUTED, bg=BG, style="ghost").pack(side="left")

        self.status = tk.Label(self, text="就绪", bg=BG, fg=AMBER,
                               font=(FONT, 9), anchor="w")
        self.status.pack(fill="x", padx=14, pady=(0, 4))

        self.text = tk.Text(self, bg="#060C15", fg=MUTED, relief="flat",
                            wrap="none", font=(MONO, 8), insertbackground=CYAN,
                            padx=8, pady=6)
        self.text.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.text.tag_configure("ok", foreground=GREEN)
        self.text.tag_configure("bad", foreground=MAGENTA)
        self.text.configure(state="disabled")

        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(150, self._poll)

    # ---------------- 交互 ----------------

    def _append(self, line: str, tag: str = ""):
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n", tag)
        self.text.see("end")
        self.text.configure(state="disabled")

    def _browse(self):
        path = filedialog.askopenfilename(
            title="选择序列 JSON", filetypes=[("测试序列", "*.json")])
        if path:
            self.path.delete(0, "end")
            self.path.insert(0, path)

    def _start(self):
        if self._runner is not None:
            self.status.configure(text="已有序列在运行", fg=AMBER)
            return
        from .sequence import SequenceRunner, load_sequence
        try:
            sequence = load_sequence(self.path.get().strip())
        except Exception as exc:
            self.status.configure(text=f"序列加载失败：{exc}", fg=MAGENTA)
            return

        self._result = None
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self._append(f"序列：{sequence.get('name', '未命名')}（{len(sequence.get('steps', []))} 步）")
        self._runner = SequenceRunner(self.controller)
        self.status.configure(text="运行中…", fg=AMBER)

        def work():
            try:
                result = self._runner.run(
                    sequence, progress_cb=lambda rec: self._q.put(("step", rec)))
                self._q.put(("done", result))
            except Exception as exc:
                self._q.put(("fail", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _stop(self):
        if self._runner is not None:
            self._runner.stop()
            self.status.configure(text="正在停止…", fg=AMBER)

    def _poll(self):
        if self._closing:
            return
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "step":
                    mark = "✓" if payload.get("ok") else "✗"
                    self._append(
                        f"{mark} #{payload.get('index')} {payload.get('type')}"
                        f" {payload.get('error', '')}",
                        "ok" if payload.get("ok") else "bad")
                elif kind == "done":
                    self._result = payload
                    self._runner = None
                    ok = payload.get("ok")
                    self.status.configure(
                        text=f"{'通过' if ok else '失败'} · 耗时 "
                             f"{payload.get('duration_s', 0):.2f}s · "
                             f"{payload.get('error', '')}",
                        fg=GREEN if ok else MAGENTA)
                    self._append(f"== 序列结束：{'通过' if ok else '失败'} ==",
                                 "ok" if ok else "bad")
                else:
                    self._runner = None
                    self.status.configure(text=f"执行异常：{payload}", fg=MAGENTA)
        except queue.Empty:
            pass
        self.after(150, self._poll)

    def _export_html(self):
        if not self._result:
            self.status.configure(text="还没有可导出的序列结果", fg=AMBER)
            return
        from .report import save_html, sequence_html
        path = filedialog.asksaveasfilename(
            title="保存 HTML 报告", defaultextension=".html",
            initialfile="sequence_report.html",
            filetypes=[("HTML 报告", "*.html")])
        if not path:
            return
        try:
            dev = self.controller.info().as_dict()
        except Exception:
            dev = None
        events = [(t, msg) for t, _lv, msg in list(self.controller.events)]
        save_html(path, sequence_html(self._result, dev, events))
        self.status.configure(text=f"报告已保存：{path}", fg=GREEN)

    def _export_csv(self):
        if not self._result:
            self.status.configure(text="还没有可导出的序列结果", fg=AMBER)
            return
        from .report import export_csv
        caps = {name: cap for name, cap in (self._result.get("captures") or {}).items()
                if isinstance(cap, dict) and "samples" in cap}
        if not caps:
            self.status.configure(text="本次序列没有逻辑采集数据", fg=AMBER)
            return
        directory = filedialog.askdirectory(title="选择 CSV 保存目录")
        if not directory:
            return
        for name, cap in caps.items():
            export_csv(cap, os.path.join(directory, f"{name}.csv"))
        self.status.configure(text=f"已导出 {len(caps)} 个 CSV 到 {directory}", fg=GREEN)

    def _close(self):
        self._closing = True
        if self._runner is not None:
            self._runner.stop()
        self.destroy()


class LifeTestWindow(tk.Toplevel):
    """触点寿命测试：循环吸合/断开，IEC 61810-2 判据，可导出报告。"""

    def __init__(self, master, controller: RelayController,
                 log: Callable[[str, str], None]):
        super().__init__(master)
        self.controller = controller
        self._log = log
        self._runner = None
        self._result: Optional[dict] = None
        self._q = queue.Queue()
        self._closing = False

        self.title("触点寿命测试 · IEC 61810-2")
        self.configure(bg=BG)
        self.geometry("760x560")
        self.minsize(680, 500)

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=14, pady=(12, 4))
        tk.Label(head, text="触点寿命测试", bg=BG, fg=TEXT,
                 font=(FONT, 15, "bold")).pack(anchor="w")
        tk.Label(head, text="连续 2 次或累计 6 次误动作判定触点失效；"
                            "反馈引脚需接辅助触点并设为 DIN 上拉",
                 bg=BG, fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(2, 0))

        form = tk.Frame(self, bg=BG)
        form.pack(fill="x", padx=14, pady=8)
        self.vars = {}
        fields = (("channel", "通道", 1, 1, 8),
                  ("cycles", "循环次数", 100, 1, 10000000),
                  ("on_ms", "吸合 ms", 100, 1, 600000),
                  ("off_ms", "断开 ms", 100, 0, 600000),
                  ("verify_pin", "反馈 AIN", -1, -1, 7))
        for col, (key, text, default, low, high) in enumerate(fields):
            cell = tk.Frame(form, bg=BG)
            cell.grid(row=0, column=col, padx=(0, 10), sticky="w")
            tk.Label(cell, text=text, bg=BG, fg=MUTED,
                     font=(FONT, 8)).pack(anchor="w")
            var = tk.StringVar(value=str(default))
            self.vars[key] = var
            tk.Spinbox(cell, from_=low, to=high, textvariable=var, width=10,
                       bg="#081120", fg=TEXT, buttonbackground="#0C1626",
                       insertbackground=CYAN, relief="flat",
                       highlightthickness=1, highlightbackground=BORDER,
                       font=(MONO, 9)).pack()

        row = tk.Frame(self, bg=BG)
        row.pack(fill="x", padx=14, pady=(2, 4))
        self.btn_start = NeonButton(row, "开始测试", self._start, width=100,
                                    height=30, color=GREEN, bg=BG)
        self.btn_start.pack(side="left")
        NeonButton(row, "停止", self._stop, width=80, height=30,
                   color=MAGENTA, bg=BG, style="ghost").pack(side="left", padx=6)
        NeonButton(row, "导出 HTML 报告", self._export, width=130, height=30,
                   color=CYAN, bg=BG).pack(side="left", padx=6)

        self.status = tk.Label(self, text="就绪", bg=BG, fg=AMBER,
                               font=(FONT, 9), anchor="w")
        self.status.pack(fill="x", padx=14, pady=(0, 4))

        self.text = tk.Text(self, bg="#060C15", fg=MUTED, relief="flat",
                            wrap="none", font=(MONO, 8), insertbackground=CYAN,
                            padx=8, pady=6)
        self.text.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.text.tag_configure("ok", foreground=GREEN)
        self.text.tag_configure("bad", foreground=MAGENTA)
        self.text.configure(state="disabled")

        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(150, self._poll)

    def _append(self, line: str, tag: str = ""):
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n", tag)
        self.text.see("end")
        self.text.configure(state="disabled")

    def _value(self, key: str) -> int:
        try:
            return int(self.vars[key].get())
        except ValueError as exc:
            raise ValueError(f"{key} 必须是整数") from exc

    def _start(self):
        if self._runner is not None:
            self.status.configure(text="已有寿命测试在运行", fg=AMBER)
            return
        from .lifetest import LifeTestRunner
        try:
            runner = LifeTestRunner(
                self.controller,
                channel=self._value("channel"),
                cycles=self._value("cycles"),
                on_ms=self._value("on_ms"),
                off_ms=self._value("off_ms"),
                verify_pin=self._value("verify_pin"))
        except ValueError as exc:
            self.status.configure(text=f"参数错误：{exc}", fg=MAGENTA)
            return

        self._result = None
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self._append(f"启动：CH{runner.channel} × {runner.cycles} 次，"
                     f"吸合 {runner.on_ms}ms / 断开 {runner.off_ms}ms，"
                     f"反馈 {'AIN' + str(runner.verify_pin) if runner.verify_pin >= 0 else '未接'}")
        self._runner = runner
        self.status.configure(text="运行中…", fg=AMBER)

        def work():
            try:
                result = runner.run(progress_cb=lambda info: self._q.put(("progress", info)))
                self._q.put(("done", result))
            except Exception as exc:
                self._q.put(("fail", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _stop(self):
        if self._runner is not None:
            self._runner.stop()
            self.status.configure(text="正在停止…", fg=AMBER)

    def _poll(self):
        if self._closing:
            return
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "progress":
                    self.status.configure(
                        text=f"运行中 {payload.get('cycle')}/{payload.get('cycles')} · "
                             f"误动作 {payload.get('misses')} · "
                             f"连续 {payload.get('consecutive')}",
                        fg=AMBER)
                elif kind == "done":
                    self._result = payload
                    self._runner = None
                    ok = payload.get("ok")
                    verdict = payload.get("verdict", "")
                    self.status.configure(
                        text=f"{verdict} · 完成 {payload.get('cycles_done')} 次 · "
                             f"误动作 {payload.get('misses')} · "
                             f"{payload.get('duration_s')}s",
                        fg=GREEN if ok else MAGENTA)
                    self._append(f"== 判定 {verdict}：完成 {payload.get('cycles_done')} 次，"
                                 f"误动作 {payload.get('misses')} 次 ==",
                                 "ok" if ok else "bad")
                    self._log(f"寿命测试 {verdict}：CH{payload.get('channel')} "
                              f"完成 {payload.get('cycles_done')} 次，"
                              f"误动作 {payload.get('misses')} 次",
                              "ok" if ok else "error")
                else:
                    self._runner = None
                    self.status.configure(text=f"执行异常：{payload}", fg=MAGENTA)
        except queue.Empty:
            pass
        self.after(150, self._poll)

    def _export(self):
        if not self._result:
            self.status.configure(text="还没有可导出的寿命测试结果", fg=AMBER)
            return
        from .lifetest import lifetest_html
        from .report import save_html
        path = filedialog.asksaveasfilename(
            title="保存寿命测试报告", defaultextension=".html",
            initialfile="lifetest_report.html",
            filetypes=[("HTML 报告", "*.html")])
        if not path:
            return
        try:
            dev = self.controller.info().as_dict()
        except Exception:
            dev = None
        save_html(path, lifetest_html(self._result, dev))
        self.status.configure(text=f"报告已保存：{path}", fg=GREEN)

    def _close(self):
        self._closing = True
        if self._runner is not None:
            self._runner.stop()
        self.destroy()


class RelayApp(tk.Tk):
    def __init__(self, controller: RelayController, api_url: str = ""):
        super().__init__()
        self.controller = controller
        self.api_url = api_url
        self._snap = P.Snapshot(connected=False)
        self._pulse = 0
        self._ptick = 0
        self._log_index = 0
        self._fw_busy = False
        self._closing = False
        self._ain_win = None
        self._seq_win = None
        self._life_win = None

        self.title("AI RELAY 8CH + AIN8 · 8 路继电器控制器")
        self.configure(bg=BG)
        self.minsize(1440, 760)

        # 居中显示，避免底部被任务栏遮挡
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(1500, max(1440, sw - 40))
        height = max(780, min(900, sh - 90))
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2 - 20)
        self.geometry(f"{width}x{height}+{x}+{y}")

        self._build_header()
        self._build_body()
        self._build_footer()

        self._poller = threading.Thread(target=self._poll_loop, daemon=True)
        self._poller.start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._tick)

    # ---------------- 头部 ----------------

    def _build_header(self):
        w, h = 1500, 92
        c = tk.Canvas(self, height=h, bg=BG, highlightthickness=0)
        c.pack(fill="x", side="top")
        c.create_rectangle(0, 0, w, h, fill="#080E19", outline="")
        c.create_line(0, h - 1, w, h - 1, fill="#12233A")
        c.create_line(0, 0, w, 0, fill="#0B2A3A")

        # 标识
        c.create_polygon(44, 28, 62, 38, 62, 56, 44, 66, 26, 56, 26, 38,
                         fill="#0A2C3A", outline=CYAN, width=2)
        c.create_text(44, 47, text="8", fill=CYAN, font=(MONO, 13, "bold"))
        c.create_text(80, 30, anchor="nw", text="AI RELAY CONTROLLER",
                      fill=TEXT, font=(FONT, 19, "bold"))
        c.create_text(82, 58, anchor="nw",
                      text="8 路继电器控制 · AIN0~AIN7 ADC/GPIO/SPI/I2C/UART · USB HID 免驱",
                      fill=MUTED, font=(FONT, 9))

        self.header = c
        self.device_pill = c.create_text(
            w - 30, 36, anchor="e", text="● 离线", fill=DIM,
            font=(FONT, 10, "bold"))
        self.api_pill = c.create_text(
            w - 30, 60, anchor="e",
            text=f"● API  {self.api_url}" if self.api_url else "● API  未启动",
            fill=CYAN if self.api_url else DIM, font=(MONO, 9))

    # ---------------- 主体 ----------------

    def _build_body(self):
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=(14, 8))

        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)

        grid = tk.Frame(left, bg=BG)
        grid.pack(anchor="w")

        self.cards = []
        for i in range(len(P.PIN_MAP)):
            card = ChannelCard(grid, i + 1, self.controller, self._add_log)
            card.grid(row=i // 4, column=i % 4, padx=5, pady=5, sticky="n")
            self.cards.append(card)

        self.timeline = TimelinePanel(left, width=4 * (ChannelCard.W + 10))
        self.timeline.pack(anchor="w", padx=6, pady=(4, 0))

        right = tk.Frame(body, bg=BG, width=330)
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)
        self._build_sidebar(right)

    def _build_sidebar(self, parent):
        # 设备信息
        panel = self._panel(parent, "设备状态")
        self.lbl_conn = self._row(panel, "连接")
        self.lbl_prod = self._row(panel, "型号")
        self.lbl_fw = self._row(panel, "固件")
        self.lbl_sn = self._row(panel, "序列号")
        self.lbl_up = self._row(panel, "运行时间")

        # 全局控制
        panel = self._panel(parent, "全局控制")
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(2, 6))
        NeonButton(row, "全部导通", self._all_on, width=88, height=30,
                   color=GREEN, bg=PANEL).pack(side="left", padx=(0, 4))
        NeonButton(row, "全部断开", self._all_off, width=88, height=30,
                   color=MAGENTA, bg=PANEL).pack(side="left", padx=(0, 4))
        NeonButton(row, "停止定时", self._stop_all, width=88, height=30,
                   color=AMBER, bg=PANEL, style="ghost").pack(side="left")

        # 定时模板
        panel = self._panel(parent, "定时模板 · 应用到全部通道")
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(2, 6))
        for idx, ms in enumerate((200, 500, 1000, 2000)):
            NeonButton(row, f"{ms}ms", lambda m=ms: self._preset(m),
                       width=66, height=28, color=CYAN, bg=PANEL,
                       style="ghost").grid(row=0, column=idx, padx=2)
        self.preset_hint = tk.Label(
            panel, text="导通=断开=模板值，无限循环", bg=PANEL, fg=DIM,
            font=(FONT, 8))
        self.preset_hint.pack(anchor="w", padx=12, pady=(0, 8))

        # API
        panel = self._panel(parent, "AI 调用接口")
        self.lbl_api = tk.Label(panel, text=self.api_url or "未启动",
                                bg=PANEL, fg=CYAN, font=(MONO, 9))
        self.lbl_api.pack(anchor="w", padx=12)
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(6, 4))
        NeonButton(row, "打开文档", self._open_docs, width=94, height=27,
                   color=CYAN, bg=PANEL, style="ghost").pack(side="left",
                                                              padx=(0, 6))
        NeonButton(row, "复制地址", self._copy_api, width=94, height=27,
                   color=MUTED, bg=PANEL, style="ghost").pack(side="left")
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(0, 8))
        NeonButton(row, "AIN 扩展面板", self._open_ain, width=194, height=27,
                   color=GREEN, bg=PANEL).pack(side="left")
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(0, 8))
        NeonButton(row, "测试序列", self._open_sequence, width=194, height=27,
                   color=AMBER, bg=PANEL).pack(side="left")
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(0, 8))
        NeonButton(row, "触点寿命测试", self._open_life, width=194, height=27,
                   color=MAGENTA, bg=PANEL, style="ghost").pack(side="left")

        # 日志
        panel = self._panel(parent, "运行日志", expand=True)
        self.log_text = tk.Text(panel, bg="#060C15", fg=MUTED, relief="flat",
                                height=10, wrap="word", font=(MONO, 8),
                                insertbackground=CYAN, padx=8, pady=6)
        self.log_text.pack(fill="both", expand=True, padx=10, pady=(2, 10))
        self.log_text.tag_configure("ok", foreground=GREEN)
        self.log_text.tag_configure("warn", foreground=AMBER)
        self.log_text.tag_configure("error", foreground=MAGENTA)
        self.log_text.tag_configure("info", foreground=MUTED)
        self.log_text.configure(state="disabled")

    def _panel(self, parent, title: str, expand: bool = False) -> tk.Frame:
        outer = tk.Frame(parent, bg=PANEL, highlightthickness=1,
                         highlightbackground=BORDER)
        outer.pack(fill="both" if expand else "x", expand=expand,
                   pady=(0, 10))
        tk.Label(outer, text=title, bg=PANEL, fg=TEXT,
                 font=(FONT, 9, "bold")).pack(anchor="w", padx=12,
                                              pady=(10, 6))
        return outer

    def _row(self, parent, name: str) -> tk.Label:
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=1)
        tk.Label(row, text=name, bg=PANEL, fg=MUTED, width=8,
                 anchor="w", font=(FONT, 8)).pack(side="left")
        value = tk.Label(row, text="--", bg=PANEL, fg=TEXT,
                         anchor="w", font=(MONO, 9))
        value.pack(side="left", fill="x", expand=True)
        return value

    # ---------------- 底部 ----------------

    def _build_footer(self):
        bar = tk.Frame(self, bg="#080E19", height=84)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        tk.Frame(self, bg="#12233A", height=1).pack(fill="x", side="bottom")

        tk.Label(bar, text="固件在线升级", bg="#080E19", fg=TEXT,
                 font=(FONT, 9, "bold")).pack(side="left", padx=(18, 10))
        self.fw_path = tk.Entry(bar, width=46, bg="#081120", fg=TEXT,
                                insertbackground=CYAN, relief="flat",
                                highlightthickness=1,
                                highlightbackground=BORDER,
                                highlightcolor=CYAN, font=(MONO, 9))
        self.fw_path.pack(side="left", padx=(0, 8), pady=10)
        default_fw = os.path.join(app_dir(), "ch32x033程序", "obj", "app",
                                  "app.bin")
        self.fw_path.insert(0, default_fw)

        NeonButton(bar, "浏览", self._browse_fw, width=60, height=28,
                   color=MUTED, bg="#080E19", style="ghost").pack(
            side="left", padx=(0, 8))
        self.btn_fw = NeonButton(bar, "开始升级", self._start_fw, width=94,
                                 height=28, color=MAGENTA, bg="#080E19")
        self.btn_fw.pack(side="left", padx=(0, 16))

        self.fw_progress = tk.Canvas(bar, width=180, height=6, bg="#0B1725",
                                     highlightthickness=0)
        self.fw_progress.pack(side="left", pady=20)
        self._fw_bar = self.fw_progress.create_rectangle(
            0, 0, 0, 6, fill=MAGENTA, outline="")
        self.fw_status = tk.Label(bar, text="就绪", bg="#080E19", fg=AMBER,
                                  font=(FONT, 8))
        self.fw_status.pack(side="left", padx=12)

        self.clock_lbl = tk.Label(bar, text="", bg="#080E19", fg=DIM,
                                  font=(MONO, 9))
        self.clock_lbl.pack(side="right", padx=18)

    # ---------------- 行为 ----------------

    def _add_log(self, level: str, text: str):
        ts = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"{ts}  {text}\n", level)
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 300:
            self.log_text.delete("1.0", f"{lines - 300}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _all_on(self):
        self._run(self.controller.all_on)

    def _all_off(self):
        self._run(self.controller.all_off)

    def _stop_all(self):
        self._run(lambda: self.controller.stop_cycle(0))

    def _open_ain(self):
        if self._ain_win is not None and self._ain_win.winfo_exists():
            self._ain_win.lift()
            self._ain_win.focus_set()
            return
        self._ain_win = AinWindow(self, self.controller, self._add_log)

    def _open_sequence(self):
        if self._seq_win is not None and self._seq_win.winfo_exists():
            self._seq_win.lift()
            self._seq_win.focus_set()
            return
        self._seq_win = SequenceWindow(self, self.controller, self._add_log)

    def _open_life(self):
        if self._life_win is not None and self._life_win.winfo_exists():
            self._life_win.lift()
            self._life_win.focus_set()
            return
        self._life_win = LifeTestWindow(self, self.controller, self._add_log)

    def _preset(self, ms: int):
        def action():
            for ch in range(1, P.CHANNELS + 1):
                self.controller.set_cycle(ch, ms, ms, 0, True)
        self._run(action)

    def _run(self, action):
        def worker():
            try:
                action()
            except Exception as exc:
                self.controller.log(f"{exc}", "error")
        threading.Thread(target=worker, daemon=True).start()

    def _open_docs(self):
        if self.api_url:
            webbrowser.open(self.api_url.rstrip("/") + "/docs")

    def _copy_api(self):
        if self.api_url:
            self.clipboard_clear()
            self.clipboard_append(self.api_url)
            self.controller.log("API 地址已复制到剪贴板")

    def _browse_fw(self):
        path = filedialog.askopenfilename(
            title="选择固件",
            filetypes=[("固件", "*.bin"), ("所有文件", "*.*")])
        if path:
            self.fw_path.delete(0, "end")
            self.fw_path.insert(0, path)

    def _start_fw(self):
        if self._fw_busy:
            return
        path = self.fw_path.get().strip()
        if not os.path.isfile(path):
            messagebox.showerror("固件升级", f"文件不存在：\n{path}")
            return
        if not messagebox.askyesno(
                "固件升级",
                "升级过程中设备会重启，请勿断电。\n\n继续升级？"):
            return

        self._fw_busy = True
        self.btn_fw.set_enabled(False)
        self.fw_status.configure(text="升级中…")

        def progress(done, total):
            frac = 0 if total == 0 else done / total
            self.after(0, lambda: self.fw_progress.coords(
                self._fw_bar, 0, 0, 180 * frac, 6))

        def worker():
            try:
                result = self.controller.update_firmware(path, progress)
                self.after(0, lambda: self.fw_status.configure(
                    text=f"完成 · {result.get('firmware', '')}", fg=GREEN))
            except Exception as exc:
                self.after(0, lambda: self.fw_status.configure(
                    text=f"失败：{exc}", fg=MAGENTA))
            finally:
                self._fw_busy = False
                self.after(0, lambda: self.btn_fw.set_enabled(True))
                self.after(0, lambda: self.fw_progress.coords(
                    self._fw_bar, 0, 0, 0, 6))

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- 轮询与刷新 ----------------

    def _poll_loop(self):
        while not self._closing:
            try:
                self._snap = self.controller.snapshot()
            except Exception:
                pass
            time.sleep(0.5)

    def _tick(self):
        if self._closing:
            return
        self._pulse += 1
        snap = self._snap

        if snap.connected and snap.mode == "app":
            self.header.itemconfigure(
                self.device_pill,
                text=f"● 已连接 · {snap.product or P.DEVICE_NAME}",
                fill=GREEN)
        elif snap.connected:
            self.header.itemconfigure(self.device_pill,
                                      text="● BOOT 模式", fill=AMBER)
        else:
            self.header.itemconfigure(self.device_pill, text="● 离线",
                                      fill=MAGENTA)

        self.lbl_conn.configure(
            text="在线" if snap.connected else (snap.error or "离线"),
            fg=GREEN if snap.connected else MAGENTA)
        self.lbl_prod.configure(text=snap.product or "--")
        self.lbl_sn.configure(text=snap.serial or "--")
        if snap.info:
            self.lbl_fw.configure(text=snap.info.firmware)
            secs = snap.info.uptime_s
            self.lbl_up.configure(
                text=f"{secs // 3600}h {(secs % 3600) // 60}m {secs % 60}s")
        else:
            self.lbl_fw.configure(text="--")
            self.lbl_up.configure(text="--")

        online = snap.connected and snap.mode == "app"
        for i, card in enumerate(self.cards):
            info = (snap.channels[i] if i < len(snap.channels)
                    else P.ChannelInfo(i + 1))
            card.update_info(info, online, self._pulse)

        self._ptick += 1
        if self._ptick % 2 == 0:
            self.timeline.push(snap)
            self.timeline.redraw(snap)

        # 日志增量
        events = list(self.controller.events)
        if len(events) < self._log_index:
            self._log_index = 0
        for _, level, text in events[self._log_index:]:
            self._add_log(level, text)
        self._log_index = len(events)

        self.clock_lbl.configure(text=time.strftime("%Y-%m-%d  %H:%M:%S"))
        self.after(150, self._tick)

    def _on_close(self):
        self._closing = True
        self.destroy()


def run(controller: Optional[RelayController] = None, api_url: str = "") -> None:
    controller = controller or RelayController()
    app = RelayApp(controller, api_url)
    app.mainloop()
