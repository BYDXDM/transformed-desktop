# -*- coding: utf-8 -*-
"""ffmpeg_tools 单测：Zip Slip 防护用真实 zip（tmp_path），
ffmpeg 查找/校验 mock shutil.which 与 subprocess.run，绝不真实执行子进程。"""
import subprocess
import zipfile
from pathlib import Path
from unittest import mock

import pytest

import ffmpeg_tools
from ffmpeg_tools import get_ffmpeg_path, safe_extractall, verify_ffmpeg


# ---------- safe_extractall（防 Zip Slip） ----------

def _write_zip(path, names):
    with zipfile.ZipFile(path, "w") as z:
        for n in names:
            z.writestr(n, b"data")


def test_safe_extractall_normal_members(tmp_path):
    zpath = tmp_path / "ok.zip"
    _write_zip(zpath, ["a.txt", "sub/b.txt"])
    dest = tmp_path / "dest"
    with zipfile.ZipFile(zpath) as z:
        safe_extractall(z, dest)
    assert (dest / "a.txt").read_bytes() == b"data"
    assert (dest / "sub" / "b.txt").read_bytes() == b"data"


@pytest.mark.parametrize("evil", ["../evil.txt", r"..\evil.txt", "a/../../evil.txt"])
def test_safe_extractall_rejects_traversal(tmp_path, evil):
    zpath = tmp_path / "evil.zip"
    _write_zip(zpath, ["ok.txt", evil])
    dest = tmp_path / "dest"
    with zipfile.ZipFile(zpath) as z:
        with pytest.raises(ValueError, match="非法路径"):
            safe_extractall(z, dest)
    # 任何内容都不应被解压出来
    assert not (dest / "ok.txt").exists()
    assert not (tmp_path / "evil.txt").exists()


def test_safe_extractall_rejects_absolute_drive_path(tmp_path):
    """Windows 盘符绝对路径条目同样必须被拒绝。"""
    zpath = tmp_path / "abs.zip"
    _write_zip(zpath, ["C:/evil.txt"])
    dest = tmp_path / "dest"
    with zipfile.ZipFile(zpath) as z:
        with pytest.raises(ValueError, match="非法路径"):
            safe_extractall(z, dest)


# ---------- get_ffmpeg_path ----------

def _patch_dirs(monkeypatch, tmp_path):
    exe_dir = tmp_path / "exe"
    user_dir = tmp_path / "localappdata" / "transformed-desktop" / "ffmpeg"
    monkeypatch.setattr(ffmpeg_tools, "_exe_dir", lambda: exe_dir)
    monkeypatch.setattr(ffmpeg_tools, "_user_ffmpeg_dir", lambda: user_dir)
    monkeypatch.setattr(ffmpeg_tools.shutil, "which", lambda name: None)
    return exe_dir, user_dir


def test_get_ffmpeg_path_prefers_explicit_file(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, tmp_path)
    exe = tmp_path / "my-ffmpeg.exe"
    exe.write_bytes(b"x")
    assert get_ffmpeg_path(str(exe)) == str(exe)


def test_get_ffmpeg_path_accepts_dir_with_bin(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, tmp_path)
    d = tmp_path / "ffdir"
    (d / "bin").mkdir(parents=True)
    (d / "bin" / "ffmpeg.exe").write_bytes(b"x")
    assert get_ffmpeg_path(str(d)) == str(d / "bin" / "ffmpeg.exe")


def test_get_ffmpeg_path_falls_back_to_system_path(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, tmp_path)
    monkeypatch.setattr(ffmpeg_tools.shutil, "which", lambda name: "C:/system/ffmpeg.exe")
    assert get_ffmpeg_path("") == "C:/system/ffmpeg.exe"


def test_get_ffmpeg_path_scans_bundled_and_user_dirs(tmp_path, monkeypatch):
    exe_dir, user_dir = _patch_dirs(monkeypatch, tmp_path)
    # exe 目录没有 → 用户目录有
    (user_dir / "bin").mkdir(parents=True)
    (user_dir / "bin" / "ffmpeg.exe").write_bytes(b"x")
    assert get_ffmpeg_path("") == str(user_dir / "bin" / "ffmpeg.exe")

    # exe 目录也有 → 优先 exe 自带
    (exe_dir / "ffmpeg" / "bin").mkdir(parents=True)
    (exe_dir / "ffmpeg" / "bin" / "ffmpeg.exe").write_bytes(b"x")
    assert get_ffmpeg_path("") == str(exe_dir / "ffmpeg" / "bin" / "ffmpeg.exe")


def test_get_ffmpeg_path_returns_none_when_absent(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, tmp_path)
    assert get_ffmpeg_path("") is None
    assert get_ffmpeg_path(str(tmp_path / "nope")) is None


# ---------- verify_ffmpeg ----------

def _patch_run(monkeypatch, returncode=0, stdout=b"", stderr=b"", exc=None):
    def fake_run(cmd, **kwargs):
        if exc:
            raise exc
        return mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)
    monkeypatch.setattr(ffmpeg_tools.subprocess, "run", fake_run)


def test_verify_ffmpeg_accepts_real_ffmpeg(monkeypatch):
    _patch_run(monkeypatch, returncode=0, stdout=b"ffmpeg version 7.0 ...")
    assert verify_ffmpeg("C:/x/ffmpeg.exe") is True


def test_verify_ffmpeg_rejects_other_exe(monkeypatch):
    _patch_run(monkeypatch, returncode=0, stdout=b"notepad version 1.0")
    assert verify_ffmpeg("C:/x/notepad.exe") is False
    _patch_run(monkeypatch, returncode=1, stdout=b"ffmpeg version 7.0")
    assert verify_ffmpeg("C:/x/ffmpeg.exe") is False


def test_verify_ffmpeg_handles_errors(monkeypatch):
    _patch_run(monkeypatch, exc=OSError("not found"))
    assert verify_ffmpeg("C:/x/missing.exe") is False
    assert verify_ffmpeg("") is False
    assert verify_ffmpeg(None) is False
