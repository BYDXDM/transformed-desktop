# -*- coding: utf-8 -*-
"""共享夹具：把用户主目录下的历史/日志/Cookie 文件重定向到临时目录。

保证所有测试离线可跑、互不影响、且绝不读写真实的 ~/.transformed_* 用户数据。
"""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    # 允许直接用 `pytest` 运行（python -m pytest 天然带项目根，二者兼容）
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def _isolate_user_files(tmp_path, monkeypatch):
    """History/Logger/Cookie 等落盘位置一律指向 tmp_path。"""
    import app_common
    import bili_api

    monkeypatch.setattr(app_common, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(app_common, "LOG_FILE", tmp_path / "log.txt")
    monkeypatch.setattr(bili_api, "BILI_COOKIES_FILE", tmp_path / "cookies.json")
    monkeypatch.setattr(bili_api, "BILI_COOKIEFILE", tmp_path / "cookies.txt")
    yield
