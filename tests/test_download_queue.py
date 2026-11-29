# -*- coding: utf-8 -*-
"""main.py 调度逻辑单测：用 App.__new__ 造裸实例（不建 Tk 窗口），
网络/子进程/yt-dlp 全部 mock，文件落盘走 tmp_path。"""
import threading
from pathlib import Path

import pytest

import bili_api
import converters
import main
from app_common import History, sanitize_windows_filename
from main import App
from ui_helpers import UiProgressEventQueue


# ---------- 假对象 ----------

class _FakeText:
    """tk.Text 最小替身。"""

    def __init__(self, content=""):
        self._content = content

    def get(self, start, end=None):
        return self._content + "\n"

    def delete(self, start, end=None):
        self._content = ""

    def insert(self, pos, text):
        self._content += text

    def config(self, **kw):
        self.last_config = kw

    def see(self, pos):
        pass


class _FakeWidget:
    def __init__(self):
        self.calls = []

    def config(self, **kw):
        self.calls.append(kw)

    def stop(self):
        self.calls.append({"_stop": True})

    def start(self, interval=None):
        self.calls.append({"_start": interval})


class _FakeStrVar:
    def __init__(self, value):
        self._value = value

    def get(self):
        return self._value


# ---------- 裸 App 工厂 ----------

def _bare_app(**attrs):
    app = App.__new__(App)
    app._ui_thread_id = threading.get_ident()   # _run_on_ui 内联执行，不开真线程
    app._ui_closing = False
    app._progress_events = UiProgressEventQueue()
    app._theme = "deep"
    for key, value in attrs.items():
        setattr(app, key, value)
    return app


def _make_item(uid, status="waiting", url=None, is_mp3=False):
    return {"uid": uid, "url": url or "https://www.bilibili.com/video/BV1ktMr6CEUF",
            "is_mp3": is_mp3, "status": status, "name": url or "旧名",
            "error": "", "progress": ""}


def _queue_app(items, **attrs):
    return _bare_app(dl_queue_lock=threading.Lock(), dl_queue=items,
                     _active_workers=1, status=_FakeWidget(),
                     _queue_refresh_tree=lambda: None, **attrs)


# ---------- 格式判断 _should_skip ----------

@pytest.mark.parametrize("conv,file,expected", [
    ("epub", "a.epub", None),            # 正常转换
    ("epub", "a.txt", "target"),         # 已是目标格式
    ("epub", "a.mp4", "unrelated"),      # 与本类无关
    ("mp4", "a.mp4", None),
    ("mp4", "a.mkv", None),              # 视频族源格式均可
    ("mp4", "a.webm", None),
    ("mp4", "a.mp3", "target"),
    ("mp4", "a.epub", "unrelated"),
    ("webp", "a.webp", None),
    ("webp", "a.png", None),
    ("webp", "a.gif", None),
    ("webp", "a.jpg", "target"),
    ("webp", "a.jpeg", "target"),
    ("webp", "a.txt", "unrelated"),
    ("epub", "A.EPUB", None),            # 大小写不敏感
])
def test_should_skip(conv, file, expected):
    app = _bare_app()
    assert app._should_skip(conv, file) == expected


# ---------- URL 文本框提取 ----------

def test_get_urls_from_text_placeholder_returns_empty():
    app = _bare_app(url_text=_FakeText("占位符"), _url_placeholder="占位符",
                    _url_placeholder_active=True)
    assert app._get_urls_from_text() == []


def test_get_urls_from_text_dedup_and_strip():
    app = _bare_app(url_text=_FakeText(" https://a.com/1 \n\nhttps://a.com/1\nb23.tv/x"),
                    _url_placeholder="占位符", _url_placeholder_active=False)
    assert app._get_urls_from_text() == ["https://a.com/1", "b23.tv/x"]


def test_get_urls_from_text_placeholder_text_is_never_a_link():
    """双保险：即使 active 标志丢失，内容等于占位符文字也不能当成链接。"""
    app = _bare_app(url_text=_FakeText("粘贴视频链接，每行一个"),
                    _url_placeholder="粘贴视频链接，每行一个", _url_placeholder_active=False)
    assert app._get_urls_from_text() == []


# ---------- 入队调度 _enqueue_urls ----------

def _enqueue_app(queue=None, dl_type="mp4", text=""):
    return _queue_app(queue if queue is not None else [],
                      url_text=_FakeText(text), _url_placeholder="占位符",
                      _url_placeholder_active=False, dl_type=_FakeStrVar(dl_type),
                      _uid_seq=0, max_parallel=2)


