# -*- coding: utf-8 -*-
"""bili_api 网络路径单测：urllib / guarded_urlopen / _api_get 全部 mock，零联网。"""
import json
import time
from urllib.parse import urlencode

import pytest

import bili_api
from bili_api import (
    _extract_bvid,
    check_foreign_access,
    parse_cookie_params,
    poll_login_qr,
    resolve_bilibili_media,
    write_netscape_cookies,
)


# ---------- 工具：假 HTTP 响应 ----------

class _FakeResponse:
    def __init__(self, payload, status=200):
        if isinstance(payload, (bytes, str)):
            self._body = payload if isinstance(payload, bytes) else payload.encode("utf-8")
        else:
            self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _install_urlopen(monkeypatch, script):
    """把 bili_api.guarded_urlopen 替换为按序取用的假响应。script 是列表/异常。"""
    calls = []

    def fake_open(req, timeout=None):
        calls.append(req.full_url)
        item = script.pop(0) if script else RuntimeError("unexpected request")
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(bili_api, "guarded_urlopen", fake_open)
    return calls


# ---------- BVID / AVID 提取 ----------

@pytest.mark.parametrize("url,expected", [
    ("https://www.bilibili.com/video/BV1ktMr6CEUF?p=1", "BV1ktMr6CEUF"),
    ("BV1ktMr6CEUF", "BV1ktMr6CEUF"),
    ("https://b23.tv/BV1ktMr6CEUF", "BV1ktMr6CEUF"),
    ("https://www.bilibili.com/video/av170001", "av170001"),
    ("AV170001", "av170001"),  # 大小写不敏感
])
def test_extract_bvid(url, expected):
    assert _extract_bvid(url) == expected


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=x",
    "随便一句话",
    "",
])
def test_extract_bvid_none(url):
    assert _extract_bvid(url) is None


# ---------- 直连解析 resolve_bilibili_media ----------

def _view_data(cid=111, pages=None):
    """_api_get 返回的是已解包的 data 字段。"""
    data = {"title": "测试标题", "cid": cid}
    if pages is not None:
        data["pages"] = pages
    return data


def _play_data(dash=None, durl=None):
    return {"dash": dash, "durl": durl}


def test_resolve_dash_returns_best_streams(monkeypatch):
    monkeypatch.setattr(bili_api, "_api_get", lambda url: (
        _view_data(cid=111) if "web-interface/view" in url else _play_data(dash={
            "video": [{"id": 64, "baseUrl": "http://cdn/low.m4s", "bandwidth": 100},
                      {"id": 80, "baseUrl": "http://cdn/high.m4s", "bandwidth": 900}],
            "audio": [{"baseUrl": "http://cdn/audio.m4s", "bandwidth": 320}],
        })))
    media = resolve_bilibili_media("https://www.bilibili.com/video/BV1ktMr6CEUF")
    assert media["kind"] == "dash"
    assert media["video_url"] == "http://cdn/high.m4s"  # 取带宽最大的流
    assert media["audio_url"] == "http://cdn/audio.m4s"
    assert media["title"] == "测试标题"
    assert media["quality"] == "80P"


def test_resolve_dash_prefer_audio(monkeypatch):
    monkeypatch.setattr(bili_api, "_api_get", lambda url: (
        _view_data(cid=111) if "web-interface/view" in url else _play_data(dash={
            "video": [{"id": 80, "baseUrl": "http://cdn/high.m4s", "bandwidth": 900}],
            "audio": [{"baseUrl": "http://cdn/audio.m4s", "bandwidth": 320}],
        })))
    media = resolve_bilibili_media("BV1ktMr6CEUF", prefer_audio=True)
    assert media["video_url"] == ""
    assert media["audio_url"] == "http://cdn/audio.m4s"
    assert media["quality"] == "音频"


def test_resolve_dash_uses_base_url_fallback_and_empty_audio(monkeypatch):
    """部分响应只有 base_url 字段；无音频流时 audio_url 为空串。"""
    monkeypatch.setattr(bili_api, "_api_get", lambda url: (
        _view_data(cid=111) if "web-interface/view" in url else _play_data(dash={
            "video": [{"id": 64, "base_url": "http://cdn/v.m4s", "bandwidth": 1}],
            "audio": None,
        })))
    media = resolve_bilibili_media("BV1ktMr6CEUF")
    assert media["video_url"] == "http://cdn/v.m4s"
    assert media["audio_url"] == ""
    assert media["quality"] == "64P"


