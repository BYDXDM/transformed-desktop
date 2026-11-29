# -*- coding: utf-8 -*-
"""app_common 存储/路径安全单测：路径穿越校验、History、AppSettings、UTF-16 截断。
落盘文件均由 conftest 重定向到 tmp_path。"""
import json
import threading
from pathlib import Path

import pytest

import app_common
from app_common import (
    AppSettings, History, Logger, _truncate_utf16_units, _validated_output_file,
    sanitize_windows_filename,
)


# ---------- _validated_output_file（防路径穿越） ----------

def test_accepts_path_inside_base(tmp_path):
    base = tmp_path / "out"
    base.mkdir()
    target = _validated_output_file(base / "a.txt", base)
    assert target == (base / "a.txt").resolve()


def test_accepts_base_itself(tmp_path):
    assert _validated_output_file(tmp_path, tmp_path) == tmp_path.resolve()


def test_rejects_escape_via_dotdot(tmp_path):
    base = tmp_path / "out"
    base.mkdir()
    evil = base / ".." / "escaped.txt"
    with pytest.raises(ValueError, match="拒绝写入"):
        _validated_output_file(evil, base)


def test_rejects_absolute_path_outside_base(tmp_path):
    other = tmp_path / "other"
    with pytest.raises(ValueError):
        _validated_output_file(other / "x.txt", tmp_path / "base")


def test_rejects_sibling_prefix_directory(tmp_path):
    """经典前缀陷阱：base=out，target=out2/x，字符串前缀相同但不在 base 内。"""
    base = tmp_path / "out"
    base.mkdir()
    sibling = tmp_path / "out2"
    with pytest.raises(ValueError):
        _validated_output_file(sibling / "x.txt", base)


# ---------- History（并发写 + 批量删除） ----------

def test_history_round_trip():
    h = History()
    h.add("a.mp3", "MP4→MP3", True, "out/a.mp3")
    h.add("b.epub", "EPUB→TXT", False, "")
    h2 = History()
    assert [e["name"] for e in h2.items] == ["a.mp3", "b.epub"]
    assert h2.items[1]["ok"] is False


def test_history_skips_corrupted_entries():
    p = app_common.HISTORY_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('[{"name":"ok","type":"t","ok":true,"out":""}, "junk", 42]',
                 encoding="utf-8")
    h = History()
    assert [e["name"] for e in h.items] == ["ok"]


def test_history_delete_removes_by_index_and_returns_count():
    h = History()
    for i in range(5):
        h.add(f"f{i}", "t", True)
    removed = h.delete([0, 2, 99, -1])  # 越界索引被忽略
    assert removed == 2
    assert [e["name"] for e in h.items] == ["f1", "f3", "f4"]


def test_history_clear():
    h = History()
    h.add("x", "t", True)
    h.clear()
    assert h.items == []
    assert json.loads(app_common.HISTORY_FILE.read_text(encoding="utf-8")) == []


def test_history_concurrent_adds_do_not_corrupt_json():
    h = History()
    def worker(i):
        for j in range(20):
            h.add(f"f{i}-{j}", "t", True)
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    h2 = History()
    assert len(h2.items) == 80  # JSON 未损坏、无丢写


def test_history_file_caps_at_500():
    """持久化文件最多保留 500 条（内存列表允许增长，下次启动加载时收敛）。"""
    h = History()
    for i in range(520):
        h.add(f"f{i}", "t", True)
    on_disk = json.loads(app_common.HISTORY_FILE.read_text(encoding="utf-8"))
    assert len(on_disk) == 500
    assert on_disk[0]["name"] == "f20"  # 最早的 20 条被裁掉


# ---------- Logger ----------

def test_logger_appends_timestamped_lines():
    e1 = Logger.log("hello")
    e2 = Logger.log("world")
    lines = Logger.read()
    assert len(lines) == 2
    assert "hello" in lines[0] and "world" in lines[1]
    assert e1.startswith("[")


def test_logger_trims_to_cap():
    # _trim 每次写日志都会全量读文件（O(n²)），行数别太多，能过 500 触发线即可
    for i in range(520):
        Logger.log(f"line {i}")
    lines = Logger.read()
    assert len(lines) <= 500
    assert lines[-1].endswith("line 519")  # 裁剪保留的是最近的日志


# ---------- AppSettings 类型收敛 ----------

def test_settings_coerce_repairs_wrong_types(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({
        "ffmpeg_path": 123,          # 数字 → 退回默认串
        "parallel": "three",         # 串 → 退回默认整数
        "dl_type": ["mp4"],          # 列表 → 退回默认串
        "output_dir": "ok",          # 合法 → 保留
    }), encoding="utf-8")
    s = AppSettings(path=p)
    assert s.get("ffmpeg_path") == ""
    assert s.get("parallel") == 2
    assert s.get("dl_type") == "mp4"
    assert s.get("output_dir") == "ok"


def test_settings_set_coerces_values(tmp_path):
    s = AppSettings(path=tmp_path / "s.json")
    s.set("parallel", "5")
    assert s.get("parallel") == 2  # 字符串不是合法 int → 退回默认，防手改坏配置
    s.set("parallel", 5)
    assert s.get("parallel") == 5
    s.set("unknown_key", "x")      # 未知键允许写入（不参与类型收敛）
    assert s.data["unknown_key"] == "x"


def test_settings_survives_unreadable_file(tmp_path):
    p = tmp_path / "s.json"
    p.write_bytes(b"\xff\xfe\x00broken")
    s = AppSettings(path=p)
    assert s.get("dl_type") == "mp4"


# ---------- UTF-16 截断 ----------

def test_truncate_utf16_units_basic():
    assert _truncate_utf16_units("abc", 10) == "abc"
    assert _truncate_utf16_units("abc", 2) == "ab"
    assert _truncate_utf16_units("abc", 0) == ""
    assert _truncate_utf16_units("", 5) == ""


def test_truncate_utf16_units_keeps_surrogate_pair():
    emoji = "\U0001F600"  # 2 个 UTF-16 单元
    assert len(_truncate_utf16_units(emoji * 5, 3).encode("utf-16-le")) // 2 == 2
    with pytest.raises(UnicodeEncodeError):
        "\ud83d".encode("utf-8")  # 对照：孤立高代理确实无法编码


def test_sanitize_integration_with_truncation():
    name = sanitize_windows_filename("测" * 300, max_len=120)
    assert len(name) == 120