def test_enqueue_urls_adds_and_resets_input():
    app = _enqueue_app(text="https://a.com/1\nBV1ktMr6CEUF")
    added, skipped = app._enqueue_urls()
    assert (added, skipped) == (2, 0)
    # 入队保存原文（BV 号等在真正下载时才经 _prepare_url 归一化）
    assert [it["url"] for it in app.dl_queue] == [
        "https://a.com/1", "BV1ktMr6CEUF"]
    assert all(it["status"] == "waiting" for it in app.dl_queue)
    assert all(it["is_mp3"] is False for it in app.dl_queue)
    assert app._uid_seq == 2
    # 输入框清空并恢复占位符
    assert app._url_placeholder_active is True


def test_enqueue_urls_mp3_flag_propagates():
    app = _enqueue_app(dl_type="mp3", text="https://a.com/1")
    added, _ = app._enqueue_urls()
    assert added == 1
    assert app.dl_queue[0]["is_mp3"] is True


def test_enqueue_urls_dedup_against_active_items_only():
    """waiting/retrying/downloading 会去重；failed/done 不拦二次入队。"""
    items = [_make_item(1, "waiting", url="https://a.com/1"),
             _make_item(2, "downloading", url="https://b.com/2"),
             _make_item(3, "failed", url="https://c.com/3"),
             _make_item(4, "done", url="https://d.com/4")]
    n0 = len(items)
    app = _enqueue_app(queue=items, text="https://a.com/1\nhttps://c.com/3\nhttps://d.com/4")
    added, skipped = app._enqueue_urls()
    assert (added, skipped) == (2, 1)
    # failed/done 的两条被重新入队（追加在尾部）；waiting/downloading 去重跳过
    assert {it["url"] for it in app.dl_queue[n0:]} == {
        "https://c.com/3", "https://d.com/4"}


def test_enqueue_urls_empty_input_returns_zero():
    app = _enqueue_app(text="")
    assert app._enqueue_urls() == (0, 0)


# ---------- 开始下载入口 ----------

def test_start_dl_without_new_urls_toasts_hint():
    app = _enqueue_app(text="")
    toasts = []
    app.show_toast = lambda title, msg, level="info", **kw: toasts.append((title, level))
    app._start_dl()
    assert toasts == [("提示", "warning")]


def test_start_dl_with_new_urls_updates_status():
    app = _enqueue_app(text="https://a.com/1")
    app.show_toast = lambda *a, **k: None
    app._start_dl()
    assert "已添加 1 个链接" in app.status.calls[-1]["text"]


def test_start_queue_without_work_toasts_hint():
    app = _enqueue_app(text="")
    toasts = []
    app.show_toast = lambda title, msg, level="info", **kw: toasts.append(title)
    app._start_queue()
    assert toasts == ["提示"]


def test_start_queue_with_waiting_work_starts_workers():
    app = _enqueue_app(queue=[_make_item(1, "waiting")], text="")
    started = []
    app._ensure_workers = lambda: started.append(True)
    app._start_queue()
    assert started == [True]


# ---------- worker 调度 ----------

def test_queue_worker_claims_waiting_items_and_exits():
    picked = []

    def fake_dl(item):
        picked.append(item["uid"])
        item["status"] = "done"

    items = [_make_item(1, "waiting"), _make_item(2, "failed"), _make_item(3, "done")]
    app = _queue_app(items, _do_dl_item=fake_dl)
    app._queue_worker()
    assert picked == [1]  # failed/done 不会被领取
    assert items[0]["status"] == "done"
    assert app._active_workers == 0  # 空队列退出并归还并发位
    assert "队列下载完成" in app.status.calls[-1]["text"]


def test_queue_worker_marks_failed_on_exception():
    def fake_dl(item):
        raise RuntimeError("boom")

    items = [_make_item(1, "waiting")]
    app = _queue_app(items, _do_dl_item=fake_dl)
    app._queue_worker()
    assert items[0]["status"] == "failed"
    assert items[0]["error"] == "boom"


def test_queue_worker_picks_retrying_items_too():
    picked = []
    app = _queue_app([_make_item(1, "retrying")],
                     _do_dl_item=lambda item: picked.append(item["uid"])
                     or item.update(status="done"))
    app._queue_worker()
    assert picked == [1]


# ---------- 缺依赖分支 ----------

