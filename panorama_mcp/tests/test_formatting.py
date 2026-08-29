from panorama_mcp.formatting import paginated, pick


def test_pick_keeps_only_present_listed_keys():
    assert pick({"a": 1, "b": 2, "c": 3}, ["a", "c", "z"]) == {"a": 1, "c": 3}


def test_paginated_envelope():
    assert paginated([1, 2], total=5, page=2, page_size=20) == {
        "total_count": 5,
        "page": 2,
        "page_size": 20,
        "items": [1, 2],
    }