def test_resolve_durl_fallback(monkeypatch):
    monkeypatch.setattr(bili_api, "_api_get", lambda url: (
        _view_data(cid=111) if "web-interface/view" in url else _play_data(
            durl=[{"url": "http://cdn/legacy.mp4"}])))
    media = resolve_bilibili_media("https://www.bilibili.com/video/av170001")
    assert media == {"kind": "durl", "title": "测试标题",
                     "media_url": "http://cdn/legacy.mp4", "quality": "mp4"}


def test_resolve_uses_first_page_cid_for_multi_part(monkeypatch):
    urls = []

    def fake_api(url):
        urls.append(url)
        return (_view_data(cid=999, pages=[{"cid": 222}, {"cid": 333}])
                if "web-interface/view" in url
                else _play_data(durl=[{"url": "u"}]))

    monkeypatch.setattr(bili_api, "_api_get", fake_api)
    resolve_bilibili_media("https://www.bilibili.com/video/BV1ktMr6CEUF")
    # 已知限制（审查 P3-8）：分 P 只取 pages[0] 的 cid
    assert "cid=222" in urls[-1]
    assert "bvid=BV1ktMr6CEUF" in urls[-1]


def test_resolve_api_errors(monkeypatch):
    monkeypatch.setattr(bili_api, "_api_get", lambda url: (
        _view_data(cid=111) if "web-interface/view" in url else _play_data()))
    with pytest.raises(RuntimeError, match="未返回可用媒体地址"):
        resolve_bilibili_media("BV1ktMr6CEUF")


def test_resolve_rejects_unrecognized_link():
    with pytest.raises(RuntimeError, match="无法从链接中识别"):
        resolve_bilibili_media("https://www.youtube.com/watch?v=x")


def test_resolve_missing_cid(monkeypatch):
    monkeypatch.setattr(bili_api, "_api_get", lambda url: {"code": 0, "data": {"title": "t"}})
    with pytest.raises(RuntimeError, match="未获取到视频 cid"):
        resolve_bilibili_media("BV1ktMr6CEUF")


def test_api_get_raises_on_nonzero_code(monkeypatch):
    monkeypatch.setattr(bili_api, "_BUVID_CACHE", {"buvid3": "cached"})
    _install_urlopen(monkeypatch, [_FakeResponse({"code": -404, "message": "啥都木有"})])
    with pytest.raises(RuntimeError, match="code=-404"):
        bili_api._api_get("https://api.bilibili.com/x")


# ---------- 扫码登录轮询 ----------

def _qr_payload(code, url=None, message=None):
    return {"code": 0, "data": {"code": code, "url": url or "", "message": message or ""}}


def test_poll_login_qr_success_parses_cookies(monkeypatch):
    login_url = ("https://passport.bilibili.com/h5-app/passport/login/crossDomain?"
                 + urlencode({"DedeUserID": "42", "SESSDATA": "sess,data",
                              "bili_jct": "jwt"}))
    _install_urlopen(monkeypatch, [_FakeResponse(_qr_payload(0, url=login_url))])
    code, cookies, msg = poll_login_qr("KEY")
    assert code == 0
    assert cookies["SESSDATA"] == "sess,data"
    assert cookies["DedeUserID"] == "42"
    assert msg == "登录成功"


def test_poll_login_qr_missing_sessdata(monkeypatch):
    login_url = "https://passport.bilibili.com/x?DedeUserID=42"
    _install_urlopen(monkeypatch, [_FakeResponse(_qr_payload(0, url=login_url))])
    code, cookies, msg = poll_login_qr("KEY")
    assert code == -1
    assert cookies is None
    assert "SESSDATA" in msg


@pytest.mark.parametrize("code,message", [
    (86038, "二维码已失效"),
    (86090, "已扫码未确认"),
    (86101, "未扫码"),
])
def test_poll_login_qr_pending_states(monkeypatch, code, message):
    _install_urlopen(monkeypatch, [_FakeResponse(_qr_payload(code, message=message))])
    got_code, cookies, msg = poll_login_qr("KEY")
    assert got_code == code
    assert cookies is None
    assert msg == message


def test_poll_login_qr_network_error(monkeypatch):
    _install_urlopen(monkeypatch, [OSError("conn reset")])
    code, cookies, msg = poll_login_qr("KEY")
    assert code == -1
    assert "conn reset" in msg


# ---------- 外网连通性检测（缓存 + 重试） ----------

@pytest.fixture
def fresh_foreign_cache(monkeypatch):
    monkeypatch.setattr(bili_api, "_FOREIGN_CACHE",
                        {"ts": 0.0, "ok": False, "reason": "", "ttl": 0})
    monkeypatch.setattr(bili_api.time, "sleep", lambda s: None)  # 重试间隔不真等


