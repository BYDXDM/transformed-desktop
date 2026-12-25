# -*- coding: utf-8 -*-
"""应用级通用模块：常量、路径校验、日志、历史记录、设置持久化。"""
import json
import re
import threading
from datetime import datetime
from pathlib import Path

APP_VERSION = "v1.7.1"
UI_FONT = "Microsoft YaHei UI"  # 统一中西文字形，避免 Segoe UI 下中文粗体回退成宋体衬线

# 深浅色两套完整调色板（ui_style.apply_palette 消费）。
# v1.7.1 起与 Android 端 v1.6.x 对齐：靛蓝主色 + 青绿辅助 + 干净中性底/深海军蓝底，
# 同时保留「深海女仆工坊」侧栏与鲸鱼娘立绘品牌识别。
# 兼容旧设置值：superhero/flatly 经 THEME_ALIASES 映射。
PALETTES = {
    "deep": {
        "dark": True, "btn_other": "浅色模式",
        "root": "#0D1220", "side": "#131B2E", "nav_sel": "#253052", "nav_fg": "#C7D2FE",
        "card": "#182136", "card2": "#212C47", "input": "#131B2E",
        "tonal": "#25304F", "tonal_hover": "#2F3C63", "tonal_fg": "#C7D2FE",
        "border": "#253049",
        "btn_border": "#334166", "input_border": "#36446B",
        "fg": "#EDF0F7", "dim": "#A0AEC0", "faint": "#6E7B94", "ph": "#6E7B94",
        "accent": "#6366F1", "accent_hover": "#818CF8", "accent_down": "#4F46E5",
        "accent_fg": "#FFFFFF",
        "ok": "#34D399", "warn": "#FBBF24", "danger": "#F87171", "info": "#60A5FA",
        "danger_bg": "#3B1F2A", "danger_bg_hover": "#4C2735",
        "sel": "#4F46E5", "sel_fg": "#FFFFFF",
        "zebra1": "#182136", "zebra2": "#1C2640",
        "chips": ["#14B8A6", "#6366F1", "#F59E0B"],
        "q_tags": {"waiting": "#A0AEC0", "downloading": "#60A5FA",
                   "done": "#34D399", "failed": "#F87171", "retrying": "#FBBF24"},
    },
    "day": {
        "dark": False, "btn_other": "深色模式",
        "root": "#F5F6FA", "side": "#FFFFFF", "nav_sel": "#EEF0FF", "nav_fg": "#4F46E5",
        "card": "#FFFFFF", "card2": "#F0F2F8", "input": "#FFFFFF",
        "tonal": "#EEF0FF", "tonal_hover": "#E0E7FF", "tonal_fg": "#4338CA",
        "border": "#E2E8F0",
        "btn_border": "#CBD5E1", "input_border": "#CBD5E1",
        "fg": "#0F172A", "dim": "#64748B", "faint": "#94A3B8", "ph": "#94A3B8",
        "accent": "#4F46E5", "accent_hover": "#4338CA", "accent_down": "#3730A3",
        "accent_fg": "#FFFFFF",
        "ok": "#059669", "warn": "#B45309", "danger": "#DC2626", "info": "#2563EB",
        "danger_bg": "#FEF2F2", "danger_bg_hover": "#FEE2E2",
        "sel": "#E0E7FF", "sel_fg": "#1E1B4B",
        "zebra1": "#FFFFFF", "zebra2": "#F8FAFC",
        "chips": ["#0D9488", "#4F46E5", "#D97706"],
        "q_tags": {"waiting": "#64748B", "downloading": "#4F46E5",
                   "done": "#059669", "failed": "#DC2626", "retrying": "#D97706"},
    },
}

# 旧版设置里存的是 ttkbootstrap 主题名，映射到新调色板
THEME_ALIASES = {"superhero": "deep", "flatly": "day", "dark": "deep", "light": "day"}

# 调色板 -> ttkbootstrap 基础主题（只作底，所有样式随后被 apply_palette 覆盖）
# 使用 2.x 非 legacy 主题名，避免 darkly/flatly 弃用警告
BASE_THEMES = {"deep": "bootstrap-dark", "day": "bootstrap-light"}

# 向后兼容：旧代码里的 THEMES 一律指 PALETTES
THEMES = PALETTES

HISTORY_FILE = Path.home() / ".transformed_history.json"
LOG_FILE = Path.home() / ".transformed_log.txt"
SETTINGS_FILE = (Path.home() / ".transformed_settings.json").resolve()


def _validated_output_file(path, base):
    """规范化目标路径并确保其位于 base 目录内，防止路径穿越。"""
    base = Path(base).resolve()
    target = Path(path).resolve()
    if target != base and base not in target.parents:
        raise ValueError(f"拒绝写入 {base} 之外的路径: {target}")
    return target


# ===== Windows 安全文件名（纯函数，供下载文件名清洗与单测使用） =====

# 保留设备名：即使带扩展名（CON.mp3）也不允许作文件名主干，需加前缀绕开
_WINDOWS_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + ["COM%d" % i for i in range(1, 10)]
    + ["LPT%d" % i for i in range(1, 10)])

# 非法字符：9 个保留符号 + 控制字符（含 DEL）
_WINDOWS_ILLEGAL_RE = re.compile(r'[\x00-\x1f\x7f\\/:*?"<>|]')


def _truncate_utf16_units(s, max_units):
    """按 UTF-16 编码单元数截断字符串（Windows 路径长度按此计数）。

    不从中间拆开代理对（emoji 等增补平面字符占 2 个单元）。
    """
    if max_units <= 0 or not s:
        return ""
    raw = s.encode("utf-16-le", "ignore")
    if len(raw) <= max_units * 2:
        return s
    raw = raw[:max_units * 2]
    if 0xD8 <= raw[-1] <= 0xDB:
        # 截断落在代理对中间：只剩高代理（低代理被切掉），丢弃整个残留单元
        raw = raw[:-2]
    return raw.decode("utf-16-le", "ignore")


