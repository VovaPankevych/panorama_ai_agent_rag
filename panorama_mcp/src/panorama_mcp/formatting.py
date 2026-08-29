from typing import Any, Iterable


def pick(obj: dict, keys: Iterable[str]) -> dict:
    return {k: obj.get(k) for k in keys if k in obj}


def paginated(items: list, total: int, page: int, page_size: int) -> dict[str, Any]:
    return {"total_count": total, "page": page, "page_size": page_size, "items": items}
