# -*- coding: utf-8 -*-
"""格式转换实现：EPUB→TXT、视频→MP3、图片→JPG。均为纯函数。"""
import os
import re
import subprocess
from html import unescape as _html_unescape
from pathlib import Path

from PIL import Image

from app_common import _validated_output_file
from ffmpeg_tools import FFMPEG_TIMEOUT_SEC, get_ffmpeg_path

try:
    import ebooklib
    from ebooklib import epub
    HAS_EBOOKLIB = True
except ImportError:
    HAS_EBOOKLIB = False


def _spine_ordered_documents(book):
    """按 spine（阅读顺序）收集正文文档。

    OPF manifest 的声明顺序不等于阅读顺序（linear="no"、目录重排很常见），
    阅读顺序由 <spine> 决定。spine 缺失/解析失败/引用无效时返回 []，
    由调用方回退 manifest 顺序。兼容 ebooklib 0.18 的 (idref, linear)
    元组与对象两种 spine 条目形态。
    """
    try:
        items = []
        for entry in book.spine:
            if isinstance(entry, (tuple, list)):
                idref = entry[0]
            elif isinstance(entry, str):
                idref = entry
            else:
                idref = getattr(entry, "id", None)
            if not idref:
                continue
            item = book.get_item_with_id(idref)
            if item is not None and getattr(item, "get_type", lambda: None)() == ebooklib.ITEM_DOCUMENT:
                items.append(item)
        return items
    except Exception:
        return []


def conv_epub(path, out_dir, cb):
    if not HAS_EBOOKLIB:
        return False, "请安装: pip install ebooklib"
    try:
        cb(0.1, "读取 EPUB...")
        book = epub.read_epub(path)
        name = Path(path).stem
        out = _validated_output_file(Path(out_dir) / f"{name}.txt", out_dir)
        texts = []
        # 修复 P2-5：按 spine 取章节；回退 manifest 顺序。
        # 修复 ebooklib==0.20 兼容：epub.ITEM_DOCUMENT 已不存在（属性移到
        # ebooklib 包顶层），旧写法在 requirements.txt 锁定的版本上必抛
        # AttributeError，导致 EPUB→TXT 整体不可用。
        items = _spine_ordered_documents(book)
        if not items:
            items = list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))
        if not items:
            return False, "EPUB 里没有可解析的文档"
        for i, item in enumerate(items):
            html = item.get_body_content().decode("utf-8", errors="replace")
            text = re.sub(r'<[^>]+>', ' ', html)
            text = _html_unescape(text)
            text = re.sub(r'\s+', ' ', text).strip()
            if text: texts.append(text)
            cb(0.1 + (i/len(items))*0.8, f"解析 {i+1}/{len(items)}")
        if not texts:
            return False, "EPUB 里没有可提取的文本"
        cb(0.9, "写入文件...")
        Path(out).write_text("\n\n".join(texts), encoding="utf-8")
        cb(1.0, "完成")
        return True, str(out)
    except Exception as e:
        return False, str(e)


def conv_mp4(path, out_dir, cb, ffmpeg=None):
    # 允许调用方传入用户在设置里手动指定的 ffmpeg；不传才回退自动查找
    ffmpeg = ffmpeg or get_ffmpeg_path()
    if not ffmpeg:
        return False, "未找到 ffmpeg，请重新启动程序并选择自动下载"
    # GUI(pythonw) 模式下防止 ffmpeg 弹出黑色控制台窗口
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        cb(0.05, "转换中...")
        name = Path(path).stem
        out = _validated_output_file(Path(out_dir) / f"{name}.mp3", out_dir)
        cmd = [ffmpeg, "-nostdin", "-loglevel", "error",
               "-i", str(path), "-vn",
               "-acodec", "libmp3lame", "-ab", "192k",
               "-y", str(out)]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, shell=False,
                                creationflags=no_window)
        # communicate() 一次性收齐输出并自动排水双管道（防管道缓冲写满死锁），
        # 失败时 stderr 仍可读——不能用 wait()+close 再 read（会读到已关闭的管道）
        try:
            _, err = proc.communicate(timeout=FFMPEG_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return False, f"ffmpeg 超过 {FFMPEG_TIMEOUT_SEC // 60} 分钟无响应，已中止"
        if proc.returncode != 0:
            msg = (err or b"").decode("utf-8", errors="replace")[-300:]
            return False, f"ffmpeg 转换失败(code={proc.returncode}): {msg}"
        if not Path(out).exists() or Path(out).stat().st_size == 0:
            return False, "ffmpeg 未生成输出文件"
        cb(1.0, "完成")
        return True, str(out)
    except Exception as e:
        return False, str(e)


_JPEG_SAFE_MODES = ("RGB", "L", "CMYK")


def _as_jpeg_writable(img):
    """把任意 Pillow 图片收敛为 JPEG 可编码模式（L/RGB/CMYK）。

    Pillow 的 JPEG 编码器只认这三种模式：P（GIF/部分 PNG/BMP）、PA、LA、
    I;16 等直接 save 会抛 "cannot write mode P as JPEG"。带 alpha 的
    （RGBA/LA/带透明索引的调色板图）先转 RGBA 再铺白底合成，避免透明区域
    变黑；无 alpha 的统一转 RGB（L/CMYK 本身可编码，保持原样不重复转换）。
    """
    if img.mode in _JPEG_SAFE_MODES:
        return img
    has_alpha = img.mode in ("RGBA", "LA", "PA") or (
        img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    return img.convert("RGB")


def conv_webp(path, out_dir, cb):
    try:
        cb(0.3, "解码...")
        # 必须 with：Image.open 是惰性句柄，不关会让源图在 Windows 上一直被占用
        with Image.open(path) as src:
            img = src.copy()
        name = Path(path).stem
        out = _validated_output_file(Path(out_dir) / f"{name}.jpg", out_dir)
        img = _as_jpeg_writable(img)
        cb(0.6, "编码...")
        img.save(out, "JPEG", quality=92)
        cb(1.0, "完成")
        return True, str(out)
    except Exception as e:
        return False, str(e)
