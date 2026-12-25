# -*- coding: utf-8 -*-
"""B站相关网络功能：外网连通性检测、歌曲搜索、扫码登录与 Cookie 管理。"""
import base64
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request as _urlreq
from pathlib import Path

from app_common import Logger, _validated_output_file
from net_guard import guarded_urlopen

# B站登录凭据（仅保存在本机）：json 为主存储（Windows 上经 DPAPI 加密，
# 绑定当前用户账户，拷走文件也解不开）；netscape 明文仅在 yt-dlp 下载时
# 临时生成、用完即删，不再长期落盘。
BILI_COOKIES_FILE = (Path.home() / ".transformed_cookies.json").resolve()
# 旧版本长期落盘的明文 cookiefile 路径：仅用于迁移清理与退出登录删除
BILI_COOKIEFILE = (Path.home() / ".transformed_cookies.txt").resolve()

_DPAPI_ENTROPY = b"transformed-bili-cookies-v1"

_FOREIGN_CACHE = {"ts": 0.0, "ok": False, "reason": "", "ttl": 0}
_FOREIGN_CACHE_TTL = 600  # 成功结果缓存 10 分钟，避免每个外网任务都等 5 秒探测
_FOREIGN_FAIL_TTL = 30    # 失败只缓存 30 秒：代理出口轮换的瞬时抖动不该封禁外网下载 10 分钟


def check_foreign_access():
    """检测当前网络能否访问外网(YouTube等)。返回 (bool, 信息)
    - 能访问外网: (True, 描述)
    - 不能(需代理): (False, 原因描述)

    代理出口（如 WARP）会轮换、间歇性抖动：探测失败先重试一次再下结论，
    且失败只短缓存，避免一次抖动导致外网下载被"需要代理"挡住 10 分钟。
    """
    now = time.time()
    if now - _FOREIGN_CACHE["ts"] < _FOREIGN_CACHE["ttl"]:
        return _FOREIGN_CACHE["ok"], _FOREIGN_CACHE["reason"]

    result = None
    for attempt in (1, 2):
        # 通过 ipinfo 获取出口 IP 归属地
        try:
            req = _urlreq.Request("https://ipinfo.io/json",
                                 headers={"User-Agent": "Mozilla/5.0"})
            with guarded_urlopen(req, timeout=5) as r:
                data = json.loads(r.read().decode())
                country = data.get("country", "")
                ip = data.get("ip", "?")
                if country == "CN":
                    result = (False, f"当前 IP({ip})归属中国，直连外网受限，下载 YouTube/X 需代理")
                else:
                    result = (True, f"当前 IP({ip}) 非中国归属，可访问外网")
                break
        except Exception:
            if attempt == 1:
                time.sleep(2)
                continue
            # ipinfo 两次都连不上，尝试直接测 youtube 连通性
            try:
                req = _urlreq.Request("https://www.youtube.com",
                                     headers={"User-Agent": "Mozilla/5.0"})
                with guarded_urlopen(req, timeout=5) as r:
                    result = (True, "可访问外网(YouTube可达)")
            except Exception:
                result = (False, "无法访问外网(YouTube不可达)，可能需要代理")

    _FOREIGN_CACHE.update({"ts": now, "ok": result[0], "reason": result[1],
                           "ttl": _FOREIGN_CACHE_TTL if result[0] else _FOREIGN_FAIL_TTL})
    return result


_BUVID_CACHE = {"buvid3": None}


def get_buvid3_cached():
    """获取真实 buvid3（会话级缓存）；失败返回 None"""
    if _BUVID_CACHE["buvid3"]:
        return _BUVID_CACHE["buvid3"]
    buvid = _get_buvid3()
    if buvid:
        _BUVID_CACHE["buvid3"] = buvid
    return buvid


def _get_buvid3():
    """从 B 站指纹接口获取真实 buvid3（硬编码假值会被 412 风控拦截）"""
    try:
        req = _urlreq.Request(
            "https://api.bilibili.com/x/frontend/finger/spi",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            })
        with guarded_urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
        b_3 = (data.get("data") or {}).get("b_3", "")
        if b_3:
            return b_3
    except Exception as e:
        Logger.log(f"获取 buvid3 失败: {e}")
    return None


def search_bilibili_song(query):
    """从 B 站搜索视频（歌曲），返回第一个结果的视频链接；无结果返回 None。
    用 B 站官方搜索接口（免签）。先获取真实 buvid3 再请求，绕过 412 风控。"""
    results = search_bilibili_songs(query, limit=1)
    return results[0]["url"] if results else None


