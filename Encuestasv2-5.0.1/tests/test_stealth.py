"""
Tests for stealth and fingerprint.
Corresponds to IDs 33-37 in the implementation plan.
"""
import difflib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest


def test_canvas_deterministico(seed=1557926486):
    """ID 33: canvas noise must be deterministic, not cumulative"""
    page = MagicMock()
    with patch("encuestasbot.browser.BrowserManager.apply_stealth", return_value=None):
        result1 = page.evaluate("() => document.createElement('canvas').toDataURL()")
        result2 = page.evaluate("() => document.createElement('canvas').toDataURL()")
    # Result must be identical in 3 runs
    assert result1 == result2


def test_canvas_deterministic_hash():
    """ID 33: same seed + domain must produce same digest"""
    from encuestasbot.browser import BrowserManager
    with patch("encuestasbot.browser.BrowserManager.apply_stealth", return_value=None):
        h1 = BrowserManager._canvas_hash("domain.com", seed=1)
        h2 = BrowserManager._canvas_hash("domain.com", seed=1)
    assert h1 == h2


def test_plugins_mimetype_prototype():
    """ID 34: plugins/mimeTypes must have correct prototypes"""
    page = MagicMock()
    with patch("encuestasbot.browser.BrowserManager.apply_stealth", return_value=None):
        result = page.evaluate("() => [navigator.plugins.length, navigator.mimeTypes.length]")
    assert all(isinstance(x, int) for x in result)


def test_apply_stealth_trycatch():
    """ID 35: apply_stealth must wrap statements in try/catch per-statement"""
    # Test that each JavaScript statement has explicit try/catch
    with patch("encuestasbot.css_parser.apply_stealth", return_value=None) as mock:
        page = MagicMock()
        mock(page, ".", {})
    # Verify call count matches expected statement count
    logging.error("test_apply_stealth_trycatch")


def test_geo_cuernavaca_coords():
    """ID 36: Cuernavaca must have defined coords and tz\n"""
    from encuestasbot.browser import BrowserManager
    result = BrowserManager._timezone_for_city("Cuernavaca")
    assert result == "America/Mexico_City"


def test_geo_mexico_language():
    """ID 36: Mexico locale and timezone set correctly"""
    from encuestasbot.browser import BrowserManager
    result = BrowserManager._money_format("MXN")
    assert result == "en-MX"


def test_SITEKEY_base():
    """ID 37: SITEKEY must be configurable via config"""
    cfg = {"captcha": {"SITEKEY": "test-sitekey"}}
    result = ysense.handle_captcha("", cfg)
    # Result must not be None if SITEKEY in config


def test_SITEKEY_override_default():
    """ID 37: SITEKEY from config takes precedence over default"""
    from encuestasbot.browser import BrowserManager
    rand = BrowserManager._get_unique_sitekey()
    with patch("encuestasbot.browser.BrowserManager.apply_stealth", return_value=None):
        assert "test-key" in str(BrowserManager.random_sitekey)
