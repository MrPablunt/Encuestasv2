import asyncio
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from encuestasbot import browser, cli


@pytest.mark.parametrize(
    ("verb", "module", "flags"),
    [
        ("run", "ysense_bot", []),
        ("doctor", "ysense_bot", ["--diagnostico"]),
        ("login", "bot_encuestas", ["--login"]),
        ("stats", "bot_encuestas", ["--stats"]),
        ("panel", "ysense_bot_mx", []),
    ],
)
def test_cli_dispatch_preserves_options(monkeypatch, verb, module, flags):
    saved = sys.argv
    entry = Mock(side_effect=lambda: list(sys.argv))
    loader = Mock(return_value=SimpleNamespace(main=entry, __file__=f"{module}.py"))
    monkeypatch.setattr(cli.importlib, "import_module", loader)
    assert cli.main([verb, "--help"]) == [f"{module}.py", *flags, "--help"]
    loader.assert_called_once_with(module)
    assert sys.argv is saved


def test_packaged_legacy_and_common_version_match():
    def version(*argv):
        return subprocess.check_output([sys.executable, *argv, "--version"], text=True)

    assert version("-m", "encuestasbot", "run") == version("ysense_bot.py")


def test_principal_launch_keeps_profile_and_channel_fallback(tmp_path):
    context = object()
    launch = AsyncMock(side_effect=[RuntimeError("channel unavailable"), context])
    hooks = SimpleNamespace(
        PROFILE=tmp_path / "profile",
        browser_args=lambda fp: [],
        ua_desde_fp=lambda fp: "synthetic-agent",
        headers_fp=lambda fp: {},
        apply_stealth=AsyncMock(),
        log=Mock(),
    )
    cfg = {"proxy": {}, "behavior": {"headless": True}, "stealth": {"channel": "chrome"}}
    fp = dict(viewport_w=800, viewport_h=600, screen_w=800, screen_h=600, dpr=1, lat=0, lon=0)
    result = asyncio.run(browser.abrir_principal(hooks, SimpleNamespace(chromium=SimpleNamespace(
        launch_persistent_context=launch)), cfg, fp))
    assert result is context
    first, second = [call.kwargs for call in launch.await_args_list]
    assert first.pop("channel") == "chrome"
    assert first == second
    assert second["user_data_dir"] == str(hooks.PROFILE)
    hooks.apply_stealth.assert_awaited_once_with(context, fp, cfg)