def sanitize_windows_filename(name, max_len=240, fallback=""):
    """把任意标题清洗成合法的 Windows 文件名主干（不含扩展名）。

    覆盖：非法字符 \\/:*?"<>| 与控制字符替换为 "_"、结尾的点和空格剥除
    （Windows 会静默剥掉，导致记录的文件名与实际不符）、保留设备名加 "_"
    前缀、超长按 UTF-16 单元截断。max_len 是标题本身的预算，调用方需先
    扣除目录、分隔符与扩展名的长度（保证整路径 ≤240 字符）。
    清洗后为空（如标题只有非法字符/全是点）时返回 fallback。
    """
    cleaned = _WINDOWS_ILLEGAL_RE.sub("_", str(name)).strip()
    cleaned = _truncate_utf16_units(cleaned, max_len)
    # 先截断再剥尾点/尾空格：截断可能恰好断在点或空格上
    cleaned = cleaned.rstrip(" .")
    if cleaned.split(".")[0].upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = "_" + cleaned
    return cleaned or str(fallback)


# 日志线程锁：防止多线程并发写/裁剪造成竞态
_LOG_LOCK = threading.Lock()
_LOG_MAX = 500   # 日志行数上限


class Logger:
    @staticmethod
    def log(msg):
        ts = datetime.now().strftime("%m-%d %H:%M:%S")
        entry = f"[{ts}] {msg}"
        try:
            with _LOG_LOCK:
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(entry + "\n")
                Logger._trim()
        except Exception:
            pass
        return entry

    @staticmethod
    def _trim():
        """日志超 _LOG_MAX 行时裁剪到 _LOG_MAX-100 行，避免无限增长。
        加锁保护，避免多线程并发裁剪互相覆盖。"""
        try:
            log_file = _validated_output_file(LOG_FILE, Path.home())
            lines = Path(log_file).read_text(encoding="utf-8").splitlines(keepends=True)
            if len(lines) > _LOG_MAX:
                Path(log_file).write_text(
                    "".join(lines[-(_LOG_MAX - 100):]), encoding="utf-8")
        except Exception:
            pass

    @staticmethod
    def read():
        if LOG_FILE.exists():
            try:
                with open(LOG_FILE, "r", encoding="utf-8") as f:
                    return f.read().splitlines()
            except Exception:
                return []
        return []


class History:
    # 工作线程(add)与 UI 线程(删除/清空)都会写入，用 RLock 防止并发写坏 JSON。
    # 所有写入统一经由 add/delete/clear 持锁后调用 save()（RLock 可重入）。
    _lock = threading.RLock()

    def __init__(self):
        self.items = []
        self.load()

    def load(self):
        if HISTORY_FILE.exists():
            try:
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                # 容错：跳过损坏/非字典条目，避免旧版本记录导致崩溃
                self.items = [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
            except Exception:
                self.items = []

    def save(self):
        with self._lock:
            self._save_unlocked()

    def _save_unlocked(self):
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        target = _validated_output_file(HISTORY_FILE, Path.home())
        Path(target).write_text(
            json.dumps(self.items[-500:], indent=2, ensure_ascii=False),
            encoding="utf-8")

    def add(self, name, typ, ok, out=""):
        with self._lock:
            self.items.append({
                "time": datetime.now().strftime("%m-%d %H:%M"),
                "name": name, "type": typ,
                "ok": ok, "out": out
            })
            self.save()

    def delete(self, indexes):
        """按原始索引批量删除记录（倒序删除避免索引位移），返回实际删除数"""
        removed = 0
        with self._lock:
            for idx in sorted(indexes, reverse=True):
                if 0 <= idx < len(self.items):
                    del self.items[idx]
                    removed += 1
            self.save()
        return removed

    def clear(self):
        with self._lock:
            self.items = []
            self.save()


class AppSettings:
    """轻量设置持久化（输出目录/下载格式/主题等），损坏时回退默认值。"""
    DEFAULTS = {
        "output_dir": "",
        "dl_type": "mp4",
        "theme": "superhero",
        "update_last_check": 0.0,
        "parallel": 2,
        "ffmpeg_path": "",
    }
    _lock = threading.Lock()

    def __init__(self, path=SETTINGS_FILE):
        self.path = Path(path)
        self.data = dict(self.DEFAULTS)
        self.load()

    def load(self):
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, dflt in self.DEFAULTS.items():
                        if k in raw:
                            self.data[k] = self._coerce(raw[k], dflt)
        except Exception:
            pass

    @staticmethod
    def _coerce(value, default):
        """按默认值的类型过滤被手改坏的配置（例如把 ffmpeg_path 写成数字）。
        坏值一律退回默认，否则 Path(123) 这类错误会在 UI 线程里直接抛异常。"""
        if isinstance(default, bool):
            return value if isinstance(value, bool) else default
        if isinstance(default, str):
            return value if isinstance(value, str) else default
        if isinstance(default, (int, float)):
            return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default
        return value

    def save(self):
        with self._lock:
            try:
                target = _validated_output_file(self.path, Path.home())
                Path(target).write_text(
                    json.dumps(self.data, indent=2, ensure_ascii=False),
                    encoding="utf-8")
            except Exception:
                pass

    def get(self, key):
        return self.data.get(key, self.DEFAULTS.get(key))

    def set(self, key, value):
        if key in self.DEFAULTS:
            value = self._coerce(value, self.DEFAULTS[key])
        self.data[key] = value
        self.save()
