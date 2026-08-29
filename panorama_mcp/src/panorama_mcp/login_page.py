from html import escape


def render_login(action: str, hidden: dict, error: str | None = None) -> str:
    """Render a self-contained, mobile-responsive panorama login page.

    `hidden` keys/values are echoed as hidden inputs (e.g. OAuth state/redirect),
    HTML-escaped. `error`, if given, is shown above the form (escaped).
    """
    hidden_inputs = "".join(
        f'<input type="hidden" name="{escape(k)}" value="{escape(str(v))}">'
        for k, v in hidden.items()
    )
    error_html = (
        f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in — Panorama Studio</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; min-height: 100vh; display: flex; align-items: center;
    justify-content: center; padding: 16px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #f5f5f7; color: #1d1d1f;
  }}
  .card {{
    width: 100%; max-width: 360px; background: #fff; border-radius: 14px;
    padding: 28px 24px; box-shadow: 0 4px 24px rgba(0,0,0,.08);
  }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  p.sub {{ margin: 0 0 20px; font-size: 14px; opacity: .7; }}
  label {{ display: block; font-size: 14px; margin: 14px 0 6px; }}
  input[type=email], input[type=password] {{
    width: 100%; font-size: 16px; padding: 12px 14px; border: 1px solid #c7c7cc;
    border-radius: 10px; min-height: 44px; background: #fff; color: #1d1d1f;
  }}
  button {{
    width: 100%; margin-top: 22px; font-size: 16px; font-weight: 600;
    padding: 14px; min-height: 48px; border: 0; border-radius: 10px;
    background: #0071e3; color: #fff; cursor: pointer;
  }}
  .error {{
    background: #ffe5e5; color: #b00020; padding: 10px 12px; border-radius: 8px;
    font-size: 14px; margin: 0 0 12px;
  }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #000; color: #f5f5f7; }}
    .card {{ background: #1c1c1e; box-shadow: none; }}
    input[type=email], input[type=password] {{ background: #2c2c2e; color: #f5f5f7; border-color: #3a3a3c; }}
  }}
</style>
</head>
<body>
  <main class="card">
    <h1>Sign in to your studio</h1>
    <p class="sub">Use your Panorama Studio admin login.</p>
    {error_html}
    <form action="{escape(action)}" method="post">
      {hidden_inputs}
      <label for="email">Email</label>
      <input id="email" name="email" type="email" inputmode="email"
             autocomplete="username" required autofocus>
      <label for="password">Password</label>
      <input id="password" name="password" type="password"
             autocomplete="current-password" required>
      <button type="submit">Sign in</button>
    </form>
  </main>
</body>
</html>"""
