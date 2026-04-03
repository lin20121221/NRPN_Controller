import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import json
import os
import time
import sys
import ctypes
import ctypes.wintypes

# =================================================================
# TOOLTIP 提示类
# =================================================================
class Tooltip:
    """鼠标悬停提示工具类"""
    def __init__(self, widget, text, delay=600):
        self.widget = widget
        self.text = text
        self.delay = delay
        self.tip_window = None
        self._after_id = None
        widget.bind("<Enter>", self._on_enter)
        widget.bind("<Leave>", self._on_leave)
        widget.bind("<ButtonPress>", self._on_leave)

    def _on_enter(self, event=None):
        self._cancel()
        self._after_id = self.widget.after(self.delay, self._show)

    def _on_leave(self, event=None):
        self._cancel()
        self._hide()

    def _cancel(self):
        if self._after_id:
            self.widget.after_cancel(self._after_id)
            self._after_id = None

    def _show(self):
        if self.tip_window or not self.text:
            return
        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip_window = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tw.attributes("-topmost", True)
        label = tk.Label(tw, text=self.text, justify="left",
                         background="#ffffe0", foreground="#222222",
                         relief="solid", borderwidth=1,
                         font=("Segoe UI", 8), padx=6, pady=4,
                         wraplength=260)
        label.pack()

    def _hide(self):
        if self.tip_window:
            self.tip_window.destroy()
            self.tip_window = None


# =================================================================
# WINDOWS MIDI API 底层驱动
# =================================================================
WINMM = ctypes.windll.winmm
NOTE_OFF = 0x80
NOTE_ON = 0x90
CONTROL_CHANGE = 0xB0
PROGRAM_CHANGE = 0xC0
MMSYSERR_NOERROR = 0

class MIDIOUTCAPS(ctypes.Structure):
    _fields_ = [
        ("wMid", ctypes.wintypes.WORD), ("wPid", ctypes.wintypes.WORD),
        ("vDriverVersion", ctypes.wintypes.DWORD), ("szPname", ctypes.c_char * 32),
        ("wTechnology", ctypes.wintypes.WORD), ("wVoices", ctypes.wintypes.WORD),
        ("wNotes", ctypes.wintypes.WORD), ("wChannelMask", ctypes.wintypes.WORD),
        ("dwSupport", ctypes.wintypes.DWORD)
    ]

class WindowsMidiOutput:
    def __init__(self):
        self.hmidiout = ctypes.c_void_p(None)
        self.device_id = -1
        self._opened = False
    
    def open(self, device_id):
        if self._opened: self.close()
        num_devices = WINMM.midiOutGetNumDevs()
        if device_id < -1 or device_id >= num_devices:
            raise Exception(f"Invalid device ID: {device_id}")
        
        hmidiout = ctypes.c_void_p(None)
        device_id_param = 0xFFFFFFFF if device_id == -1 else device_id
        result = WINMM.midiOutOpen(ctypes.byref(hmidiout), device_id_param, 0, 0, 0)
        if result != MMSYSERR_NOERROR:
            raise Exception(f"Failed to open MIDI device (Error {result})")
        
        self.hmidiout = hmidiout
        self.device_id = device_id
        self._opened = True
        return True
    
    def send(self, message):
        if not self._opened: return
        WINMM.midiOutShortMsg(self.hmidiout, message)
    
    def close(self):
        if self._opened:
            WINMM.midiOutClose(self.hmidiout)
            self._opened = False

    @staticmethod
    def get_output_devices():
        devices = [(-1, "MIDI Mapper (Default)")]
        for i in range(WINMM.midiOutGetNumDevs()):
            caps = MIDIOUTCAPS()
            if WINMM.midiOutGetDevCapsA(i, ctypes.byref(caps), ctypes.sizeof(caps)) == MMSYSERR_NOERROR:
                try:
                    name = caps.szPname.decode('utf-8').strip('\x00')
                except:
                    name = caps.szPname.decode('latin-1').strip('\x00')
                devices.append((i, name))
        return devices

