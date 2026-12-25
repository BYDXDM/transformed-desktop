# -*- coding: utf-8 -*-
"""B站凭据存储：DPAPI 加密、旧明文迁移、临时 cookiefile、权限收紧。"""
import json
import os
import stat
import sys

import pytest

import bili_api


def test_persist_login_cookies_success_calls_saver():
    saved = []
    ok, err = bili_api.persist_login_cookies(
        True, dict(COOKIES), save_fn=lambda c: saved.append(c))
    assert ok is True and err == ""
    assert saved == [COOKIES]


def test_persist_login_cookies_failure_does_not_save():
    called = []
    ok, err = bili_api.persist_login_cookies(
        False, None, save_fn=lambda c: called.append(c))
    assert ok is False and called == []


def test_persist_login_cookies_missing_sessdata_rejected():
    called = []
    ok, err = bili_api.persist_login_cookies(
        True, {"bili_jct": "x"}, save_fn=lambda c: called.append(c))
    assert ok is False and "SESSDATA" in err and called == []


def test_persist_login_cookies_saver_exception_reported():
    def boom(c):
        raise OSError("disk full")
    ok, err = bili_api.persist_login_cookies(True, dict(COOKIES), save_fn=boom)
    assert ok is False and "保存登录凭据失败" in err

COOKIES = {"SESSDATA": "secret-value", "bili_jct": "csrf", "DedeUserID": "42"}


def _fake_dpapi(monkeypatch):
    """用可逆变换模拟 DPAPI（真实 DPAPI 只能在 Windows 上验证）。"""
    monkeypatch.setattr(
        bili_api, "_dpapi_crypt",
        lambda data, encrypt: data[::-1] if encrypt else data[::-1])


def test_save_encrypted_roundtrip(monkeypatch):
    _fake_dpapi(monkeypatch)
    bili_api.save_bili_cookies(COOKIES)
    raw = bili_api.BILI_COOKIES_FILE.read_text(encoding="utf-8")
    assert "secret-value" not in raw
    assert json.loads(raw)["v"] == 1
    assert bili_api.load_bili_cookies() == COOKIES
    assert bili_api.bili_user_id() == "42"
    assert bili_api.bili_cookies_exist()


def test_save_without_dpapi_plaintext_0600(monkeypatch):
    monkeypatch.setattr(bili_api, "_dpapi_crypt", lambda data, encrypt: None)
    bili_api.save_bili_cookies(COOKIES)
    assert bili_api.load_bili_cookies() == COOKIES
    if sys.platform != "win32":
        mode = stat.S_IMODE(os.stat(bili_api.BILI_COOKIES_FILE).st_mode)
        assert mode == 0o600


def test_legacy_plaintext_migrates_and_removes_cookiefile(monkeypatch):
    _fake_dpapi(monkeypatch)
    bili_api.BILI_COOKIES_FILE.write_text(json.dumps(COOKIES), encoding="utf-8")
    bili_api.BILI_COOKIEFILE.write_text("SESSDATA\tsecret-value\n", encoding="utf-8")
    assert bili_api.load_bili_cookies() == COOKIES
    raw = bili_api.BILI_COOKIES_FILE.read_text(encoding="utf-8")
    assert "secret-value" not in raw
    assert not bili_api.BILI_COOKIEFILE.exists()


def test_save_removes_legacy_cookiefile(monkeypatch):
    _fake_dpapi(monkeypatch)
    bili_api.BILI_COOKIEFILE.write_text("plaintext", encoding="utf-8")
    bili_api.save_bili_cookies(COOKIES)
    assert not bili_api.BILI_COOKIEFILE.exists()


def test_load_missing_or_corrupt():
    assert bili_api.load_bili_cookies() == {}
    bili_api.BILI_COOKIES_FILE.write_text("{not json", encoding="utf-8")
    assert bili_api.load_bili_cookies() == {}
    assert not bili_api.bili_cookies_exist()


def test_load_undecryptable_returns_empty(monkeypatch):
    _fake_dpapi(monkeypatch)
    bili_api.save_bili_cookies(COOKIES)
    monkeypatch.setattr(bili_api, "_dpapi_crypt", lambda data, encrypt: None)
    assert bili_api.load_bili_cookies() == {}


def test_materialize_cookiefile(monkeypatch):
    _fake_dpapi(monkeypatch)
    assert bili_api.materialize_bili_cookiefile() is None
    bili_api.save_bili_cookies(COOKIES)
    path = bili_api.materialize_bili_cookiefile()
    try:
        assert path is not None and path.exists()
        text = path.read_text(encoding="utf-8")
        assert "SESSDATA\tsecret-value" in text
        if sys.platform != "win32":
            assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def test_logout_removes_both(monkeypatch):
    _fake_dpapi(monkeypatch)
    bili_api.save_bili_cookies(COOKIES)
    bili_api.BILI_COOKIEFILE.write_text("plaintext", encoding="utf-8")
    bili_api.bili_logout()
    assert not bili_api.BILI_COOKIES_FILE.exists()
    assert not bili_api.BILI_COOKIEFILE.exists()
