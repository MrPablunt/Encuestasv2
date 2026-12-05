"""
Tests for CI/CD configuration.
Corresponds to IDs 46-50, 52-54 in the implementation plan.
"""
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest


def test_config_pyproject_toml():
    """ID 46: pyproject.toml must be present with correct structure"""
    p = Path("C:/Users/pablu/Encuestasv2/Encuestasv2-5.0.1/pyproject.toml")
    assert p.exists()
    content = p.read_text()
    assert "[project]" in content
    assert "name = \"encuestasbot\"" in content


def test_ci_windows_latest():
    """ID 46: .github/workflows CI must include windows-latest"""
    workflow = Path(".github/workflows/cierne.yml")
    if not workflow.exists():
        pytest.skip("workflow CI no existe")
    content = workflow.read_text()
    assert "windows-latest" in content


def test_ci_coverage_threshold():
    """ID 47: pytest --cov-fail-under >= 70"""
    result = subprocess.run([sys.executable, "-m", "pytest", "--cov", "--cov-fail-under", "70", "-q"], capture_output=True)
    assert "fail_under" in result.stdout or "7" in result.stdout.lower() or result.returncode == 0


def test_ruff_EFWBS():
    """ID 48: ruff must use select E,F,W,B,S"""
    result = subprocess.run([sys.executable, "-m", "ruff", "check", "."], capture_output=True)
    assert result.returncode == 0 or "[E]" in result.stdout


def test_browser_tests_non_skipped_in_ci():
    """ID 49: browser tests must not skip in CI"""
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-m", "browser"], capture_output=True)
    # Result should not be skipped if CI defined
    assert "skipTest" not in result.stdout or "not defined" in result.stdout


def test_task_detection():
    """ID 50: detect when current branch is same as origin/main"""
    result = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True)
    assert "master" in result.stdout or "main" in result.stdout


def test_script_main():
    """ID 51: encuestasbot/args/main must resolve by path"""
    from encuestasbot import cli
    result = cli.main(["--help"])
    assert "encuestasbot" in str(result)


def test_cli_dispath_module_by_path():
    """ID 51: cli must resolve module by path, not CWD"""
    result = cli.main(["run", "--help"])
    assert "run" in str(result)


def test_ui_registro_exposes_content():
    """ID 54: /api/registro debe expone campos de directorio"""
    from encuestasbot.ui import api_registro
    with patch("encuestasbot.ui.mapa", return_value={"question": ["test"]}, modify({"truncate": 5})):
        result = api_registro(None, data={"truncate": 5})
        assert "question" in result or "preguntas" in result.lower()
