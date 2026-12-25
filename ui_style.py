# -*- coding: utf-8 -*-
"""UI 视觉层：深海主题调色板 + 全套 ttk 样式定义 + 自绘控件辅助。

只负责"好看"，不含业务逻辑。调色板数据在 app_common.PALETTES，
本模块把调色板应用到 ttk.Style，并提供卡片/导航等构建辅助。
"""
import ctypes
import tkinter as tk

UI_FONT = "Microsoft YaHei UI"


def _colorref(hex_color):
    """#RRGGBB -> Win32 COLORREF (0x00BBGGRR)。"""
    h = str(hex_color).lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply_palette(style, win, pal):
    """把调色板应用到 ttk.Style（可在主题切换时反复调用）。靛蓝现代风格。"""
    f = (UI_FONT, 9)
    fs = (UI_FONT, 9)

    # ---- 全局默认 ----
    style.configure(".", background=pal["root"], foreground=pal["fg"],
                    font=f, borderwidth=0, focuscolor=pal["root"])

    # ---- Frame / Label ----
    style.configure("TFrame", background=pal["root"])
    style.configure("TLabel", background=pal["root"], foreground=pal["fg"])
    for name, fg, bg, font in (
            ("Dim.TLabel", pal["dim"], pal["root"], fs),
            ("Faint.TLabel", pal["faint"], pal["root"], fs),
            ("Card.TLabel", pal["fg"], pal["card"], f),
            ("CardDim.TLabel", pal["dim"], pal["card"], fs),
            ("CardFaint.TLabel", pal["faint"], pal["card"], fs),
            ("CardTitle.TLabel", pal["fg"], pal["card"], (UI_FONT, 10, "bold")),
            ("CardAccent.TLabel", pal["accent"], pal["card"], fs),
            ("CardOk.TLabel", pal["ok"], pal["card"], fs),
            ("CardDanger.TLabel", pal["danger"], pal["card"], fs),
            ("Side.TLabel", pal["fg"], pal["side"], f),
            ("SideDim.TLabel", pal["dim"], pal["side"], fs),
            ("SideFaint.TLabel", pal["faint"], pal["side"], fs),
            ("H1.TLabel", pal["fg"], pal["root"], (UI_FONT, 14, "bold")),
    ):
        style.configure(name, foreground=fg, background=bg, font=font)

    # 原生 Button.border + relief="solid" 才能画出纯色底的 1px 均匀细描边
    # （clam 下 relief="flat" 不画边框，ttkbootstrap 图片按钮会忽略自定义底色）
    _btn_layout = [
        ("Button.border", {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"})
            ]})
        ]})
    ]

    # ---- 按钮（细边框、扁平纯色、禁用态柔和） ----
    def _btn(name, bg, fg, hov, down, border, hov_border, disabled_bg=None):
        disabled_bg = disabled_bg or bg
        style.layout(name, _btn_layout)
        style.configure(name, background=bg, foreground=fg, borderwidth=1,
                        relief="solid", focusthickness=0, focuscolor=bg,
                        padding=(14, 6), font=f, anchor="center",
                        bordercolor=border, lightcolor=border, darkcolor=border)
        style.map(name,
                  background=[("disabled", disabled_bg), ("pressed", down), ("active", hov)],
                  bordercolor=[("disabled", border), ("pressed", hov_border),
                               ("active", hov_border)],
                  lightcolor=[("disabled", border), ("pressed", hov_border),
                              ("active", hov_border), ("!disabled", border)],
                  darkcolor=[("disabled", border), ("pressed", hov_border),
                             ("active", hov_border), ("!disabled", border)],
                  foreground=[("disabled", pal["faint"]), ("!disabled", fg)],
                  focuscolor=[("focus", bg)])

    _btn("Accent.TButton", pal["accent"], pal["accent_fg"],
         pal["accent_hover"], pal["accent_down"],
         pal["accent"], pal["accent_hover"], disabled_bg=pal["card2"])
    _btn("Tonal.TButton", pal["tonal"], pal["tonal_fg"],
         pal["tonal_hover"], pal["tonal_hover"],
         pal["tonal"], pal["accent"])
    _btn("Ghost.TButton", pal["card"], pal["fg"],
         pal["card2"], pal["card2"], pal["btn_border"], pal["accent"])
    _btn("SideGhost.TButton", pal["side"], pal["dim"],
         pal["card2"], pal["card2"], pal["border"], pal["btn_border"])
    _btn("Danger.TButton", pal["danger_bg"], pal["danger"],
         pal["danger_bg_hover"], pal["danger_bg_hover"],
         pal["danger_bg"], pal["danger"])

    # 小号按钮变体（继承各基础按钮的配色，只改内边距）
    for base in ("Accent.TButton", "Tonal.TButton", "Ghost.TButton",
                 "SideGhost.TButton", "Danger.TButton"):
        style.configure("Small." + base, padding=(10, 4), font=fs)

    # ---- 输入框（1px 细边框，聚焦强调色） ----
    style.configure("TEntry", fieldbackground=pal["input"], foreground=pal["fg"],
                    insertcolor=pal["fg"], bordercolor=pal["input_border"],
                    lightcolor=pal["input_border"], darkcolor=pal["input_border"],
                    borderwidth=1, relief="flat", padding=(10, 6))
    style.map("TEntry",
              bordercolor=[("focus", pal["accent"])],
              lightcolor=[("focus", pal["accent"])],
              darkcolor=[("focus", pal["accent"])],
              fieldbackground=[("disabled", pal["input"]), ("readonly", pal["input"])],
              foreground=[("disabled", pal["faint"])])

    style.configure("TCombobox", fieldbackground=pal["input"], foreground=pal["fg"],
                    background=pal["card2"], arrowcolor=pal["dim"],
                    bordercolor=pal["input_border"], lightcolor=pal["input_border"],
                    darkcolor=pal["input_border"], borderwidth=1, padding=(8, 4), arrowsize=12)
    style.map("TCombobox",
              fieldbackground=[("readonly", pal["input"]), ("focus", pal["input"]),
                               ("disabled", pal["input"])],
              background=[("active", pal["card2"]), ("readonly", pal["card2"]),
                          ("pressed", pal["card2"])],
              foreground=[("focus", pal["fg"]), ("disabled", pal["faint"])],
              arrowcolor=[("active", pal["fg"]), ("disabled", pal["faint"])],
              bordercolor=[("focus", pal["accent"])])
    # 下拉列表本身是经典 tk Listbox
    win.option_add("*TCombobox*Listbox.background", pal["card"])
    win.option_add("*TCombobox*Listbox.foreground", pal["fg"])
    win.option_add("*TCombobox*Listbox.selectBackground", pal["sel"])
    win.option_add("*TCombobox*Listbox.selectForeground", pal["sel_fg"])
    win.option_add("*TCombobox*Listbox.font", fs)
    win.option_add("*TCombobox*Listbox.relief", "flat")
    win.option_add("*TCombobox*Listbox.borderWidth", 0)

    # ---- 树状列表（行高舒展、表头与卡片同系底色、选中色柔和） ----
    style.configure("Treeview", background=pal["card"], fieldbackground=pal["card"],
                    foreground=pal["fg"], rowheight=34, font=f, borderwidth=0,
                    relief="flat")
    style.map("Treeview",
              background=[("selected", pal["sel"])],
              foreground=[("selected", pal["sel_fg"])])
    style.configure("Treeview.Heading", background=pal["card2"], foreground=pal["dim"],
                    font=(UI_FONT, 9, "bold"), relief="flat", borderwidth=0, padding=(8, 7))
    style.map("Treeview.Heading",
              background=[("active", pal["card2"])],
              foreground=[("active", pal["fg"])])

    # ---- 进度条（细条纯色） ----
    for part in ("trough", "pbar"):
        for orient in ("Horizontal", "Vertical"):
            try:
                style.element_create(f"{orient}.Progressbar.{part}", "from", "clam")
            except Exception:
                pass

    def _bar(name, color):
        style.configure(name, background=color, troughcolor=pal["card2"],
                        bordercolor=pal["card2"], lightcolor=pal["card2"],
                        darkcolor=pal["card2"], thickness=7)
        style.map(name,
                  background=[("!disabled", color)],
                  lightcolor=[("!disabled", pal["card2"])],
                  darkcolor=[("!disabled", pal["card2"])])

    _bar("Horizontal.TProgressbar", pal["accent"])
    _bar("Ok.Horizontal.TProgressbar", pal["ok"])
    _bar("Danger.Horizontal.TProgressbar", pal["danger"])

    # ---- 其他 ----
    style.configure("TSeparator", background=pal["border"])
    style.configure("TScrollbar", background=pal["btn_border"], troughcolor=pal["card"],
                    bordercolor=pal["card"], lightcolor=pal["card"], darkcolor=pal["card"],
                    arrowcolor=pal["dim"], relief="flat", arrowsize=10, gripcount=0)
    style.map("TScrollbar",
              background=[("active", pal["faint"]), ("pressed", pal["accent"])],
              arrowcolor=[("active", pal["fg"])])
    style.configure("TLabelframe", background=pal["root"], borderwidth=0)
    style.configure("TLabelframe.Label", background=pal["root"],
                    foreground=pal["dim"], font=fs)

    # ---- 胶囊单选（未选=柔和浅底，选中=靛蓝填充） ----
    style.layout("Chip.TRadiobutton", [
        ("Radiobutton.padding", {"children":
            [("Radiobutton.label", {"sticky": "nswe"})], "sticky": "nswe"})])
    style.configure("Chip.TRadiobutton", background=pal["card2"], foreground=pal["dim"],
                    font=fs, anchor="center", padding=(14, 6), borderwidth=1,
                    relief="flat", focuscolor=pal["card2"],
                    bordercolor=pal["card2"], lightcolor=pal["card2"],
                    darkcolor=pal["card2"])
    style.map("Chip.TRadiobutton",
              background=[("selected", pal["accent"]), ("active", pal["tonal_hover"])],
              foreground=[("selected", pal["accent_fg"]), ("active", pal["fg"])],
              bordercolor=[("selected", pal["accent"]), ("active", pal["accent"])])