def test_do_dl_item_fails_fast_without_ytdlp(monkeypatch):
    monkeypatch.setattr(main, "HAS_YTDLP", False)
    item = _make_item(9)
    toasts = []
    app = _queue_app([item], _dl_pcts={}, _dl_pcts_lock=threading.Lock(),
                     show_toast=lambda t, m, level="info", **kw: toasts.append(t))
    app._do_dl_item(item)
    assert item["status"] == "failed"
    assert "yt-dlp" in item["error"]
    assert toasts == ["缺少依赖"]
    assert app._dl_pcts == {}  # 进度表已清理，不留幽灵进度


# ---------- 瞬时网络错误识别 ----------

@pytest.mark.parametrize("err,expected", [
    ("ProxyError: cannot connect", True),
    ("ConnectionResetError(10054)", True),
    ("unable to download video data: timeout", True),
    ("[WinError 10060] 连接超时", True),
    ("Temporary failure in name resolution", True),
    ("HTTP Error 404: Not Found", False),
    ("is not a valid URL", False),
    ("Unsupported URL", False),
])
def test_is_transient_net_error(err, expected):
    assert App._is_transient_net_error(err) is expected


# ---------- yt-dlp 下载路径（mock yt_dlp 模块） ----------

class _FakeYoutubeDL:
    """yt_dlp.YoutubeDL 替身：按 scripts 顺序抛错/返回，记录 opts 供断言。"""
    scripts = []
    instances = []

    def __init__(self, opts):
        self.opts = opts
        _FakeYoutubeDL.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        self.url = url
        script = _FakeYoutubeDL.scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        return script

    def prepare_filename(self, info):
        out_dir = self.opts["outtmpl"].split("%(")[0]
        return str(Path(out_dir) / ("%s.%s" % (info["title"], info.get("ext", "mp4"))))


class _FakeYtdlpModule:
    """带 YoutubeDL 属性的模块替身（main.yt_dlp.YoutubeDL(...) 调用形态）。"""
    YoutubeDL = _FakeYoutubeDL


@pytest.fixture
def fake_ytdlp(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "yt_dlp", _FakeYtdlpModule)
    monkeypatch.setattr(main, "BILI_COOKIEFILE", tmp_path / "no-cookies.txt")
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    _FakeYoutubeDL.scripts = []
    _FakeYoutubeDL.instances = []
    return _FakeYoutubeDL


def _ytdlp_app(tmp_path, **attrs):
    attrs.setdefault("output_dir", str(tmp_path / "out"))
    Path(attrs["output_dir"]).mkdir(exist_ok=True)
    attrs.setdefault("_ffmpeg", lambda: None)
    attrs.setdefault("_dl_pcts", {})
    attrs.setdefault("_dl_pcts_lock", threading.Lock())
    attrs.setdefault("history", History())
    attrs.setdefault("status", _FakeWidget())
    attrs.setdefault("dl_prog", _FakeWidget())
    attrs.setdefault("_queue_message", lambda *a, **k: None)
    attrs.setdefault("_queue_refresh_tree", lambda: None)
    return _bare_app(**attrs)


def test_dl_with_ytdlp_success(tmp_path, fake_ytdlp):
    fake_ytdlp.scripts = [{"_type": "video", "title": "视频", "ext": "mp4"}]
    item = _make_item(1)
    app = _ytdlp_app(tmp_path)
    app._dl_with_ytdlp(item, "https://a.com/1", False, False, None, 1,
                       lambda p, m: None, lambda d: None)
    assert item["status"] == "done"
    assert item["name"] == "视频.mp4"
    assert item["progress"] == "100%"
    assert [e["name"] for e in app.history.items] == ["视频.mp4"]


def test_dl_with_ytdlp_unwraps_playlist_entry(tmp_path, fake_ytdlp):
    fake_ytdlp.scripts = [{"_type": "playlist",
                           "entries": [{"_type": "video", "title": "p1", "ext": "mp4"}]}]
    item = _make_item(1)
    app = _ytdlp_app(tmp_path)
    app._dl_with_ytdlp(item, "https://a.com/1", False, False, None, 1,
                       lambda p, m: None, lambda d: None)
    assert item["name"] == "p1.mp4"


def test_dl_with_ytdlp_empty_playlist_fails(tmp_path, fake_ytdlp):
    fake_ytdlp.scripts = [{"_type": "playlist", "entries": []}]
    item = _make_item(1)
    app = _ytdlp_app(tmp_path)
    app._dl_with_ytdlp(item, "https://a.com/1", False, False, None, 1,
                       lambda p, m: None, lambda d: None)
    assert item["status"] == "failed"
    assert "未找到可下载的视频条目" in item["error"]


