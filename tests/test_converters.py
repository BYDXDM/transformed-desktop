# -*- coding: utf-8 -*-
"""converters 单测：图片转换用真实 Pillow + tmp_path；EPUB 用假书对象；
MP4→MP3 全程 mock subprocess（绝不真实调用 ffmpeg）。"""
import subprocess
from pathlib import Path
from unittest import mock

import pytest
import ebooklib
from PIL import Image

import converters
from converters import _as_jpeg_writable, conv_epub, conv_mp4, conv_webp


def _noop_cb(pct, msg=""):
    pass


# ---------- 图片 → JPG（真实 Pillow，文件放 tmp_path） ----------

def _make(path, mode, size=(4, 3), add_transparency=False):
    if mode == "P" and add_transparency:
        # 带透明索引的调色板图（GIF 伪装）：《transparency 在 img.info 里》
        rgba = Image.new("RGBA", size)
        alpha = rgba.split()[3]
        alpha.paste(0, (0, 0, size[0] // 2, size[1]))  # 左半透明
        rgba.putalpha(alpha)
        img = rgba.quantize()
    else:
        img = Image.new(mode, size)
        if add_transparency:
            img = img.convert("RGBA")
            alpha = img.split()[3]
            alpha.paste(0, (0, 0, size[0] // 2, size[1]))
            img.putalpha(alpha)
    img.save(path)
    return path


@pytest.mark.parametrize("mode,transparency", [
    ("RGBA", True), ("LA", True), ("P", True), ("P", False),
    ("I;16", False), ("L", False), ("1", False),
])
def test_conv_webp_converts_all_pillow_modes(tmp_path, mode, transparency):
    """卡片宣传支持 png/gif/bmp 等调色板/灰度图：每种模式都必须能转出 JPG。"""
    src = _make(tmp_path / "pic.webp" if mode == "RGBA" else tmp_path / "pic.png",
                mode, add_transparency=transparency)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ok, result = conv_webp(src, out_dir, _noop_cb)
    assert ok, result
    out = Path(result)
    assert out.exists() and out.suffix == ".jpg"
    with Image.open(out) as img:
        assert img.mode in ("RGB", "L", "CMYK")


def test_conv_webp_alpha_composited_on_white_background(tmp_path):
    src = _make(tmp_path / "a.webp", "RGBA", add_transparency=True)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ok, result = conv_webp(src, out_dir, _noop_cb)
    assert ok
    with Image.open(result) as img:
        # 透明半边应铺成白色（JPEG 有损，允许极小偏差），而不是变黑
        px = img.getpixel((0, 0))
        assert all(c >= 250 for c in px), px


def test_conv_webp_broken_file_returns_error(tmp_path):
    bad = tmp_path / "bad.webp"
    bad.write_bytes(b"not an image")
    ok, result = conv_webp(bad, tmp_path / "out", _noop_cb)
    assert not ok
    assert result  # 错误信息非空


def test_as_jpeg_writable_passthrough_and_conversion():
    assert _as_jpeg_writable(Image.new("RGB", (2, 2))).mode == "RGB"
    assert _as_jpeg_writable(Image.new("L", (2, 2))).mode == "L"
    assert _as_jpeg_writable(Image.new("CMYK", (2, 2))).mode == "CMYK"
    # P/LA/RGBA 等 → 统一收敛为 RGB
    assert _as_jpeg_writable(Image.new("P", (2, 2))).mode == "RGB"
    assert _as_jpeg_writable(Image.new("LA", (2, 2))).mode == "RGB"
    assert _as_jpeg_writable(Image.new("I;16", (2, 2))).mode == "RGB"
    rgba = Image.new("RGBA", (2, 2))
    assert _as_jpeg_writable(rgba).mode == "RGB"


# ---------- MP4 → MP3（mock subprocess） ----------

class _FakeProc:
    """subprocess.Popen 假对象：communicate 按脚本产出/写入输出文件。"""

    def __init__(self, returncode=0, stderr=b"", write_out=None, timeout=False):
        self._returncode = returncode
        self._stderr = stderr
        self._write_out = write_out
        self._timeout = timeout
        self.killed = False
        self.cmd = None
        self.stdout = mock.Mock()
        self.stderr = mock.Mock()

    @property
    def returncode(self):
        return self._returncode

    def communicate(self, timeout=None):
        if self._timeout:
            self._timeout = False  # 只在第一次超时（kill 后再收尸不再抛）
            raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=timeout)
        if self._write_out is not None:
            Path(self._write_out).write_bytes(b"\x00" * 32)
        return b"", self._stderr

    def kill(self):
        self.killed = True


@pytest.fixture
def mp4_env(tmp_path, monkeypatch):
    src = tmp_path / "v.mp4"
    src.write_bytes(b"fake video")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    holder = {"proc": None}

    def make_popen(proc):
        def fake_popen(cmd, **kwargs):
            holder["proc"] = proc
            proc.cmd = cmd
            return proc
        monkeypatch.setattr(converters.subprocess, "Popen", fake_popen)
    # conv_mp4 在 mock 的 Popen 之前会先解析 ffmpeg 路径；不给假路径时，没装 ffmpeg
    # 的 CI 会直接返回"未找到 ffmpeg"，与本文件"绝不真实调用 ffmpeg"的约定不符。
    monkeypatch.setattr(converters, "get_ffmpeg_path", lambda configured=None: "ffmpeg")
    return src, out_dir, holder, make_popen


def test_conv_mp4_success_writes_mp3(mp4_env):
    src, out_dir, holder, make_popen = mp4_env
    expected_out = out_dir / "v.mp3"
    make_popen(_FakeProc(returncode=0, write_out=str(expected_out)))
    ok, result = conv_mp4(src, out_dir, _noop_cb)
    assert ok, result
    assert Path(result) == expected_out
    assert expected_out.stat().st_size > 0
    # 命令合法：丢弃视频轨、mp3 编码、覆盖输出
    cmd = holder["proc"].cmd
    assert "-vn" in cmd and "libmp3lame" in cmd and "-y" in cmd


def test_conv_mp4_reports_real_stderr_on_failure(mp4_env):
    """回归 P1-1：失败时必须透出 ffmpeg 的真实 stderr，而不是 closed-file 报错。"""
    src, out_dir, _, make_popen = mp4_env
    make_popen(_FakeProc(returncode=1, stderr=b"Unknown encoder 'libmp3lame'"))
    ok, result = conv_mp4(src, out_dir, _noop_cb)
    assert not ok
    assert "ffmpeg 转换失败" in result
    assert "Unknown encoder 'libmp3lame'" in result


def test_conv_mp4_timeout_kills_process(mp4_env):
    src, out_dir, holder, make_popen = mp4_env
    proc = _FakeProc(timeout=True)
    make_popen(proc)
    ok, result = conv_mp4(src, out_dir, _noop_cb)
    assert not ok
    assert proc.killed
    assert "超过 10 分钟" in result


def test_conv_mp4_missing_output_file(mp4_env):
    src, out_dir, _, make_popen = mp4_env
    make_popen(_FakeProc(returncode=0))  # 返回码 0 但没产出文件
    ok, result = conv_mp4(src, out_dir, _noop_cb)
    assert not ok
    assert "未生成输出文件" in result


def test_conv_mp4_zero_size_output(mp4_env):
    src, out_dir, _, make_popen = mp4_env
    (out_dir / "v.mp3").write_bytes(b"")   # 返回码 0 但产出是 0 字节空文件
    make_popen(_FakeProc(returncode=0))
    ok, result = conv_mp4(src, out_dir, _noop_cb)
    assert not ok
    assert "未生成输出文件" in result


def test_conv_mp4_without_ffmpeg(mp4_env, monkeypatch):
    src, out_dir, _, _ = mp4_env
    monkeypatch.setattr(converters, "get_ffmpeg_path", lambda configured=None: None)
    ok, result = conv_mp4(src, out_dir, _noop_cb)
    assert not ok
    assert "未找到 ffmpeg" in result


def test_conv_mp4_prefers_explicit_ffmpeg_arg(mp4_env, monkeypatch):
    src, out_dir, holder, make_popen = mp4_env
    make_popen(_FakeProc(returncode=0, write_out=str(out_dir / "v.mp3")))
    ok, _ = conv_mp4(src, out_dir, _noop_cb, ffmpeg="C:/custom/ffmpeg.exe")
    assert ok
    assert holder["proc"].cmd[0] == "C:/custom/ffmpeg.exe"


def test_conv_mp4_popen_error_branch(mp4_env, monkeypatch):
    src, out_dir, _, _ = mp4_env
    def boom(*a, **k):
        raise OSError("permission denied")
    monkeypatch.setattr(converters.subprocess, "Popen", boom)
    ok, result = conv_mp4(src, out_dir, _noop_cb)
    assert not ok
    assert "permission denied" in result


# ---------- EPUB → TXT（假书对象，不读真实 epub 文件） ----------

class _FakeItem:
    def __init__(self, item_id, body):
        self.id = item_id
        self._body = body.encode("utf-8")  # ebooklib 的 get_body_content 返回 bytes

    def get_type(self):
        return ebooklib.ITEM_DOCUMENT

    def get_body_content(self):
        return self._body


class _FakeBook:
    """get_items_of_type 返回 manifest 顺序；spine 是阅读顺序。"""

    def __init__(self, items, spine):
        self._items = items
        self.spine = spine

    def get_item_with_id(self, uid):
        return next((i for i in self._items if i.id == uid), None)

    def get_items_of_type(self, item_type):
        return [i for i in self._items if i.get_type() == item_type]


@pytest.fixture
def fake_read_epub(monkeypatch):
    def install(book):
        monkeypatch.setattr(converters.epub, "read_epub", lambda path: book)
        return book
    return install


def test_conv_epub_follows_spine_order_not_manifest(tmp_path, fake_read_epub):
    """回归 P2-5：正文必须按 spine（阅读顺序）输出，而非 manifest 声明顺序。"""
    first = _FakeItem("c1", "<html><body><p>第一章</p></body></html>")
    second = _FakeItem("c2", "<html><body><p>第二章</p></body></html>")
    book = _FakeBook([second, first], [("c1", "yes"), ("c2", "yes")])
    fake_read_epub(book)
    (tmp_path / "out").mkdir()
    ok, result = conv_epub(tmp_path / "book.epub", tmp_path / "out", _noop_cb)
    assert ok, result
    text = Path(result).read_text(encoding="utf-8")
    assert text.index("第一章") < text.index("第二章")


def test_conv_epub_falls_back_to_manifest_when_spine_broken(tmp_path, fake_read_epub):
    item = _FakeItem("c1", "<p>正文</p>")
    book = _FakeBook([item], [("missing-id", "yes")])  # spine 指向不存在的条目
    fake_read_epub(book)
    (tmp_path / "out").mkdir()
    ok, result = conv_epub(tmp_path / "book.epub", tmp_path / "out", _noop_cb)
    assert ok, result
    assert "正文" in Path(result).read_text(encoding="utf-8")


def test_conv_epub_strips_tags_and_unescapes_entities(tmp_path, fake_read_epub):
    item = _FakeItem("c1", "<p>A&amp;B<br/>C<script>evil()</script><style>x</style></p>")
    fake_read_epub(_FakeBook([item], [("c1", "yes")]))
    (tmp_path / "out").mkdir()
    ok, result = conv_epub(tmp_path / "b.epub", tmp_path / "out", _noop_cb)
    assert ok
    text = Path(result).read_text(encoding="utf-8")
    assert "A&B C" in text


def test_conv_epub_no_documents(tmp_path, fake_read_epub):
    fake_read_epub(_FakeBook([], []))
    (tmp_path / "out").mkdir()
    ok, result = conv_epub(tmp_path / "b.epub", tmp_path / "out", _noop_cb)
    assert not ok
    assert "没有可解析的文档" in result


def test_conv_epub_no_text(tmp_path, fake_read_epub):
    fake_read_epub(_FakeBook([_FakeItem("c1", "<p></p>")], [("c1", "yes")]))
    (tmp_path / "out").mkdir()
    ok, result = conv_epub(tmp_path / "b.epub", tmp_path / "out", _noop_cb)
    assert not ok
    assert "没有可提取的文本" in result


def test_conv_epub_without_ebooklib(tmp_path, monkeypatch):
    monkeypatch.setattr(converters, "HAS_EBOOKLIB", False)
    ok, result = conv_epub(tmp_path / "b.epub", tmp_path / "out", _noop_cb)
    assert not ok
    assert "ebooklib" in result


def test_conv_epub_read_error_returns_message(tmp_path, monkeypatch):
    def boom(path):
        raise ValueError("bad zip")
    monkeypatch.setattr(converters.epub, "read_epub", boom)
    ok, result = conv_epub(tmp_path / "b.epub", tmp_path / "out", _noop_cb)
    assert not ok
    assert "bad zip" in result


@pytest.mark.skipif(not converters.HAS_EBOOKLIB, reason="需要 ebooklib")
def test_conv_epub_real_epublib_round_trip(tmp_path):
    """真实 ebooklib 端到端回归：ebooklib==0.20 上 epub.ITEM_DOCUMENT 已
    被移除，旧实现必抛 AttributeError；同时验证按 spine 顺序输出。"""
    from ebooklib import epub as epub_mod

    book = epub_mod.EpubBook()
    book.set_identifier("id1")
    book.set_title("T")
    book.set_language("zh")
    c1 = epub_mod.EpubHtml(title="一", file_name="c1.xhtml",
                           content="<html><body><p>第一章</p></body></html>")
    c2 = epub_mod.EpubHtml(title="二", file_name="c2.xhtml",
                           content="<html><body><p>第二章</p></body></html>")
    c1.id, c2.id = "chap1", "chap2"
    book.add_item(c2)  # manifest 顺序 c2 在前
    book.add_item(c1)
    book.add_item(epub_mod.EpubNcx())
    book.add_item(epub_mod.EpubNav())
    book.toc = [c1, c2]
    book.spine = ["chap1", "chap2"]  # 阅读顺序 c1 在前
    src = tmp_path / "book.epub"
    epub_mod.write_epub(src, book)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ok, result = conv_epub(src, out_dir, _noop_cb)
    assert ok, result
    text = Path(result).read_text(encoding="utf-8")
    assert text.index("第一章") < text.index("第二章")