def style_titlebar(win, dark, pal=None):
    """标题栏配色与深色模式（Win11 额外支持圆角与标题栏颜色）。失败静默，不抢焦点。"""
    if not win.winfo_exists():
        return
    try:
        import sys
        if sys.platform != "win32":
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
        user32.SetWindowPos.restype = ctypes.c_int
        hwnd = user32.GetParent(win.winfo_id())
        if not hwnd:
            return
        import platform
        try:
            build = int(platform.version().split(".")[2])
        except Exception:
            build = sys.getwindowsversion().build
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                             ctypes.c_void_p, ctypes.c_uint]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long

        def _set(attr, val):
            v = ctypes.c_int(val)
            return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        if _set(20, 1 if dark else 0) != 0 and build < 22000:
            _set(19, 1 if dark else 0)  # 老版本 Win10 的深色标题栏属性号

        if build >= 22000:  # Win11 专属：圆角窗口与标题栏/边框色贴合调色板
            _set(33, 2)
            if pal:
                for attr, key in ((34, "border"), (35, "titlebar"), (36, "fg")):
                    hex_c = pal.get("titlebar", pal["side"]) if key == "titlebar" else pal[key]
                    _set(attr, _colorref(hex_c))
        # 强制重绘非客户区，NOACTIVATE 保证不抢前台焦点
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    except Exception:
        pass
