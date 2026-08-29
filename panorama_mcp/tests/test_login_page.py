from panorama_mcp.login_page import render_login


def test_login_page_is_mobile_responsive_and_has_fields():
    html = render_login(action="/login", hidden={"state": "S&1", "code": "C"}, error=None)
    assert 'name="viewport"' in html and "width=device-width" in html
    assert "@media" in html or "max-width" in html
    assert "http://" not in html and "cdn" not in html.lower()
    assert 'type="email"' in html and 'inputmode="email"' in html
    assert 'type="password"' in html and 'autocomplete="current-password"' in html
    assert 'action="/login"' in html and 'method="post"' in html.lower()
    assert 'name="state"' in html and "S&amp;1" in html
    assert "S&1" not in html


def test_login_page_shows_error_when_present():
    html = render_login(action="/login", hidden={}, error="Invalid email or password")
    assert "Invalid email or password" in html


def test_login_page_escapes_error():
    html = render_login(action="/login", hidden={}, error="<script>x</script>")
    assert "<script>x</script>" not in html
    assert "&lt;script&gt;" in html
