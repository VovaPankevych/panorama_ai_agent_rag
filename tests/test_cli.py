import pytest

from panorama_rag import cli
from panorama_rag.cli import build_parser


def test_parser_has_all_commands():
    parser = build_parser()
    for cmd in ("login", "qr-login", "backfill", "sync", "status", "preview", "index"):
        args = parser.parse_args([cmd])
        assert args.command == cmd


def test_parser_requires_a_command():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])


def test_index_flag_defaults():
    args = build_parser().parse_args(["index"])
    assert args.chat is None
    assert args.dry_run is False
    assert args.rebuild is False
    assert args.samples == 2


def test_index_flags_parse():
    args = build_parser().parse_args(
        ["index", "--chat", "@panorama", "--dry-run", "--rebuild", "--samples", "5"]
    )
    assert args.chat == "@panorama"
    assert args.dry_run is True
    assert args.rebuild is True
    assert args.samples == 5


def test_config_errors_exit_cleanly_without_a_traceback(monkeypatch):
    def boom(_args):
        raise RuntimeError("CHROMA_API_KEY required for indexing (see .env.example)")

    monkeypatch.setattr(cli, "_dispatch", boom)
    monkeypatch.setattr("sys.argv", ["panorama-rag", "index"])
    with pytest.raises(SystemExit) as err:
        cli.main()
    assert "CHROMA_API_KEY" in str(err.value)
    assert str(err.value).startswith("error: ")