def search_bilibili_songs(query, limit=6):
    """从 B 站搜索视频（歌曲），返回结果列表 [{bvid, title, author, duration, url}]。
    自动过滤翻唱、伴奏、纯音乐等非原唱结果。"""
    results = []
    try:
        enc = urllib.parse.quote(query)
        buvid3 = get_buvid3_cached()
        cookie = f"buvid3={buvid3}" if buvid3 else "buvid3=infoc"
        req = _urlreq.Request(
            f"https://api.bilibili.com/x/web-interface/search/type?search_type=video&keyword={enc}",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": "https://www.bilibili.com/",
                "Cookie": cookie,
            })
        with guarded_urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
        if data.get("code") != 0:
            Logger.log(f"B站搜索被拒 code={data.get('code')}: {data.get('message','')}")
            return results
        raw = data.get("data", {}).get("result", [])
        # 过滤关键词
        skip_kw = ("翻唱", "cover", "伴奏", "纯音乐", "inst", "karaoke", "MV", "现场", "live")
        for item in raw:
            if not isinstance(item, dict) or item.get("type") != "video":
                continue
            bvid = item.get("bvid", "")
            if not bvid:
                continue
            title = re.sub(r"</?em[^>]*>", "", item.get("title", "")).strip()
            author = item.get("author", "")
            duration = item.get("duration", "")
            # 过滤非原唱
            tl = title.lower()
            if any(kw in tl for kw in skip_kw):
                continue
            results.append({
                "bvid": bvid,
                "title": title,
                "author": author,
                "duration": duration,
                "url": f"https://www.bilibili.com/video/{bvid}",
            })
            if len(results) >= limit:
                break
        Logger.log(f"B站搜索 '{query}' → {len(results)} 条结果")
    except Exception as e:
        Logger.log(f"B站搜索异常: {e}")
    return results


# ===== 扫码登录 =====

