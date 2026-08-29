import sys

import pytest

from panorama_rag import booking_tools
from panorama_rag.config import Settings


def test_server_config_launches_from_this_venv():
    """panorama_mcp is a workspace member, so it runs on the same interpreter —
    no second environment to resolve."""
    cfg = booking_tools.server_config(Settings(_env_file=None))
    assert cfg["transport"] == "stdio"
    assert cfg["command"] == sys.executable
    assert cfg["args"] == ["-m", "panorama_mcp"]


def test_server_config_runs_the_server_in_its_own_directory():
    """panorama_mcp reads `.env` relative to the working directory; starting it
    anywhere else silently loses the credential fallback."""
    cfg = booking_tools.server_config(Settings(_env_file=None))
    assert cfg["cwd"].endswith("panorama_mcp")


def test_server_config_resolves_a_relative_mcp_path_against_the_repo():
    cfg = booking_tools.server_config(Settings(_env_file=None))
    assert cfg["cwd"].startswith("/")  # resolved, not left relative


def test_server_config_forwards_every_panorama_setting_that_is_set():
    """Whatever is in this project's .env wins over panorama_mcp/.env, so all
    four have to reach the subprocess — not just the credentials."""
    cfg = booking_tools.server_config(Settings(
        _env_file=None, panorama_email="a@b.c", panorama_password="pw",
        panorama_base_url="https://api.example.com", panorama_timeout=45))
    assert cfg["env"] == {
        "PANORAMA_EMAIL": "a@b.c",
        "PANORAMA_PASSWORD": "pw",
        "PANORAMA_BASE_URL": "https://api.example.com",
        "PANORAMA_TIMEOUT": "45.0",
    }


def test_server_config_forwards_only_what_is_set():
    """A blank entry must fall through to panorama_mcp/.env rather than being
    forwarded as an empty string, which would override it with nothing."""
    cfg = booking_tools.server_config(
        Settings(_env_file=None, panorama_email="a@b.c", panorama_password=""))
    assert cfg["env"] == {"PANORAMA_EMAIL": "a@b.c"}


def test_server_config_omits_env_entirely_when_nothing_is_set():
    """With nothing set here the subprocess reads panorama_mcp/.env on its own."""
    cfg = booking_tools.server_config(Settings(_env_file=None))
    assert "env" not in cfg


def test_server_config_fails_clearly_when_the_mcp_is_missing():
    with pytest.raises(RuntimeError, match="panorama_mcp not found"):
        booking_tools.server_config(
            Settings(_env_file=None, panorama_mcp_path="/nonexistent/path"))
