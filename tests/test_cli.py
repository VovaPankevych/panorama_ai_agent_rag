import pytest

from panorama_rag.cli import build_parser


def test_parser_has_all_commands():
    parser = build_parser()
    for cmd in ("login", "qr-login", "backfill", "sync", "status", "preview"):
        args = parser.parse_args([cmd])
        assert args.command == cmd


def test_parser_requires_a_command():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])