def generate_login_qr():
    """生成 B 站登录二维码。返回 (qrcode_key, qr_url)；失败返回 (None, None)"""
    try:
        req = _urlreq.Request(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/generate",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                     "Referer": "https://passport.bilibili.com/"})
        with guarded_urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
        if data.get("code") != 0:
            return None, None
        d = data.get("data") or {}
        return d.get("qrcode_key"), d.get("url")
    except Exception as e:
        Logger.log(f"生成登录二维码失败: {e}")
        return None, None


def parse_cookie_params(url):
    """从跨域登录 URL 的查询参数中解析 Cookie 键值对"""
    try:
        query = urllib.parse.urlsplit(str(url)).query
        return {k: v[0] for k, v in urllib.parse.parse_qs(query).items() if v}
    except Exception:
        return {}


def poll_login_qr(qrcode_key):
    """轮询二维码登录状态。
    返回 (code, cookies_dict_or_None, message)；
    code=0 表示成功，cookies 已解析；86038 已过期；86090 已扫码未确认；86101 等待扫码。"""
    try:
        enc = urllib.parse.quote(str(qrcode_key))
        req = _urlreq.Request(
            f"https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key={enc}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                     "Referer": "https://passport.bilibili.com/"})
        with guarded_urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
        d = data.get("data") or {}
        code = int(d.get("code", data.get("code", -1)))
        if code == 0:
            cookies = parse_cookie_params(d.get("url") or "")
            if not cookies.get("SESSDATA"):
                return -1, None, "登录响应中缺少 SESSDATA"
            return 0, cookies, "登录成功"
        return code, None, str(d.get("message") or data.get("message") or "")
    except Exception as e:
        Logger.log(f"轮询二维码状态失败: {e}")
        return -1, None, str(e)


def write_netscape_cookies(path, cookies, domain=".bilibili.com"):
    """把 Cookie 字典写成 Netscape 格式（yt-dlp cookiefile 要求）"""
    lines = ["# Netscape HTTP Cookie File",
             "# 由 transformed 生成，请勿外传（等同登录凭据）"]
    for name, value in cookies.items():
        # 值里若有制表符/换行，会伪造出额外的 cookie 行（凭据文件被注入或损坏）
        safe_name = str(name).replace("\t", "").replace("\r", "").replace("\n", "")
        safe_value = str(value).replace("\t", "").replace("\r", "").replace("\n", "")
        if not safe_name:
            continue
        lines.append(f"{domain}\tTRUE\t/\tFALSE\t0\t{safe_name}\t{safe_value}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _dpapi_crypt(data, encrypt):
    """Windows DPAPI 加/解密（ctypes 调 crypt32，纯标准库）。

    密文绑定当前 Windows 用户账户：文件被拷到其他机器/账户无法解密。
    非 Windows 或调用失败返回 None，调用方回退到明文+权限收紧。
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]

        def _blob(raw):
            buf = ctypes.create_string_buffer(raw, len(raw))
            return DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_blob, _in_buf = _blob(data)
        entropy_blob, _ent_buf = _blob(_DPAPI_ENTROPY)
        out_blob = DATA_BLOB()
        func = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
        # CRYPTPROTECT_UI_FORBIDDEN=0x1：绝不弹 UI（后台线程调用）
        ok = func(ctypes.byref(in_blob), None, ctypes.byref(entropy_blob),
                  None, None, 0x1, ctypes.byref(out_blob))
        if not ok:
            return None
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return None


def _write_private(path, text):
    """以仅本人可读写（0600）的方式写文件，避免明文凭据短暂以默认权限落盘。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(path, 0o600)  # 文件已存在时 os.open 的 mode 不生效，补一次收紧
    except Exception:
        pass


def save_bili_cookies(cookies):
    """保存登录凭据到主目录 json：Windows 上 DPAPI 加密，非 Windows 明文+0600。

    不再长期写 netscape 明文（yt-dlp 用时临时生成）；旧版遗留的明文
    cookiefile 在此一并删除，消除明文残留。
    """
    target = _validated_output_file(BILI_COOKIES_FILE, BILI_COOKIES_FILE.parent)
    plain = json.dumps(cookies, ensure_ascii=False).encode("utf-8")
    cipher = _dpapi_crypt(plain, encrypt=True)
    if cipher is not None:
        payload = {"v": 1, "dpapi": base64.b64encode(cipher).decode("ascii")}
    else:
        payload = cookies
    _write_private(target, json.dumps(payload, indent=2, ensure_ascii=False))
    try:
        _validated_output_file(BILI_COOKIEFILE, BILI_COOKIEFILE.parent).unlink(missing_ok=True)
    except Exception:
        pass


def load_bili_cookies():
    """读取登录凭据 dict；未登录/损坏返回 {}。

    兼容旧版明文 json：读到后自动迁移为加密存储（Windows）并删除
    旧明文 cookiefile。
    """
    try:
        data = json.loads(BILI_COOKIES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    if "dpapi" in data:
        try:
            cipher = base64.b64decode(str(data["dpapi"]), validate=True)
        except Exception:
            return {}
        plain = _dpapi_crypt(cipher, encrypt=False)
        if plain is None:
            return {}
        try:
            cookies = json.loads(plain.decode("utf-8"))
        except Exception:
            return {}
        return cookies if isinstance(cookies, dict) else {}
    # 旧版明文：迁移（加密重写 + 删明文 cookiefile），失败也不影响本次使用
    try:
        save_bili_cookies(data)
    except Exception:
        pass
    return data


def materialize_bili_cookiefile():
    """为 yt-dlp 临时生成 netscape 明文 cookiefile，返回 Path；未登录返回 None。

    调用方用完必须删除该文件。文件以 0600 创建在系统临时目录。
    """
    cookies = load_bili_cookies()
    if not cookies:
        return None
    fd, name = tempfile.mkstemp(prefix="transformed-cookies-", suffix=".txt")
    os.close(fd)
    path = Path(name)
    try:
        write_netscape_cookies(path, cookies)
        os.chmod(path, 0o600)
    except Exception:
        path.unlink(missing_ok=True)
        return None
    return path


def persist_login_cookies(ok, cookies, save_fn=None):
    """扫码登录结果落盘。返回 (success, error_message)；非成功结果不写盘。"""
    if not ok:
        return False, ""
    if not isinstance(cookies, dict) or not cookies.get("SESSDATA"):
        return False, "登录响应缺少有效 SESSDATA"
    try:
        (save_fn or save_bili_cookies)(cookies)
    except Exception as e:
        return False, f"保存登录凭据失败: {e}"
    return True, ""


def bili_cookies_exist():
    return bool(load_bili_cookies())


def bili_logout():
    for p in (BILI_COOKIES_FILE, BILI_COOKIEFILE):
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass


def bili_user_id():
    """读取已登录的 DedeUserID（未登录返回空串）"""
    return str(load_bili_cookies().get("DedeUserID") or "")


_POLL_INTERVAL = 2.0
_POLL_TIMEOUT = 180.0


def wait_login_qr(qrcode_key, status_cb=None, stop_event=None):
    """阻塞轮询直到登录成功/过期/超时。返回 (ok, cookies, message)。
    status_cb(message) 用于透出中间状态；stop_event 置位时中止。"""
    deadline = time.time() + _POLL_TIMEOUT
    while time.time() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False, None, "已取消"
        code, cookies, msg = poll_login_qr(qrcode_key)
        if code == 0:
            return True, cookies, "登录成功"
        if code == 86038:
            return False, None, "二维码已过期，请重新获取"
        if code == 86090:
            status_cb and status_cb("已扫码，请在手机上确认…")
        elif code == 86101:
            status_cb and status_cb("等待扫码…")
        time.sleep(_POLL_INTERVAL)
    return False, None, "二维码超时，请重试"


# ===== 直连解析（绕过网页 412 风控，与移动端同方案） =====

def _extract_bvid(url):
    m = re.search(r"(BV[0-9A-Za-z]{10})", str(url))
    if m:
        return m.group(1)
    m = re.search(r"av(\d+)", str(url), re.IGNORECASE)
    if m:
        return "av" + m.group(1)
    return None


def _bili_cookie_header():
    """API 请求用 Cookie：buvid3 + 登录凭据（如有）"""
    parts = ["buvid3=%s" % (get_buvid3_cached() or "infoc")]
    data = load_bili_cookies()
    for k in ("SESSDATA", "bili_jct", "DedeUserID"):
        if data.get(k):
            parts.append("%s=%s" % (k, data[k]))
    return "; ".join(parts)


def _api_get(url):
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36"),
        "Referer": "https://www.bilibili.com/",
        "Cookie": _bili_cookie_header(),
    }
    req = _urlreq.Request(url, headers=headers)
    with guarded_urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    if data.get("code") != 0:
        raise RuntimeError("B站接口返回 code=%s: %s" % (data.get("code"), data.get("message", "")))
    return data.get("data") or {}


def resolve_bilibili_media(url, prefer_audio=False):
    """绕过网页 412：直接走 view/playurl API 解析媒体直链。

    返回 dict：
      kind="dash": video_url / audio_url（可能为空串）/ title / quality
      kind="durl": media_url / title
    解析失败抛 RuntimeError。
    """
    bvid = _extract_bvid(url)
    if not bvid:
        raise RuntimeError("无法从链接中识别 B站视频 ID")
    is_bv = bvid.startswith("BV")
    info = _api_get("https://api.bilibili.com/x/web-interface/view?%s=%s"
                    % ("bvid" if is_bv else "aid", bvid[2:] if not is_bv else bvid))
    title = str(info.get("title") or "bilibili")
    cid = info.get("cid")
    pages = info.get("pages") or []
    if pages and pages[0].get("cid"):
        cid = pages[0]["cid"]
    if not cid:
        raise RuntimeError("未获取到视频 cid")

    play = _api_get("https://api.bilibili.com/x/player/playurl?%s=%s&cid=%s&qn=64&fnval=16"
                    % ("bvid" if is_bv else "avid", bvid[2:] if not is_bv else bvid, cid))
    dash = play.get("dash") or {}
    durl = play.get("durl") or []

    def _best(streams):
        return max(streams, key=lambda s: (s.get("bandwidth") or 0)) if streams else None

    def _u(stream):
        return (stream or {}).get("baseUrl") or (stream or {}).get("base_url") or ""

    if dash.get("video"):
        video = _best(dash.get("video"))
        audio = _best(dash.get("audio"))
        if prefer_audio and audio:
            return {"kind": "dash", "title": title, "video_url": "",
                    "audio_url": _u(audio), "quality": "音频"}
        return {"kind": "dash", "title": title,
                "video_url": _u(video),
                "audio_url": _u(audio) if audio else "",
                "quality": "%dP" % ((video or {}).get("id") or 0) if video else ""}
    if durl:
        return {"kind": "durl", "title": title,
                "media_url": durl[0].get("url", ""), "quality": "mp4"}
    raise RuntimeError("playurl 未返回可用媒体地址")
