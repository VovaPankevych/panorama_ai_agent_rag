from datetime import datetime

from panorama_mcp.statistics import build_stats_params, compute_password


def test_compute_password_is_minute_times_three():
    assert compute_password(7) == 21
    assert compute_password(0) == 0


def test_build_stats_params():
    now = datetime(2026, 5, 20, 13, 7, 0)
    assert build_stats_params("2026-05-20", now) == {
        "date": "2026-05-20",
        "password": 21,
        "isHtml": "false",
    }