# =================================================================
# MODERN UI 应用程序
# =================================================================
class NRPNControllerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("NRPN Pro Controller")
        self.root.geometry("1150x820") 
        self.root.configure(bg="#1a1a1a")
        
        self.colors = {
            "bg": "#3a3a3a", "card": "#0a0a0a", "input": "#333333",
            "accent": "#007acc", "accent2": "#9b59b6", "text": "#FFFFFF",
            "text_dim": "#888888", "border": "#555555", "btn_red": "#e74c3c",
            "btn_green": "#27ae60", "active": "#ff9900", "inactive": "#555555",
            "name_bg": "#222222", "order_bg": "#223344"
        }

        self.nrpn_params = []
        for i in range(16):
            self.nrpn_params.append({
                "id": 0x3700 + i, "value": 0, "mode": "7-Bits", 
                "name": f"NRPN {i+1:02d}", "active": False, "order": i + 1
            })
        
        self.midi_out = None
        self.last_send_time = {i: 0 for i in range(16)}
        self.midi_devices = []

        # 变量
        self.bank_msb_var = tk.StringVar(value="0")
        self.bank_lsb_var = tk.StringVar(value="0")
        self.pc_var = tk.StringVar(value="0")
        self.octave_var = tk.StringVar(value="0") # 新增八度变量

        self.setup_styles()
        self.setup_ui()
        self.update_all_displays()
        self.update_midi_devices()

    def setup_styles(self):
        style = ttk.Style()
        style.theme_use('clam')
        style.configure("TCombobox", fieldbackground=self.colors["input"], 
                        background=self.colors["input"], foreground="white", borderwidth=0)
        style.map("TCombobox", fieldbackground=[('readonly', self.colors["input"])])

    def _bind_mousewheel(self, widget, var, min_val, max_val, callback=None, is_float=False):
        def on_scroll(event):
            try:
                val = var.get()
                current = int(float(val)) if not is_float else float(val)
            except ValueError:
                current = min_val

            delta = 1 if event.delta > 0 else -1
            new_val = current + delta

            if new_val > max_val: new_val = min_val
            if new_val < min_val: new_val = max_val

            var.set(str(new_val))
            if callback:
                callback()

        widget.bind("<MouseWheel>", on_scroll)

    def _bind_scale_shift(self, scale_widget, index, var):
        """
        为 Scale 滑块绑定精细拖动 + 滚轮控制。

        普通模式：鼠标拖动距离按比例映射到整个值域（快速大范围调整）。
        Shift 精细模式：固定每 FINE_PX 像素才走 1 步，无论值域大小，
                       14-bit(0-16383) 下同样能做到每步 +1/-1。
        滚轮：±1 步；Shift+滚轮：±1 步（同样精细，适合键盘+滚轮微调）。

        切换时机：以按下时的 Shift 状态为准，整段拖动保持同一模式，
                  避免中途切换导致数值跳变。
        """
        FINE_PX = 4   # 精细模式：每 4 像素 = 1 步（可按需调整）

        # 拖动起始状态
        _drag = {"x": None, "val": None, "fine": False,
                 "px_accum": 0.0}   # 精细模式下的像素累积

        def _clamp(v):
            lo = int(scale_widget.cget("from"))
            hi = int(scale_widget.cget("to"))
            return max(lo, min(hi, v))

        def _set(new_float_val):
            new_int = _clamp(round(new_float_val))
            self.nrpn_params[index]["value"] = new_int
            var.set(str(new_int))
            scale_widget.set(new_int)
            now = time.time()
            if now - self.last_send_time[index] > 0.04:
                self.send_single_nrpn(index)
                self.last_send_time[index] = now

        def _get_width():
            return max(scale_widget.winfo_width() - 30, 1)

        # ── 拖动事件 ────────────────────────────────────────────────
        def on_press(event):
            _drag["x"]        = event.x
            _drag["prev_x"]   = event.x
            _drag["val"]      = float(scale_widget.get())
            _drag["fine"]     = bool(event.state & 0x0001)   # 按下时锁定模式
            _drag["px_accum"] = 0.0
            return "break"

        def on_motion(event):
            if _drag["x"] is None:
                return
            dx = event.x - _drag["x"]

            if _drag["fine"]:
                # 精细模式：每 FINE_PX 像素累积满才走 1 步
                prev_x   = _drag["prev_x"]
                delta_px = event.x - prev_x
                _drag["prev_x"]    = event.x
                _drag["px_accum"] += delta_px
                steps = int(_drag["px_accum"] / FINE_PX)
                if steps != 0:
                    _drag["px_accum"] -= steps * FINE_PX
                    new_val = _clamp(self.nrpn_params[index]["value"] + steps)
                    _set(new_val)
            else:
                # 普通模式：全程比例映射
                val_range   = scale_widget.cget("to") - scale_widget.cget("from")
                step_per_px = val_range / _get_width()
                _set(_drag["val"] + dx * step_per_px)
            return "break"

        def on_release(event):
            _drag["x"]      = None
            _drag["prev_x"] = None
            self.on_scale_release(index)
            return "break"

        # ── 滚轮事件（Shift = 精细，每滚一格 ±1）───────────────────
        def on_wheel(event):
            direction = 1 if event.delta > 0 else -1
            current   = self.nrpn_params[index]["value"]
            _set(current + direction)
            self.on_scale_release(index)
            return "break"

        scale_widget.bind("<ButtonPress-1>",   on_press,   add=False)
        scale_widget.bind("<B1-Motion>",       on_motion,  add=False)
        scale_widget.bind("<ButtonRelease-1>", on_release, add=False)
        scale_widget.bind("<MouseWheel>",      on_wheel,   add=False)

    def setup_ui(self):
        self.main_container = tk.Frame(self.root, bg=self.colors["bg"])
        self.main_container.pack(fill="both", expand=True, padx=20, pady=(15, 0))

        # --- TOP PANEL ---
        top_panel = tk.Frame(self.main_container, bg=self.colors["card"], bd=0)
        top_panel.pack(fill="x", pady=(0, 5), ipady=10)
        
        tk.Frame(top_panel, bg=self.colors["accent"], width=4).pack(side="left", fill="y")
        
        midi_group = tk.Frame(top_panel, bg=self.colors["card"])
        midi_group.pack(side="left", padx=20)
        
        tk.Label(midi_group, text="MIDI OUTPUT DEVICE", font=("Segoe UI", 7, "bold"), 
                 bg=self.colors["card"], fg=self.colors["text_dim"]).pack(anchor="w")
        
        self.midi_var = tk.StringVar()
        self.midi_combo = ttk.Combobox(midi_group, textvariable=self.midi_var, width=45, state="readonly")
        self.midi_combo.pack(side="left", pady=5)
        self.midi_combo.bind('<<ComboboxSelected>>', self.on_midi_device_selected)
        Tooltip(self.midi_combo, "Select MIDI output device. Auto-connects when selected.\nStatus bar shows connection result.")

        rescan_btn = tk.Button(midi_group, text="RESCAN", font=("Segoe UI", 8), bg=self.colors["input"], fg="white",
                  relief="flat", bd=0, padx=10, command=self.update_midi_devices)
        rescan_btn.pack(side="left", padx=10)
        Tooltip(rescan_btn, "Rescan available MIDI output devices on the system.\nClick if a new device is inserted and not shown in the list.")

        chan_group = tk.Frame(top_panel, bg=self.colors["card"])
        chan_group.pack(side="right", padx=20)
        
        tk.Label(chan_group, text="CH", font=("Segoe UI", 7, "bold"), 
                 bg=self.colors["card"], fg=self.colors["text_dim"]).pack(anchor="w")
        
        self.channel_var = tk.StringVar(value="1")
        self.channel_spinbox = tk.Spinbox(chan_group, from_=1, to=16, textvariable=self.channel_var, width=4, 
                   bg=self.colors["input"], fg="white", bd=0, font=("Consolas", 12))
        self.channel_spinbox.pack(pady=5)
        self._bind_mousewheel(self.channel_spinbox, self.channel_var, 1, 16)
        Tooltip(self.channel_spinbox, "MIDI send channel (1-16).\nMouse wheel can be used to adjust quickly.\nAll NRPN, notes, Bank/PC are sent through this channel.")

        # --- MIDDLE PANEL: 16x NRPN GRID ---
        grid_frame = tk.Frame(self.main_container, bg=self.colors["bg"])
        
        for i in range(4):
            grid_frame.columnconfigure(i, weight=1, uniform="g")
            grid_frame.rowconfigure(i, weight=1, uniform="g")

        self.nrpn_widgets = []
        for i in range(16):
            r, c = divmod(i, 4)
            card = tk.Frame(grid_frame, bg=self.colors["card"], highlightbackground=self.colors["border"], highlightthickness=1)
            card.grid(row=r, column=c, padx=4, pady=4, sticky="new")
            
            card.columnconfigure(0, weight=1)
            
            head = tk.Frame(card, bg=self.colors["card"])
            head.pack(fill="x", padx=8, pady=(2, 2))
            
            order_var = tk.StringVar(value=str(i+1))
            order_spinbox = tk.Spinbox(head, from_=1, to=16, textvariable=order_var, width=2,
                                       bg=self.colors["order_bg"], fg="white", bd=0, 
                                       font=("Consolas", 9, "bold"), justify="center")
            order_spinbox.pack(side="left", padx=(0, 3))
            Tooltip(order_spinbox, "Send order (1-16).\nWhen clicking \"SEND ALL\", active NRPNs\nwill be sent in ascending order of this number.\nMouse wheel can be used to adjust.")
            
            self._bind_mousewheel(order_spinbox, order_var, 1, 16, lambda idx=i: self.on_order_change(idx))
            
            active_var = tk.BooleanVar(value=False)
            active_check = tk.Checkbutton(head, variable=active_var, bg=self.colors["card"],
                                         activebackground=self.colors["card"], 
                                         selectcolor=self.colors["active"],
                                         command=lambda idx=i: self.on_active_change(idx))
            active_check.pack(side="left", padx=(0, 3))
            Tooltip(active_check, "Activate/Deactivate this NRPN entry.\nOnly checked entries will be sent by \"SEND ALL\".")
            
            name_var = tk.StringVar(value=f"NRPN {i+1:02d}")
            name_entry = tk.Entry(head, textvariable=name_var, font=("Segoe UI", 8, "bold"),
                                 bg=self.colors["name_bg"], fg=self.colors["text"],
                                 bd=0, highlightthickness=1, highlightcolor=self.colors["border"],
                                 justify="center", relief="flat")
            name_entry.pack(side="left", fill="x", expand=True, padx=3, pady=0, ipady=1)
            name_entry.bind('<FocusOut>', lambda e, idx=i: self.on_name_change(idx))
            name_entry.bind('<Return>', lambda e, idx=i: self.on_name_change(idx))
            Tooltip(name_entry, "NRPN custom name.\nDouble-click to edit, press Enter or click elsewhere to confirm enter.")
            
            m_btn = tk.Button(head, text="7-BIT", font=("Segoe UI", 7, "bold"), bg=self.colors["input"], 
                             fg=self.colors["accent"], bd=0, cursor="hand2", width=6,
                             command=lambda idx=i: self.on_mode_change(idx))
            m_btn.pack(side="right", padx=(3, 0))
            Tooltip(m_btn, "Toggle NRPN data precision mode.\n7-Bits: value range 0-127 (standard precision)\n14-Bits: value range 0-16383 (high precision)\nCurrent value resets to 0 when switching.")

            id_var = tk.StringVar()
            id_ent = tk.Entry(card, textvariable=id_var, font=("Consolas", 9), justify="center",
                             bg=self.colors["card"], fg=self.colors["text"], bd=0, insertbackground="white")
            id_ent.pack(pady=(4, 1))
            
            id_ent.bind('<FocusOut>', lambda e, idx=i: self.on_id_change(idx))
            id_ent.bind('<Return>', lambda e, idx=i: self.on_id_change(idx))
            Tooltip(id_ent, "NRPN parameter number (hexadecimal).\nFormat example: ID: 0x3700\nPress Enter to confirm after input. MSB/LSB sent separately, range 0x0000-0x7F7F.")

            v_var = tk.StringVar(value="0")
            v_lab = tk.Label(card, textvariable=v_var, font=("Consolas", 20, "bold"),
                             bg=self.colors["card"], fg=self.colors["accent"])
            v_lab.pack(pady=(0, 0))
            Tooltip(v_lab, "Current NRPN value (read-only display).\nDrag the slider below to adjust; hold Shift while dragging for fine adjustment.")

            sc = tk.Scale(card, from_=0, to=127, orient=tk.HORIZONTAL, showvalue=0,
                         bg=self.colors["card"], highlightthickness=0, troughcolor=self.colors["input"],
                         activebackground=self.colors["accent"])
            sc.pack(fill="x", padx=12, pady=(1, 4))
            sc.bind('<ButtonRelease-1>', lambda e, idx=i: self.on_scale_release(idx))
            sc.configure(command=lambda val, idx=i, var=v_var: self.on_scale_change(val, idx, var))
            self._bind_scale_shift(sc, i, v_var)
            Tooltip(sc, "NRPN value slider.\n"
                        "• Normal drag: fast coarse adjustment\n"
                        "• Hold Shift while dragging: fine mode, 4 pixels per step\n"
                        "  (14-Bits can also step +1/-1)\n"
                        "• Mouse wheel: ±1 step per tick\n"
                        "• Send is triggered on release\n"
                        "7-Bits: 0-127; 14-Bits: 0-16383")

            self.nrpn_widgets.append({
                "card": card, "id_var": id_var, "mode_btn": m_btn, "scale": sc, 
                "v_var": v_var, "v_lab": v_lab, "active_var": active_var, 
                "name_var": name_var, "order_var": order_var, "active_check": active_check,
                "name_entry": name_entry, "order_spinbox": order_spinbox
            })

        # --- BOTTOM PANEL: KEYBOARD & CONFIG ---
        bottom_panel = tk.Frame(self.main_container, bg=self.colors["bg"])
        bottom_panel.pack(side="bottom", fill="x", pady=10)
        
        # --- KEYBOARD 区域 ---
        keyboard_container = tk.Frame(bottom_panel, bg=self.colors["card"], highlightbackground=self.colors["border"], highlightthickness=1)
        keyboard_container.pack(fill="x", padx=0)
        
        kb_main = tk.Frame(keyboard_container, bg=self.colors["card"])
        kb_main.pack(pady=10, padx=10, fill="x")

        # 左侧：八度控制 (替代原来的力度)
        oct_frame = tk.Frame(kb_main, bg=self.colors["card"])
        oct_frame.pack(side="left", padx=(0, 15))
        
        tk.Label(oct_frame, text="OCTAVE", font=("Segoe UI", 8, "bold"), 
                 bg=self.colors["card"], fg="white").pack(anchor="w")
        
        self.octave_spin = tk.Spinbox(oct_frame, from_=-3, to=3, textvariable=self.octave_var, width=4,
                                      bg=self.colors["input"], fg="white", bd=0, font=("Consolas", 12))
        self.octave_spin.pack(pady=5)
        self._bind_mousewheel(self.octave_spin, self.octave_var, -3, 3)
        Tooltip(self.octave_spin, "Keyboard octave shift (-3 to +3).\nFor example, +1 shifts all key pitches up one octave.\nMouse wheel can be used to adjust quickly.")

        # 右侧：37键键盘
        piano_frame = tk.Frame(kb_main, bg=self.colors["card"])
        piano_frame.pack(side="left", fill="both", expand=True)
        
        self.build_piano_keyboard(piano_frame)

        # --- BANK & PC 区域 ---
        prog_inner = tk.Frame(keyboard_container, bg=self.colors["card"])
        prog_inner.pack(fill="x", padx=10, pady=(5, 10))

        bank_group = tk.Frame(prog_inner, bg=self.colors["card"])
        bank_group.pack(side="left", padx=(0, 20))
        
        tk.Label(bank_group, text="BANK MSB", font=("Segoe UI", 9), bg=self.colors["card"], fg=self.colors["text"]).pack(side="left")
        self.msb_spin = tk.Spinbox(bank_group, from_=0, to=127, textvariable=self.bank_msb_var, width=3, 
                           bg=self.colors["input"], fg="white", bd=0, font=("Consolas", 9))
        self.msb_spin.pack(side="left", padx=2)
        self._bind_mousewheel(self.msb_spin, self.bank_msb_var, 0, 127, self.on_bank_change)
        Tooltip(self.msb_spin, "Bank Select MSB (CC#0), range 0-127.\nSends Bank Select message immediately when changed.\nMouse wheel can be used to adjust.")

        tk.Label(bank_group, text="LSB", font=("Segoe UI", 9), bg=self.colors["card"], fg=self.colors["text"]).pack(side="left", padx=(5,0))
        self.lsb_spin = tk.Spinbox(bank_group, from_=0, to=127, textvariable=self.bank_lsb_var, width=3, 
                           bg=self.colors["input"], fg="white", bd=0, font=("Consolas", 9))
        self.lsb_spin.pack(side="left", padx=2)
        self._bind_mousewheel(self.lsb_spin, self.bank_lsb_var, 0, 127, self.on_bank_change)
        Tooltip(self.lsb_spin, "Bank Select LSB (CC#32), range 0-127.\nUsed with MSB to select patch bank.\nSends immediately when changed. Mouse wheel can be used to adjust.")

        pc_group = tk.Frame(prog_inner, bg=self.colors["card"])
        pc_group.pack(side="left", padx=0)

        tk.Label(pc_group, text="PROGRAM", font=("Segoe UI", 9), bg=self.colors["card"], fg=self.colors["text"]).pack(side="left")
        self.pc_spin = tk.Spinbox(pc_group, from_=0, to=127, textvariable=self.pc_var, width=4, 
                           bg=self.colors["input"], fg="white", bd=0, font=("Consolas", 9))
        self.pc_spin.pack(side="left", padx=2)
        self._bind_mousewheel(self.pc_spin, self.pc_var, 0, 127, self.on_pc_change)
        Tooltip(self.pc_spin, "Program Change (patch switch), range 0-127 (corresponds to patches 1-128).\nSends PC message immediately when changed. Used with Bank MSB/LSB to select target patch.\nMouse wheel can be used to adjust.")

        self.bank_msb_var.trace_add('write', self.on_bank_change)
        self.bank_lsb_var.trace_add('write', self.on_bank_change)
        self.pc_var.trace_add('write', self.on_pc_change)

        # --- 全局操作区 ---
        ops_f = tk.Frame(bottom_panel, bg=self.colors["card"], highlightbackground=self.colors["border"], highlightthickness=1)
        ops_f.pack(fill="x", pady=(10, 0))
        
        btns = [("SEND ALL", self.send_all_nrpn, self.colors["accent"]), 
                ("SAVE", self.save_config, self.colors["input"]), 
                ("LOAD", self.load_config, self.colors["input"]), 
                ("RESET", self.reset_all, "#555555")]
        
        btn_frame = tk.Frame(ops_f, bg=self.colors["card"])
        btn_frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        btn_tooltips = {
            "SEND ALL": "Send all active (checked) NRPN parameters in send order.\nInactive entries will be skipped.",
            "SAVE":     "Save all current NRPN parameters, channel, octave, Bank/PC settings\nas a JSON configuration file for later loading.",
            "LOAD":     "Load previously saved configuration from a JSON file,\noverwriting all current parameter settings.",
            "RESET":    "Reset all NRPN parameters, channel, Bank/PC to default initial values.\nThis operation cannot be undone, use with caution."
        }
        for i, (txt, cmd, clr) in enumerate(btns):
            btn = tk.Button(btn_frame, text=txt, bg=clr, fg="white", relief="flat", 
                          font=("Segoe UI", 8, "bold"), command=cmd)
            btn.pack(side="left", fill="both", expand=True, padx=2)
            Tooltip(btn, btn_tooltips.get(txt, ""))
        
        # 最后 Pack 网格
        grid_frame.pack(fill="both", expand=True, pady=(5, 0))

        # 状态栏
        self.status_var = tk.StringVar(value="SYSTEM READY")
        self.status_bar = tk.Label(self.root, textvariable=self.status_var, bd=0, anchor="w", 
                                  bg="#000000", fg=self.colors["btn_green"], font=("Consolas", 9), padx=15, pady=3)
        self.status_bar.pack(side="bottom", fill="x")
    
    # =================================================================
    # 键盘构建与逻辑  (Canvas 版 —— 支持拖奏、黑白键精确碰撞)
    # =================================================================
    def build_piano_keyboard(self, parent):
        """
        用单个 Canvas 绘制 37 键（C2-C5）。
        碰撞检测完全在坐标层完成：黑键优先，保证拖过黑键区域时
        能正确触发黑键，而不会被下层白键拦截。
        力度：Y 轴越靠下越大（1-127）。
        """
        START_NOTE   = 48          # C2
        END_NOTE     = 84          # C5
        WW, WH       = 28, 80      # 白键宽高
        BW, BH       = 18, 50      # 黑键宽高
        BLACK_NOTES  = {1,3,6,8,10}
        WHITE_NOTES  = {0,2,4,5,7,9,11}

        # ── 计算每个音符的像素坐标 ──────────────────────────────────
        # key_info[note] = {"is_black": bool, "x1":, "y1":, "x2":, "y2":}
        key_info = {}
        white_idx = 0
        for note in range(START_NOTE, END_NOTE + 1):
            nm = note % 12
            if nm in WHITE_NOTES:
                x1 = white_idx * WW
                key_info[note] = {"is_black": False,
                                  "x1": x1,      "y1": 0,
                                  "x2": x1 + WW, "y2": WH}
                white_idx += 1
            else:
                # 黑键中心对齐在前一个白键右边缘
                cx = white_idx * WW
                key_info[note] = {"is_black": True,
                                  "x1": cx - BW//2, "y1": 0,
                                  "x2": cx + BW//2, "y2": BH}

        total_whites = white_idx
        canvas_w = total_whites * WW
        canvas_h = WH

        cv = tk.Canvas(parent, width=canvas_w, height=canvas_h,
                       bg=self.colors["card"], highlightthickness=0,
                       bd=0)
        cv.pack()
        Tooltip(cv, "Piano Keyboard (C2-C5, 37 keys)\n"
                    "• Click any key: sends Note On, releases Note Off\n"
                    "• Hold left button and drag: glide across keys\n"
                    "• Vertical position determines velocity (1-127): lower = louder\n"
                    "• Octave shift controlled by OCTAVE control on the left")

        # 颜色定义
        COL = {
            "white_n": "white",   "white_a": "#ffcc80",
            "black_n": "#111111", "black_a": "#cc7a00",
            "border_w": "#666666","border_b": "#000000",
        }

        # ── 绘制键盘（先白后黑，黑键在上层）──────────────────────────
        canvas_ids = {}   # note -> canvas item id
        # 白键
        for note, ki in key_info.items():
            if not ki["is_black"]:
                iid = cv.create_rectangle(
                    ki["x1"]+1, ki["y1"]+1, ki["x2"]-1, ki["y2"]-1,
                    fill=COL["white_n"], outline=COL["border_w"], width=1)
                canvas_ids[note] = iid
        # 黑键
        for note, ki in key_info.items():
            if ki["is_black"]:
                iid = cv.create_rectangle(
                    ki["x1"], ki["y1"], ki["x2"], ki["y2"],
                    fill=COL["black_n"], outline=COL["border_b"], width=1)
                canvas_ids[note] = iid

        # ── 碰撞检测：黑键优先 ────────────────────────────────────────
        def note_at(cx, cy):
            """返回坐标 (cx,cy) 处的音符号，黑键优先；越界返回 None"""
            # 先检查黑键
            for note, ki in key_info.items():
                if ki["is_black"] and ki["x1"] <= cx < ki["x2"] and ki["y1"] <= cy < ki["y2"]:
                    return note
            # 再检查白键
            for note, ki in key_info.items():
                if not ki["is_black"] and ki["x1"] <= cx < ki["x2"] and ki["y1"] <= cy < ki["y2"]:
                    return note
            return None

        # ── 视觉高亮 ──────────────────────────────────────────────────
        def highlight(note, active):
            ki = key_info[note]
            if ki["is_black"]:
                cv.itemconfig(canvas_ids[note],
                              fill=COL["black_a"] if active else COL["black_n"])
            else:
                cv.itemconfig(canvas_ids[note],
                              fill=COL["white_a"] if active else COL["white_n"])

        # ── MIDI 发送 ─────────────────────────────────────────────────
        def send_note_on(note, y_in_key):
            if not self.midi_out:
                return
            ki = key_info[note]
            key_h = ki["y2"] - ki["y1"]
            y_pos = max(0, min(y_in_key - ki["y1"], key_h))
            velocity = int(1 + (y_pos / key_h) * 126)
            try:
                shift = int(self.octave_var.get())
            except ValueError:
                shift = 0
            fn = note + shift * 12
            if 0 <= fn <= 127:
                chan = int(self.channel_var.get()) - 1
                self.midi_out.send((NOTE_ON + chan) | (fn << 8) | (velocity << 16))
                self.status_var.set(f"● NOTE ON: {fn}  Vel:{velocity}")

        def send_note_off(note):
            if not self.midi_out:
                return
            try:
                shift = int(self.octave_var.get())
            except ValueError:
                shift = 0
            fn = note + shift * 12
            if 0 <= fn <= 127:
                chan = int(self.channel_var.get()) - 1
                self.midi_out.send((NOTE_OFF + chan) | (fn << 8))

        # ── 拖奏状态 ──────────────────────────────────────────────────
        self._piano_active_note = None   # 当前按住的音符

        def on_press(event):
            note = note_at(event.x, event.y)
            if note is None:
                return
            self._piano_active_note = note
            highlight(note, True)
            send_note_on(note, event.y)

        def on_motion(event):
            if self._piano_active_note is None:
                return
            note = note_at(event.x, event.y)
            if note is None or note == self._piano_active_note:
                return
            # 离开旧键
            old = self._piano_active_note
            highlight(old, False)
            send_note_off(old)
            # 进入新键
            self._piano_active_note = note
            highlight(note, True)
            send_note_on(note, event.y)

        def on_release(event):
            if self._piano_active_note is None:
                return
            old = self._piano_active_note
            self._piano_active_note = None
            highlight(old, False)
            send_note_off(old)

        cv.bind("<ButtonPress-1>",   on_press)
        cv.bind("<B1-Motion>",       on_motion)
        cv.bind("<ButtonRelease-1>", on_release)

    # =================================================================
    # 核心逻辑方法
    # =================================================================
    
    def on_bank_change(self, *args):
        if not self.midi_out: return
        try:
            chan = int(self.channel_var.get()) - 1
            msb = int(self.bank_msb_var.get())
            lsb = int(self.bank_lsb_var.get())
            
            self.midi_out.send((CONTROL_CHANGE + chan) | (0 << 8) | (msb << 16))
            self.midi_out.send((CONTROL_CHANGE + chan) | (32 << 8) | (lsb << 16))
            
            self.status_var.set(f"● BANK SELECT: MSB={msb}, LSB={lsb}")
        except ValueError:
            pass

    def on_pc_change(self, *args):
        if not self.midi_out: return
        try:
            chan = int(self.channel_var.get()) - 1
            pc_val = int(self.pc_var.get())
            
            self.midi_out.send((PROGRAM_CHANGE + chan) | (pc_val << 8))
            self.status_var.set(f"● PROGRAM CHANGE: {pc_val+1}")
        except ValueError:
            pass

    def on_order_change(self, index):
        try:
            new_order = int(self.nrpn_widgets[index]["order_var"].get())
            if new_order < 1 or new_order > 16:
                self.nrpn_widgets[index]["order_var"].set(str(self.nrpn_params[index]["order"]))
                return
            old_order = self.nrpn_params[index]["order"]
            self.nrpn_params[index]["order"] = new_order
            self.status_var.set(f"● NRPN {index+1} ORDER CHANGED: {old_order} -> {new_order}")
        except ValueError:
            self.nrpn_widgets[index]["order_var"].set(str(self.nrpn_params[index]["order"]))
    
    def on_active_change(self, index):
        is_active = self.nrpn_widgets[index]["active_var"].get()
        self.nrpn_params[index]["active"] = is_active
        active_count = sum(1 for p in self.nrpn_params if p["active"])
        nrpn_name = self.nrpn_params[index]["name"]
        self.status_var.set(f"● {nrpn_name} {'ACTIVATED' if is_active else 'DEACTIVATED'} ({active_count} active)")
    
    def update_active_display(self, index):
        is_active = self.nrpn_params[index]["active"]
        self.nrpn_widgets[index]["active_var"].set(is_active)

    def update_midi_devices(self):
        try:
            self.midi_devices = WindowsMidiOutput.get_output_devices()
            names = [d[1].split('\x00')[0] for d in self.midi_devices]
            self.midi_combo['values'] = names
            if names: self.midi_combo.current(0)
            self.status_var.set("● MIDI DEVICES REFRESHED")
        except Exception as e:
            self.status_var.set(f"● ERROR: {str(e)}")

    def on_midi_device_selected(self, event=None):
        idx = self.midi_combo.current()
        if idx < 0: return
        dev_id, dev_name = self.midi_devices[idx]
        try:
            if self.midi_out: self.midi_out.close()
            self.midi_out = WindowsMidiOutput()
            self.midi_out.open(dev_id)
            self.status_var.set(f"● CONNECTED: {dev_name.split(chr(0))[0]}")
        except Exception as e:
            messagebox.showerror("MIDI Error", str(e))

    def on_name_change(self, index):
        new_name = self.nrpn_widgets[index]["name_var"].get()
        self.nrpn_params[index]["name"] = new_name
        self.status_var.set(f"● NRPN {index+1} NAME UPDATED: {new_name}")

    def on_mode_change(self, index):
        p = self.nrpn_params[index]
        p["mode"] = "14-Bits" if p["mode"] == "7-Bits" else "7-Bits"
        p["value"] = 0
        self.update_display(index)

    def on_id_change(self, index):
        try:
            raw = self.nrpn_widgets[index]["id_var"].get().replace("ID: ", "").replace("0x", "")
            self.nrpn_params[index]["id"] = int(raw, 16) & 0xFFFF
        except: pass
        self.update_display(index)

    def on_scale_change(self, val, index, var):
        v = int(float(val))
        self.nrpn_params[index]["value"] = v
        var.set(str(v))
        now = time.time()
        if now - self.last_send_time[index] > 0.04:
            self.send_single_nrpn(index)
            self.last_send_time[index] = now

    def on_scale_release(self, index):
        self.send_single_nrpn(index)

    def send_single_nrpn(self, index):
        if not self.midi_out: return
        p = self.nrpn_params[index]
        chan = int(self.channel_var.get()) - 1
        cc = CONTROL_CHANGE + chan
        
        self.midi_out.send(cc | ((99) << 8) | (((p["id"] >> 8) & 0x7F) << 16))
        self.midi_out.send(cc | ((98) << 8) | ((p["id"] & 0x7F) << 16))
        
        if p["mode"] == "14-Bits":
            self.midi_out.send(cc | ((38) << 8) | ((p["value"] & 0x7F) << 16))
            self.midi_out.send(cc | ((6) << 8) | (((p["value"] >> 7) & 0x7F) << 16))
        else:
            self.midi_out.send(cc | ((6) << 8) | ((p["value"] & 0x7F) << 16))
        
        self.status_var.set(f"● SENT {p['name']}: {p['value']}")

    def send_all_nrpn(self):
        if not self.midi_out: 
            self.status_var.set("● NO MIDI DEVICE CONNECTED")
            return
        
        active_nrpns = [(i, p) for i, p in enumerate(self.nrpn_params) if p["active"]]
        if not active_nrpns:
            self.status_var.set("● NO ACTIVE NRPN TO SEND")
            return
        
        sent_count = 0
        sent_orders = []
        
        for target_order in range(1, 17):
            for nrpn_index, nrpn_param in active_nrpns:
                if nrpn_param["order"] == target_order:
                    self.send_single_nrpn(nrpn_index)
                    time.sleep(0.005)
                    sent_count += 1
                    sent_orders.append(target_order)
        
        order_list = ", ".join(str(order) for order in sent_orders)
        self.status_var.set(f"● SENT {sent_count} ACTIVE NRPN(S) IN ORDER: {order_list}")
        self.root.after(100, lambda: self.status_var.set(f"● {sent_count} NRPN(S) SENT SUCCESSFULLY"))

    def update_display(self, index):
        p = self.nrpn_params[index]
        w = self.nrpn_widgets[index]
        is_14 = p["mode"] == "14-Bits"
        clr = self.colors["accent2"] if is_14 else self.colors["accent"]
        
        w["id_var"].set(f"ID: 0x{p['id']:04X}")
        w["v_lab"].config(fg=clr)
        w["v_var"].set(str(p["value"]))
        w["mode_btn"].config(text=p["mode"].upper(), fg=clr)
        w["scale"].config(to=(16383 if is_14 else 127), activebackground=clr)
        w["scale"].set(p["value"])
        w["name_var"].set(p["name"])
        w["order_var"].set(str(p["order"]))
        self.update_active_display(index)

    def update_all_displays(self):
        for i in range(16): 
            self.update_display(i)

    def save_config(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")]
        )
        if path:
            config_data = {
                "version": "1.7", 
                "nrpn_params": self.nrpn_params,
                "midi_channel": self.channel_var.get(),
                "octave": self.octave_var.get(), # 保存八度设置
                "bank_msb": self.bank_msb_var.get(),
                "bank_lsb": self.bank_lsb_var.get(),
                "program": self.pc_var.get()
            }
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(config_data, f, indent=2, ensure_ascii=False)
            self.status_var.set(f"● CONFIG SAVED: {os.path.basename(path)}")

    def load_config(self):
        path = filedialog.askopenfilename(
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")]
        )
        if path:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    config_data = json.load(f)
                
                if "nrpn_params" in config_data:
                    self.nrpn_params = config_data["nrpn_params"]
                    for i, param in enumerate(self.nrpn_params):
                        if "active" not in param: param["active"] = False
                        if "name" not in param: param["name"] = f"NRPN {i+1:02d}"
                        if "order" not in param: param["order"] = i + 1
                    
                    if "midi_channel" in config_data: self.channel_var.set(config_data["midi_channel"])
                    if "octave" in config_data: self.octave_var.set(config_data["octave"]) # 加载八度
                    if "bank_msb" in config_data: self.bank_msb_var.set(config_data["bank_msb"])
                    if "bank_lsb" in config_data: self.bank_lsb_var.set(config_data["bank_lsb"])
                    if "program" in config_data: self.pc_var.set(config_data["program"])
                else:
                    # 向后兼容旧版本配置
                    self.nrpn_params = config_data
                    for i, param in enumerate(self.nrpn_params):
                        if "active" not in param: param["active"] = False
                        if "name" not in param: param["name"] = f"NRPN {i+1:02d}"
                        if "order" not in param: param["order"] = i + 1
                
                self.update_all_displays()
                self.status_var.set(f"● CONFIG LOADED: {os.path.basename(path)}")
                
            except Exception as e:
                messagebox.showerror("Load Error", f"Failed to load config: {str(e)}")

    def reset_all(self):
        if messagebox.askyesno("Reset", "Reset all parameters to default?"):
            self.nrpn_params = []
            for i in range(16):
                self.nrpn_params.append({
                    "id": 0x3700 + i, "value": 0, "mode": "7-Bits", 
                    "name": f"NRPN {i+1:02d}", "active": False, "order": i + 1
                })
            
            self.update_all_displays()
            self.channel_var.set("1")
            self.octave_var.set("0") # 重置八度
            self.bank_msb_var.set("0")
            self.bank_lsb_var.set("0")
            self.pc_var.set("0")
            self.status_var.set("● ALL PARAMETERS RESET")

    def cleanup(self):
        if self.midi_out: self.midi_out.close()

if __name__ == "__main__":
    if sys.platform != 'win32':
        print("This script requires Windows.")
        sys.exit()
    root = tk.Tk()
    app = NRPNControllerApp(root)
    root.protocol("WM_DELETE_WINDOW", lambda: [app.cleanup(), root.destroy()])
    root.mainloop()
