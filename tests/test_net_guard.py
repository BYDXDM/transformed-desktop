# -*- coding: utf-8 -*-
"""net_guard 单测：协议/主机/IP 校验与重定向防护，getaddrinfo 全部 mock。"""
import socket
import urllib.request
from unittest import mock

import pytest

import net_guard
from net_guard import _assert_public_https, guarded_urlopen


def _addrinfo(ip, port=443):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


@pytest.mark.parametrize("url", [
    "http://example.com/x",          # 非 https
    "ftp://example.com/x",
    "https:///path/no-host",         # 缺主机名
    "not a url at all",
])
def test_rejects_bad_scheme_or_host(url):
    with pytest.raises(ValueError):
        _assert_public_https(url)


@pytest.mark.parametrize("ip", [
    "127.0.0.1",      # 环回
    "10.0.0.5",       # 私有
    "192.168.1.1",    # 私有
    "169.254.1.1",    # 链路本地
    "0.0.0.0",        # 未指定
])
def test_rejects_non_public_ips(monkeypatch, ip):
    monkeypatch.setattr(net_guard.socket, "getaddrinfo",
                        lambda host, port, type=None: _addrinfo(ip))
    with pytest.raises(ValueError, match="非公网地址"):
        _assert_public_https("https://example.com/x")


def test_accepts_public_ip(monkeypatch):
    monkeypatch.setattr(net_guard.socket, "getaddrinfo",
                        lambda host, port, type=None: _addrinfo("93.184.216.34"))
    _assert_public_https("https://example.com/x")  # 不抛即通过


def test_rejects_if_any_resolved_ip_is_private(monkeypatch):
    """解析出多个 IP 时只要有一个非公网就要拒绝（防止被导流内网）。"""
    infos = _addrinfo("93.184.216.34") + _addrinfo("10.0.0.5")
    monkeypatch.setattr(net_guard.socket, "getaddrinfo",
                        lambda host, port, type=None: infos)
    with pytest.raises(ValueError):
        _assert_public_https("https://example.com/x")


def test_guarded_urlopen_validates_then_delegates(monkeypatch):
    """guarded_urlopen 先做公网校验，再交给共享 opener；校验失败绝不发起请求。"""
    opened = []

    class _FakeOpener:
        def open(self, req, timeout=None):
            opened.append((req, timeout))
            return "response"

    monkeypatch.setattr(net_guard, "_OPENER", _FakeOpener())

    req = urllib.request.Request("https://example.com/a")
    assert guarded_urlopen(req, timeout=5) == "response"
    assert len(opened) == 1 and opened[0][1] == 5


def test_guarded_urlopen_blocks_before_opening(monkeypatch):
    opened = []

    class _FakeOpener:
        def open(self, req, timeout=None):
            opened.append(req)
            return "response"

    monkeypatch.setattr(net_guard, "_OPENER", _FakeOpener())
    with pytest.raises(ValueError):
        guarded_urlopen("http://example.com/a")  # 非 https，直接拦
    assert not opened


def test_redirect_handler_revalidates_target(monkeypatch):
    """重定向目标若指向内网，redirect_request 必须拒绝。"""
    handler = net_guard._GuardedRedirectHandler()
    with pytest.raises(ValueError):
        handler.redirect_request(None, None, 302, "found", {},
                                 "http://127.0.0.1/admin")
