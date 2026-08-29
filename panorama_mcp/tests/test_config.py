from panorama_mcp.config import Settings, get_settings


def test_defaults_and_required(monkeypatch):
    monkeypatch.setenv("PANORAMA_EMAIL", "a@b.c")
    monkeypatch.setenv("PANORAMA_PASSWORD", "pw")
    monkeypatch.delenv("PANORAMA_BASE_URL", raising=False)
    monkeypatch.delenv("PANORAMA_TIMEOUT", raising=False)
    s = Settings(_env_file=None)
    assert s.base_url == "https://api.panorama-studio.com.ua"
    assert s.email == "a@b.c"
    assert s.password == "pw"
    assert s.timeout == 30.0


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("PANORAMA_EMAIL", "a@b.c")
    monkeypatch.setenv("PANORAMA_PASSWORD", "pw")
    monkeypatch.setenv("PANORAMA_BASE_URL", "https://example.test")
    monkeypatch.setenv("PANORAMA_TIMEOUT", "5")
    s = Settings(_env_file=None)
    assert s.base_url == "https://example.test"
    assert s.timeout == 5.0



def test_get_settings_is_cached(monkeypatch):
    monkeypatch.setenv("PANORAMA_EMAIL", "a@b.c")
    monkeypatch.setenv("PANORAMA_PASSWORD", "pw")
    get_settings.cache_clear()
    assert get_settings() is get_settings()


def test_optional_panorama_creds_and_new_fields(monkeypatch):
    monkeypatch.delenv("PANORAMA_EMAIL", raising=False)
    monkeypatch.delenv("PANORAMA_PASSWORD", raising=False)
    monkeypatch.setenv("PANORAMA_SEALING_KEY", "k" * 43 + "=")
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://x.vercel.app")
    s = Settings(_env_file=None)
    assert s.email is None
    assert s.password is None
    assert s.sealing_key == "k" * 43 + "="
    assert s.public_base_url == "https://x.vercel.app"
