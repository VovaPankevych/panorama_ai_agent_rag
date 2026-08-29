from urllib.parse import urlparse

from pydantic import AnyHttpUrl, AnyUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from mcp.server.auth.provider import AuthorizationParams, ProviderTokenVerifier
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import InvalidRedirectUriError

from .client import PanoramaApiError, PanoramaClient
from .config import get_settings
from .login_page import render_login
from .oauth import PanoramaOAuthProvider
from .server import mcp


def build_app():
    settings = get_settings()
    if not settings.sealing_key or not settings.public_base_url:
        raise RuntimeError("PANORAMA_SEALING_KEY and PANORAMA_PUBLIC_BASE_URL are required")

    provider = PanoramaOAuthProvider(settings.sealing_key)

    mcp.settings.auth = AuthSettings(
        issuer_url=AnyHttpUrl(settings.public_base_url),
        resource_server_url=AnyHttpUrl(settings.public_base_url),
        client_registration_options=ClientRegistrationOptions(enabled=True),
    )
    mcp._auth_server_provider = provider
    mcp._token_verifier = ProviderTokenVerifier(provider)
    mcp.settings.stateless_http = True

    deploy_host = urlparse(settings.public_base_url).netloc
    mcp.settings.transport_security = TransportSecuritySettings(
        allowed_hosts=[deploy_host],
        allowed_origins=[settings.public_base_url.rstrip("/")],
    )
    # Reset the session manager so each build_app() call gets a fresh instance
    # (the FastMCP singleton is module-level; re-use without reset raises RuntimeError).
    mcp._session_manager = None

    async def login(request: Request):
        if request.method == "GET":
            q = dict(request.query_params)
            return HTMLResponse(render_login(action="/login", hidden=q, error=None))

        form = dict(await request.form())
        email = form.pop("email", "")
        password = form.pop("password", "")
        client_id = form.get("client_id", "")
        client = await provider.get_client(client_id)
        if client is None:
            return HTMLResponse(
                render_login(action="/login", hidden=form, error="Unknown client."),
                status_code=400,
            )

        # Validate the submitted redirect_uri against the client's registered URIs
        # BEFORE checking credentials. Our /login POST is a custom step that bypasses
        # the SDK's own /authorize redirect_uri check, so without this an attacker
        # could craft a /login link with redirect_uri=evil.com and steal the auth code
        # (and thus the victim's sealed panorama JWT). RFC 6749 §10.6.
        # Wrap in AnyUrl: validate_redirect_uri compares by AnyUrl identity, so a raw
        # str would never match a registered URI (and a missing value must be rejected,
        # not fall through to the single-URI default).
        raw_redirect = form.get("redirect_uri")
        try:
            client.validate_redirect_uri(AnyUrl(raw_redirect) if raw_redirect else None)
        except (InvalidRedirectUriError, ValueError):
            return HTMLResponse(
                render_login(action="/login", hidden=form, error="Invalid redirect_uri."),
                status_code=400,
            )

        pc = PanoramaClient(settings)
        try:
            jwt = await pc.login_and_return_jwt(email, password)
        except PanoramaApiError:
            return HTMLResponse(
                render_login(action="/login", hidden=form, error="Invalid email or password"),
            )
        finally:
            await pc.aclose()

        params = AuthorizationParams(
            state=form.get("state"),
            scopes=None,
            code_challenge=form["code_challenge"],
            redirect_uri=form["redirect_uri"],
            redirect_uri_provided_explicitly=True,
            resource=None,
        )
        redirect_url = await provider.authorize_with_jwt(
            client, params, panorama_jwt=jwt, subject=email
        )
        return RedirectResponse(redirect_url, status_code=302)

    app = mcp.streamable_http_app()
    app.add_route("/login", login, methods=["GET", "POST"])
    return app


app = None
try:
    app = build_app()
except Exception:
    app = None
