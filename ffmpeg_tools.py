# -*- coding: utf-8 -*-
"""ffmpeg 查找、自动下载与辅助探测。"""
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import urllib.request as _urlreq

from app_common import Logger, _validated_output_file
from net_guard import guarded_urlopen

# 单次 ffmpeg 调用的硬超时（秒）。无超时的 communicate() 一旦 ffmpeg 卡住，
# 下载/转换线程会永久挂起且 task_running 永远为 True，界面彻底锁死。
FFMPEG_TIMEOUT_SEC = 600


def _exe_dir():
    """exe 所在目录（打包后是 exe 目录，未打包是脚本目录）"""
    # exe 打包后 __file__ 是临时解压目录，用 sys.executable 的目录
    return Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent


def _user_ffmpeg_dir():
    """可写的兜底安装目录：%LOCALAPPDATA%\\transformed-desktop\\ffmpeg"""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "transformed-desktop" / "ffmpeg"


def _is_writable(d):
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def get_ffmpeg_dir():
    """ffmpeg 安装目录：exe 同目录优先；不可写（如装在 Program Files）退回用户目录"""
    bundled = _exe_dir() / "ffmpeg"
    return bundled if _is_writable(bundled) else _user_ffmpeg_dir()


def get_ffmpeg_path(configured=""):
    """查找可用的 ffmpeg：手动指定 → 系统 PATH → exe 自带 → 用户目录"""
    # 1. 用户在设置里手动指定的路径（可以是 exe，也可以是含 bin 的目录）
    if configured:
        p = Path(configured)
        if p.is_file():
            return str(p)
        cand = p / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        if cand.is_file():
            return str(cand)
    # 2. 系统 PATH
    found = shutil.which("ffmpeg")
    if found:
        return found
    # 3. 随 exe 分发 / 自动下载落地处
    for d in (_exe_dir() / "ffmpeg", _user_ffmpeg_dir()):
        for name in ("ffmpeg.exe", "ffmpeg"):
            c = d / "bin" / name
            if c.exists():
                return str(c)
    return None


def safe_extractall(zf, dest):
    """防 Zip Slip：拒绝绝对路径或包含 .. 的压缩条目再解压。"""
    dest = Path(dest).resolve()
    for member in zf.infolist():
        target = (dest / member.filename).resolve()
        try:
            target.relative_to(dest)
        except ValueError:
            raise ValueError(f"压缩包内含非法路径，已拒绝解压: {member.filename}")
    zf.extractall(dest)


def download_ffmpeg(progress_cb=None):
    """自动下载 ffmpeg for Windows"""
    if os.name != "nt":
        return False, "ffmpeg 自动下载仅支持 Windows，请手动安装"

    url = ("https://github.com/BtbN/FFmpeg-Builds/releases/download/"
           "latest/ffmpeg-master-latest-win64-gpl-shared.zip")

    dest = get_ffmpeg_dir()
    dest.mkdir(parents=True, exist_ok=True)
    zip_path = _validated_output_file(dest / "ffmpeg.zip", dest)
    extract_dir = dest / "_extract"

    try:
        progress_cb and progress_cb("正在下载 ffmpeg (约30MB)...")
        # 带超时+进度+公网校验的流式下载，替代无超时、易永久卡死的 urlretrieve
        req = _urlreq.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        buf = bytearray()
        with guarded_urlopen(req, timeout=60) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                buf.extend(chunk)
                if total:
                    progress_cb and progress_cb(
                        f"正在下载 ffmpeg... {len(buf) / 1048576:.1f}/{total / 1048576:.1f} MB")
        Path(zip_path).write_bytes(bytes(buf))

        progress_cb and progress_cb("正在解压...")
        with zipfile.ZipFile(zip_path) as z:
            # 解压到临时目录（防 Zip Slip），再移动 bin/ 内容
            extract_dir.mkdir(exist_ok=True)
            safe_extractall(z, extract_dir)

        # 找到 bin 目录（解压出来可能是 ffmpeg-master-latest-win64-gpl-shared/）
        bin_dir = None
        for d in extract_dir.iterdir():
            b = d / "bin"
            if b.exists():
                bin_dir = b
                break

        if not bin_dir:
            return False, "ffmpeg 压缩包结构异常，未找到 bin 目录"

        # 移动 ffmpeg.exe 到我们的 ffmpeg/bin/：先落到 bin.new 再整体替换，
        # 否则旧版本残留的 DLL（如 avcodec 旧号）与新 exe 混放会让 ffmpeg 起不来
        target = dest / "bin"
        staging = dest / "bin.new"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        for f in bin_dir.iterdir():
            if f.is_file():
                shutil.copy2(f, staging / f.name)
        old = dest / "bin.old"
        shutil.rmtree(old, ignore_errors=True)
        if target.exists():
            target.rename(old)
        staging.rename(target)
        shutil.rmtree(old, ignore_errors=True)

        if not get_ffmpeg_path():
            return False, "ffmpeg 解压完成但未找到可执行文件"

        return True, str(get_ffmpeg_path())
    except Exception as e:
        return False, f"ffmpeg 下载失败: {e}"
    finally:
        # 无论成败都清理临时文件（半截 zip / 解压目录）
        shutil.rmtree(extract_dir, ignore_errors=True)
        try:
            zip_path.unlink(missing_ok=True)
        except Exception:
            pass


def verify_ffmpeg(path):
    """实跑 `ffmpeg -version` 确认这个路径真的是 ffmpeg（防止用户随手选了别的 exe）"""
    if not path:
        return False
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run([str(path), "-version"], capture_output=True,
                              shell=False, timeout=15, creationflags=no_window)
        out = (proc.stdout or b"") + (proc.stderr or b"")
        return proc.returncode == 0 and b"ffmpeg version" in out
    except Exception:
        return False