def test_dl_with_ytdlp_mp3_rewrites_suffix(tmp_path, fake_ytdlp):
    fake_ytdlp.scripts = [{"_type": "video", "title": "song", "ext": "webm"}]
    item = _make_item(1, is_mp3=True)
    app = _ytdlp_app(tmp_path)
    app._dl_with_ytdlp(item, "https://a.com/1", True, False, None, 1,
                       lambda p, m: None, lambda d: None)
    assert item["name"] == "song.mp3"
    post = fake_ytdlp.instances[0].opts["postprocessors"]
    assert post[0]["preferredcodec"] == "mp3"


def test_dl_with_ytdlp_transient_error_retries_once(tmp_path, fake_ytdlp, monkeypatch):
    fake_ytdlp.scripts = [ConnectionResetError("WinError 10054 远程主机强迫关闭"),
                          {"_type": "video", "title": "视频", "ext": "mp4"}]
    item = _make_item(1)
    app = _ytdlp_app(tmp_path)
    statuses_at_sleep = []
    monkeypatch.setattr(main.time, "sleep",
                        lambda s: statuses_at_sleep.append(item["status"]))
    app._dl_with_ytdlp(item, "https://a.com/1", False, False, None, 1,
                       lambda p, m: None, lambda d: None)
    assert len(fake_ytdlp.instances) == 2      # 实际重试了一次
    assert statuses_at_sleep == ["retrying"]   # 重试等待期间队列里显示"重试中"
    assert item["status"] == "done"


def test_dl_with_ytdlp_permanent_failure_records_hint(tmp_path, fake_ytdlp):
    fake_ytdlp.scripts = [RuntimeError("HTTP Error 404: Not Found")]
    item = _make_item(1)
    messages = []
    app = _ytdlp_app(tmp_path,
                     _queue_message=lambda t, m, level="info": messages.append((t, m, level)))
    app._dl_with_ytdlp(item, "https://a.com/1", False, False, None, 1,
                       lambda p, m: None, lambda d: None)
    assert item["status"] == "failed"
    assert "404" in item["error"]
    assert len(messages) == 1
    title, msg, level = messages[0]
    assert title == "下载失败" and level == "error"
    assert "链接无效" in msg  # 404 触发对应提示
    # 进度条复位/停止已调度
    assert any(c.get("value") == 0 or c == {"_stop": True} for c in app.dl_prog.calls)


def test_dl_with_ytdlp_foreign_timeout_adds_proxy_hint(tmp_path, fake_ytdlp):
    # 超时属瞬时错误：先重试一次，仍失败才落到错误提示
    fake_ytdlp.scripts = [RuntimeError("unable to download: timed out"),
                          RuntimeError("unable to download: timed out")]
    item = _make_item(1)
    messages = []
    app = _ytdlp_app(tmp_path,
                     _queue_message=lambda t, m, level="info": messages.append((t, m, level)))
    app._dl_with_ytdlp(item, "https://www.youtube.com/watch?v=x", False, True, None, 1,
                       lambda p, m: None, lambda d: None)
    assert "代理" in messages[0][1]


def test_dl_with_ytdlp_error_truncated_to_200_chars(tmp_path, fake_ytdlp):
    fake_ytdlp.scripts = [RuntimeError("x" * 5000)]
    item = _make_item(1)
    app = _ytdlp_app(tmp_path)
    app._dl_with_ytdlp(item, "https://a.com/1", False, False, None, 1,
                       lambda p, m: None, lambda d: None)
    assert len(item["error"]) == 200


# ---------- B站直连下载（mock yt-dlp 拉流，无 ffmpeg 合并场景） ----------

class _FakeStreamDL:
    """模拟 ydl_fetch：按 opts['outtmpl'] 落盘临时文件（%% 与 %(ext)s 同 yt-dlp 语义）。"""
    opts_log = []

    def __init__(self, opts):
        self.opts = opts
        _FakeStreamDL.opts_log.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def download(self, urls):
        name = (self.opts["outtmpl"].replace("%%", "\x00")
                .replace("%(ext)s", "mp4").replace("\x00", "%"))
        Path(name).write_bytes(b"streamdata")
        return 0


class _FakeStreamYtdlpModule:
    YoutubeDL = _FakeStreamDL


@pytest.fixture
def bili_stream(monkeypatch):
    monkeypatch.setattr(main, "yt_dlp", _FakeStreamYtdlpModule)
    monkeypatch.setattr(bili_api, "_BUVID_CACHE", {"buvid3": "test-buvid"})
    _FakeStreamDL.opts_log = []
    return _FakeStreamDL


