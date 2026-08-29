import pytest

from panorama_rag import booking_tools
from panorama_rag.config import Settings


def test_server_config_resolves_a_relative_mcp_path_against_the_repo():
    cfg = booking_tools.server_config(Settings(_env_file=None))
    assert cfg["transport"] == "stdio"
    assert cfg["command"] == "uv"
    assert "--directory" in cfg["args"]
    assert cfg["args"][cfg["args"].index("--directory") + 1].endswith("panorama_mcp")


def test_server_config_forwards_credentials_when_set():
    cfg = booking_tools.server_config(
        Settings(_env_file=None, panorama_email="a@b.c", panorama_password="pw"))
    assert cfg["env"] == {"PANORAMA_EMAIL": "a@b.c", "PANORAMA_PASSWORD": "pw"}


def test_server_config_omits_credentials_so_the_mcp_env_can_supply_them():
    """Unset here must mean 'let panorama_mcp/.env win', not 'send empty strings'."""
    cfg = booking_tools.server_config(Settings(_env_file=None))
    assert cfg["env"] == {}


def test_server_config_fails_clearly_when_the_mcp_is_missing():
    with pytest.raises(RuntimeError, match="panorama_mcp not found"):
        booking_tools.server_config(
            Settings(_env_file=None, panorama_mcp_path="/nonexistent/path"))
