import sys

import pytest

import frontcraft
from frontcraft import app as app_module


class FakeWindow:
    def __init__(self):
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


class FakeWebview:
    def __init__(self):
        self.windows = []
        self.created = []
        self.start_calls = []

    def create_window(self, title, html=None, width=None, height=None, **kwargs):
        window = FakeWindow()
        self.windows.append(window)
        self.created.append(
            {
                "title": title,
                "html": html,
                "width": width,
                "height": height,
                **kwargs,
            }
        )
        return window

    def start(self, func=None, args=None, **kwargs):
        self.start_calls.append({"func": func, "args": args, "kwargs": kwargs})
        if func is not None:
            if args is None:
                func()
            else:
                func(*args)


class ImmediateTimer:
    def __init__(self, interval, function, args=None, kwargs=None):
        self.function = function
        self.args = args or ()
        self.kwargs = kwargs or {}

    def start(self):
        self.function(*self.args, **self.kwargs)


@pytest.fixture
def fake_webview(monkeypatch):
    fake = FakeWebview()
    monkeypatch.setitem(sys.modules, "webview", fake)
    return fake


def test_version_exported():
    assert frontcraft.__version__ == "0.1.0"


def test_create_window_uses_workbench_and_bridge(fake_webview):
    window = app_module.create_window()

    created = fake_webview.created[0]
    assert created["title"] == app_module.APP_TITLE
    assert created["html"] == app_module.WORKBENCH_HTML
    assert created["width"] == 1200
    assert created["height"] == 800
    assert isinstance(created["js_api"], app_module.WorkbenchApi)
    assert window is fake_webview.windows[0]


def test_smoke_run_opens_and_destroys_window(fake_webview, monkeypatch):
    monkeypatch.setattr(app_module.threading, "Timer", ImmediateTimer)

    window = app_module.run_app(close_after_seconds=0.01)

    assert len(fake_webview.windows) == 1
    assert window.destroyed is True
    assert fake_webview.start_calls


def test_normal_run_does_not_auto_close(fake_webview):
    window = app_module.run_app()

    assert window.destroyed is False
    assert fake_webview.start_calls[0]["func"] is None


def test_run_app_closes_bridge_after_smoke(fake_webview, monkeypatch):
    monkeypatch.setattr(app_module.threading, "Timer", ImmediateTimer)
    bridge = FakeCloseApi()

    window = app_module.run_app(close_after_seconds=0.01, js_api=bridge)

    assert window.destroyed is True
    assert bridge.closed is True


class FakeCloseApi:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_main_smoke_test_returns_zero(fake_webview, monkeypatch):
    monkeypatch.setattr(app_module.threading, "Timer", ImmediateTimer)

    result = app_module.main(["--smoke-test", "--close-after", "0.01"])

    assert result == 0
    assert fake_webview.windows[0].destroyed is True
