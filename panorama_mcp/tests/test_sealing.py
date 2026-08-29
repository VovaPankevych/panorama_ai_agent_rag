import time

import pytest

from panorama_mcp.sealing import SealError, generate_key, seal, unseal


KEY = generate_key()


def test_round_trip():
    token = seal({"jwt": "abc", "n": 1}, KEY)
    assert unseal(token, KEY) == {"jwt": "abc", "n": 1}


def test_tamper_is_rejected():
    token = seal({"jwt": "abc"}, KEY)
    with pytest.raises(SealError):
        unseal(token[:-2] + ("AA" if token[-2:] != "AA" else "BB"), KEY)


def test_wrong_key_is_rejected():
    token = seal({"jwt": "abc"}, KEY)
    with pytest.raises(SealError):
        unseal(token, generate_key())


def test_ttl_expiry_is_enforced():
    token = seal({"jwt": "abc"}, KEY)
    # Fernet uses integer-second timestamps and rejects when `timestamp + ttl < now`.
    # Sleep past one full second so the token is genuinely older than a 0s window,
    # then assert ttl=0 rejects it.
    time.sleep(1.2)
    with pytest.raises(SealError):
        unseal(token, KEY, ttl=0)
    # The same token still unseals when no ttl is enforced.
    assert unseal(token, KEY) == {"jwt": "abc"}