def _bili_direct_app(tmp_path, **attrs):
    return _ytdlp_app(tmp_path, **attrs)


def test_download_bili_direct_durl_flow(tmp_path, bili_stream):
    out_dir = tmp_path / "out"
    item = _make_item(7)
    app = _bili_direct_app(tmp_path)
    media = {"kind": "durl", "title": "标题/a:b*c?d", "media_url": "http://cdn/v.mp4"}
    app._download_bili_direct(item, media, False, lambda p, m: None)

    expected_name = sanitize_windows_filename("标题/a:b*c?d") + ".mp4"
    assert item["status"] == "done"
    assert item["name"] == expected_name
    assert (out_dir / expected_name).read_bytes() == b"streamdata"
    # 临时文件已清理
    assert not list(out_dir.glob("bili_tmp_7_*"))
    assert app.history.items[-1]["name"] == expected_name


def test_download_bili_direct_truncates_long_title(tmp_path, bili_stream):
    out_dir = tmp_path / "out"
    item = _make_item(8)
    app = _bili_direct_app(tmp_path)
    budget = max(24, 240 - len(str(out_dir)) - 1 - 12)
    media = {"kind": "durl", "title": "测" * 300, "media_url": "http://cdn/v.mp4"}
    app._download_bili_direct(item, media, False, lambda p, m: None)
    stem = Path(item["name"]).stem
    assert len(stem) == budget            # 标题按整路径 ≤240 字符预算截断
    assert item["name"].endswith(".mp4")
    assert (out_dir / item["name"]).exists()


def test_download_bili_direct_reserved_title_gets_prefix(tmp_path, bili_stream):
    item = _make_item(9)
    app = _bili_direct_app(tmp_path)
    media = {"kind": "durl", "title": "CON", "media_url": "http://cdn/v.mp4"}
    app._download_bili_direct(item, media, False, lambda p, m: None)
    assert item["name"] == "_CON.mp4"


def test_download_bili_direct_escapes_percent_in_dir(tmp_path, bili_stream):
    """回归 P2-8：输出目录含 % 时，outtmpl 里的字面 % 必须写成 %%，
    否则 yt-dlp 把 %t 等当模板字段解析，下载整体失败。"""
    out_dir = tmp_path / "100%track"
    out_dir.mkdir()
    item = _make_item(10)
    app = _bili_direct_app(tmp_path, output_dir=str(out_dir))
    media = {"kind": "durl", "title": "t", "media_url": "http://cdn/v.mp4"}
    app._download_bili_direct(item, media, False, lambda p, m: None)
    tmpl = _FakeStreamDL.opts_log[-1]["outtmpl"]
    # 除唯一合法字段 %(ext)s 外，不允许出现单个 %（成对 %% 视为字面量）
    assert tmpl.count("%") == tmpl.count("%%") * 2 + 1
    assert item["status"] == "done"


def test_download_bili_direct_mp3_without_ffmpeg_raises(tmp_path, bili_stream):
    item = _make_item(11)
    app = _bili_direct_app(tmp_path)  # _ffmpeg() 返回 None
    media = {"kind": "dash", "title": "t", "video_url": "", "audio_url": "http://cdn/a.m4s"}
    with pytest.raises(RuntimeError, match="ffmpeg"):
        app._download_bili_direct(item, media, True, lambda p, m: None)


def test_download_bili_direct_mp3_without_audio_stream_raises(tmp_path, bili_stream):
    item = _make_item(12)
    app = _bili_direct_app(tmp_path)
    media = {"kind": "dash", "title": "t", "video_url": "", "audio_url": "",
             "quality": "音频"}
    with pytest.raises(RuntimeError, match="未找到音频流"):
        app._download_bili_direct(item, media, True, lambda p, m: None)


# ---------- 批量转换调度 _do_convert ----------

def _convert_app(tmp_path, files):
    card = {"files": files, "progress": _FakeWidget(), "status": _FakeWidget(),
            "label": _FakeWidget()}
    toasts = []
    app = _bare_app(convert_cards={"epub": card}, output_dir=str(tmp_path / "out"),
                    task_running=True, history=History(),
                    show_toast=lambda t, m, level="info", **kw: toasts.append((t, m, level)),
                    _ffmpeg=lambda: None, status=_FakeWidget(),
                    history_tree_refresh=lambda: None, _log_refresh=lambda: None)
    return app, card, toasts


