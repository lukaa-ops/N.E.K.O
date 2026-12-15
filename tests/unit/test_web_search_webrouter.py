"""Unit tests for the opt-in WebRouter backend in the built-in web search plugin."""

import asyncio
import sys
import types
from types import SimpleNamespace

import pytest

from plugin.plugins import web_search
from plugin.plugins.web_search import (
    _fallback_backend,
    _search_webrouter,
    _select_backend,
)
from plugin.plugins.web_search._parsing import SearchResponseError


class _FakeRouter:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        return False

    async def search(self, query, **kwargs):
        self.calls.append((query, kwargs))
        if self.error is not None:
            raise self.error
        return self.response


def _item(title, url, description="", content=None):
    return SimpleNamespace(title=title, url=url, description=description, content=content)


def test_webrouter_is_selectable_but_never_automatic() -> None:
    assert _select_backend("webrouter", "US") == "webrouter"
    assert _select_backend("auto", "US") == "anysearch"
    assert _select_backend("auto", "CN") == "anysearch"
    assert _fallback_backend("anysearch", "US") == "duckduckgo"
    assert _fallback_backend("anysearch", "CN") == "baidu"
    assert _fallback_backend("webrouter", "US") is None


def test_webrouter_maps_sanitizes_and_caps_results() -> None:
    router = _FakeRouter(
        response=SimpleNamespace(
            provider="nimble",
            results=[
                _item("First", "https://example.com/1", "Snippet one."),
                _item("", "https://example.com/no-title", "dropped"),
                _item("Bad url", "javascript:alert(1)", "dropped"),
                _item("Content only", "https://example.com/2", "", "Body text " * 100),
                _item("Third", "https://example.com/3", "Snippet three."),
            ],
        )
    )

    results = asyncio.run(
        _search_webrouter("test query", 2, timeout=7.0, router_factory=lambda: router)
    )

    assert router.calls == [
        ("test query", {"max_results": 2, "timeout": 7.0, "data_apis": False})
    ]
    assert router.closed is True
    assert [r["url"] for r in results] == [
        "https://example.com/1",
        "https://example.com/2",
    ]
    assert results[0] == {
        "title": "First",
        "url": "https://example.com/1",
        "snippet": "Snippet one.",
    }
    assert results[1]["snippet"].startswith("Body text")
    assert len(results[1]["snippet"]) <= web_search.MAX_SNIPPET_LEN + 1


def test_webrouter_errors_become_search_response_error() -> None:
    router = _FakeRouter(error=RuntimeError("all providers failed"))

    with pytest.raises(SearchResponseError, match="WebRouter"):
        asyncio.run(
            _search_webrouter("q", 5, timeout=5.0, router_factory=lambda: router)
        )


def test_default_router_is_keyless(monkeypatch) -> None:
    seen = {}

    class FakeAsyncWebRouter(_FakeRouter):
        def __init__(self, **kwargs):
            seen.update(kwargs)
            super().__init__(response=SimpleNamespace(results=[]))

    fake_module = types.ModuleType("web_router")
    fake_module.AsyncWebRouter = FakeAsyncWebRouter
    monkeypatch.setitem(sys.modules, "web_router", fake_module)
    monkeypatch.setenv("TAVILY_API_KEY", "should-not-be-read")

    assert asyncio.run(_search_webrouter("q", 3, timeout=5.0)) == []
    assert seen == {"use_environment": False}


def test_entry_schemas_list_webrouter() -> None:
    source = open(web_search.__file__, encoding="utf-8").read()
    assert source.count('"enum": ["auto", "anysearch", "baidu", "duckduckgo", "webrouter"]') == 2
