from datetime import datetime


def compute_password(minute: int) -> int:
    """Replicates the web app's time-based check: current minute * 3."""
    return minute * 3


def build_stats_params(date: str, now: datetime) -> dict:
    return {"date": date, "password": compute_password(now.minute), "isHtml": "false"}