def test_do_convert_runs_converter_and_resets_state(tmp_path, monkeypatch):
    def fake_conv(f, out_dir, cb):
        cb(0.5, "解析")
        return True, str(Path(out_dir) / "a.txt")
    monkeypatch.setattr(converters, "conv_epub", fake_conv)
    app, card, toasts = _convert_app(tmp_path, [str(tmp_path / "a.epub")])
    app._do_convert("epub")
    assert app.task_running is False
    assert toasts[0][0] == "完成" and toasts[0][2] == "success"
    assert [e["name"] for e in app.history.items] == ["a.epub"]
    assert app.history.items[0]["ok"] is True


def test_do_convert_skips_target_and_unrelated_files(tmp_path, monkeypatch):
    calls = []

    def fake_conv(f, out_dir, cb):
        calls.append(f)
        return True, out_dir

    monkeypatch.setattr(converters, "conv_epub", fake_conv)
    files = [str(tmp_path / "a.epub"), str(tmp_path / "b.txt"), str(tmp_path / "c.mp4")]
    app, card, toasts = _convert_app(tmp_path, files)
    app._do_convert("epub")
    assert calls == [files[0]]              # 只有 epub 真正转换
    assert len(app.history.items) == 3
    skipped = [e for e in app.history.items if str(e.get("out", "")).startswith("skipped:")]
    assert {e["out"] for e in skipped} == {"skipped:target", "skipped:unrelated"}
    assert "跳过 2 个" in toasts[0][1]


def test_do_convert_partial_failure_reports_counts(tmp_path, monkeypatch):
    """部分失败也要在 toast 里透出失败数，不能只报成功。"""
    def fake_conv(f, out_dir, cb):
        if Path(f).name == "a.epub":
            return True, out_dir
        return False, "boom"
    monkeypatch.setattr(converters, "conv_epub", fake_conv)
    app, card, toasts = _convert_app(
        tmp_path, [str(tmp_path / "a.epub"), str(tmp_path / "b.epub")])
    app._do_convert("epub")
    assert toasts[0][0] == "完成"
    assert toasts[0][2] == "warning"
    assert "失败 1" in toasts[0][1]


def test_do_convert_all_failure_reports_error(tmp_path, monkeypatch):
    """回归 P2-9：全部失败时不能弹绿色 success"完成"。"""
    def fake_conv(f, out_dir, cb):
        return False, "boom"
    monkeypatch.setattr(converters, "conv_epub", fake_conv)
    app, card, toasts = _convert_app(tmp_path, [str(tmp_path / "a.epub")])
    app._do_convert("epub")
    assert toasts[0][2] == "error"
    assert "失败 1" in toasts[0][1]


def test_do_convert_converter_exception_caught(tmp_path, monkeypatch):
    def fake_conv(f, out_dir, cb):
        raise ValueError("disk full")
    monkeypatch.setattr(converters, "conv_epub", fake_conv)
    app, card, toasts = _convert_app(tmp_path, [str(tmp_path / "a.epub")])
    app._do_convert("epub")   # 不应向外抛异常
    assert app.history.items[0]["ok"] is False
    assert app.task_running is False


def test_do_convert_mp4_passes_configured_ffmpeg(tmp_path, monkeypatch):
    seen = {}

    def fake_conv_mp4(f, out_dir, cb, ffmpeg=None):
        seen["ffmpeg"] = ffmpeg
        return True, out_dir

    monkeypatch.setattr(converters, "conv_mp4", fake_conv_mp4)
    card = {"files": [str(tmp_path / "a.mp4")], "progress": _FakeWidget(),
            "status": _FakeWidget(), "label": _FakeWidget()}
    app = _bare_app(convert_cards={"mp4": card}, output_dir=str(tmp_path / "out"),
                    task_running=True, history=History(),
                    show_toast=lambda *a, **k: None,
                    _ffmpeg=lambda: "C:/custom/ffmpeg.exe", status=_FakeWidget(),
                    history_tree_refresh=lambda: None, _log_refresh=lambda: None)
    app._do_convert("mp4")
    assert seen["ffmpeg"] == "C:/custom/ffmpeg.exe"


# ---------- 速度格式化 ----------

@pytest.mark.parametrize("speed,expected", [
    (None, ""), (0, ""), (500, "500 B/s"), (2048, "2 KB/s"),
    (1572864, "1.5 MB/s"),
])
def test_fmt_speed(speed, expected):
    assert App._fmt_speed(None, speed) == expected