def test_foreign_access_cn_blocks(monkeypatch, fresh_foreign_cache):
    calls = _install_urlopen(
        monkeypatch, [_FakeResponse({"country": "CN", "ip": "1.2.3.4"})])
    ok, reason = check_foreign_access()
    assert ok is False
    assert "1.2.3.4" in reason and "中国" in reason
    assert len(calls) == 1  # 结果已缓存


def test_foreign_access_cache_hit_skips_network(monkeypatch, fresh_foreign_cache):
    calls = _install_urlopen(
        monkeypatch, [_FakeResponse({"country": "US", "ip": "8.8.8.8"})])
    ok1, _ = check_foreign_access()
    ok2, reason2 = check_foreign_access()  # TTL 内直接走缓存
    assert ok1 and ok2
    assert len(calls) == 1


def test_foreign_access_retries_once_then_youtube_fallback(monkeypatch, fresh_foreign_cache):
    """ipinfo 两次失败后改测 YouTube 直连：可达即视为可访问外网。"""
    calls = _install_urlopen(monkeypatch, [
        OSError("dns fail"), OSError("dns fail"),
        _FakeResponse(""),  # youtube 探测成功
    ])
    ok, reason = check_foreign_access()
    assert ok is True
    assert "YouTube" in reason
    assert len(calls) == 3


def test_foreign_access_all_failed(monkeypatch, fresh_foreign_cache):
    _install_urlopen(monkeypatch, [OSError("x"), OSError("x"), OSError("y")])
    ok, reason = check_foreign_access()
    assert ok is False
    assert "代理" in reason


def test_foreign_access_retry_sleeps_between_attempts(monkeypatch, fresh_foreign_cache):
    sleeps = []
    monkeypatch.setattr(bili_api.time, "sleep", lambda s: sleeps.append(s))
    _install_urlopen(monkeypatch, [OSError("x"), OSError("x"), OSError("y")])
    check_foreign_access()
    assert 2 in sleeps


# ---------- Cookie 落盘 ----------

def test_write_netscape_cookies_strips_injection(tmp_path):
    """值里夹带制表符/换行不得伪造出额外 cookie 行。"""
    p = tmp_path / "c.txt"
    write_netscape_cookies(p, {"SESSDATA": "a\tb\nc", "\r\nEVIL": "x=1", "": "skip-me"})
    lines = p.read_text(encoding="utf-8").splitlines()
    cookie_lines = [l for l in lines if not l.startswith("#")]
    assert len(cookie_lines) == 2  # 空名被跳过；带换行的名清洗后仍是一条
    for line in cookie_lines:
        assert line.count("\t") == 6  # Netscape 固定 7 列，无注入列


def test_parse_cookie_params_drops_empty_values():
    url = "https://x/?a=1&b=&c=2"
    assert parse_cookie_params(url) == {"a": "1", "c": "2"}


def test_buvid3_caching(monkeypatch):
    monkeypatch.setattr(bili_api, "_BUVID_CACHE", {"buvid3": None})
    monkeypatch.setattr(bili_api, "_get_buvid3", lambda: "real-buvid")
    assert bili_api.get_buvid3_cached() == "real-buvid"
    # 第二次直接命中缓存，不再请求
    monkeypatch.setattr(bili_api, "_get_buvid3",
                        lambda: (_ for _ in ()).throw(AssertionError("network!")))
    assert bili_api.get_buvid3_cached() == "real-buvid"


def test_wait_login_qr_success_first_poll(monkeypatch):
    monkeypatch.setattr(bili_api, "_POLL_INTERVAL", 0.0)
    monkeypatch.setattr(bili_api, "poll_login_qr", lambda key: (0, {"SESSDATA": "s"}, "登录成功"))
    ok, cookies, msg = bili_api.wait_login_qr("KEY")
    assert ok and cookies["SESSDATA"] == "s"


def test_wait_login_qr_expired(monkeypatch):
    monkeypatch.setattr(bili_api, "_POLL_INTERVAL", 0.0)
    monkeypatch.setattr(bili_api, "poll_login_qr", lambda key: (86038, None, "过期"))
    ok, cookies, msg = bili_api.wait_login_qr("KEY")
    assert not ok and "过期" in msg


def test_wait_login_qr_stop_event_cancels(monkeypatch):
    stop = type("E", (), {"is_set": lambda self: True})()
    ok, cookies, msg = bili_api.wait_login_qr("KEY", stop_event=stop)
    assert not ok and msg == "已取消"


def test_wait_login_qr_timeout(monkeypatch):
    monkeypatch.setattr(bili_api, "_POLL_INTERVAL", 0.0)
    monkeypatch.setattr(bili_api, "_POLL_TIMEOUT", 0.0)
    monkeypatch.setattr(time, "time", lambda: 100.0)
    ok, _, msg = bili_api.wait_login_qr("KEY")
    assert not ok and "超时" in msg
