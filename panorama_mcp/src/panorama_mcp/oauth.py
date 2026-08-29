import time
from urllib.parse import urlencode

from pydantic import AnyUrl

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from .config import get_settings
from .sealing import SealError, seal, unseal

CODE_TTL = 60  # seconds. Codes are short-lived; statelessness means they are
# replayable within this window (no server-side single-use store) — PKCE +
# redirect_uri + client_id binding still gate redemption. Keep this short.
JWT_TTL = 75 * 3600  # panorama JWT lifetime ceiling (~75h)


def make_client_id(redirect_uris: list[str], key: str) -> str:
    """Issue a manual OAuth client_id that self-describes its redirect URIs (stateless)."""
    return "pmc_" + seal({"redirect_uris": redirect_uris}, key)


class PanoramaOAuthProvider(OAuthAuthorizationServerProvider):
    """Stateless OAuth provider: all state is sealed into ids/codes/tokens."""

    def __init__(self, sealing_key: str):
        self._key = sealing_key

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if not client_id.startswith("pmc_"):
            return None
        try:
            meta = unseal(client_id[4:], self._key)
        except SealError:
            return None
        return OAuthClientInformationFull(
            client_id=client_id,
            redirect_uris=[AnyUrl(u) for u in meta["redirect_uris"]],
            token_endpoint_auth_method="none",
            grant_types=["authorization_code"],
            response_types=["code"],
        )

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # DCR fallback: nothing to persist. Re-wrap the id so get_client can
        # reconstruct it statelessly from the sealed metadata.
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        client_info.client_id = make_client_id(uris, self._key)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        # Redirect the user to our credential-collection login page, carrying the
        # OAuth params so /login can complete the flow after validating creds.
        base = get_settings().public_base_url.rstrip("/")
        q = {
            "client_id": client.client_id,
            "redirect_uri": str(params.redirect_uri),
            "code_challenge": params.code_challenge,
            "state": params.state or "",
        }
        return f"{base}/login?{urlencode(q)}"

    async def authorize_with_jwt(
        self, client: OAuthClientInformationFull, params: AuthorizationParams,
        panorama_jwt: str, subject: str,
    ) -> str:
        code_payload = {
            "client_id": client.client_id,
            "code_challenge": params.code_challenge,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "scopes": params.scopes or [],
            "panorama_jwt": panorama_jwt,
            "subject": subject,
        }
        code = "pac_" + seal(code_payload, self._key)
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        if not authorization_code.startswith("pac_"):
            return None
        try:
            d = unseal(authorization_code[4:], self._key, ttl=CODE_TTL)
        except SealError:
            return None
        if d["client_id"] != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=d["scopes"],
            expires_at=time.time() + CODE_TTL,
            client_id=d["client_id"],
            code_challenge=d["code_challenge"],
            redirect_uri=AnyUrl(d["redirect_uri"]),
            redirect_uri_provided_explicitly=d["redirect_uri_provided_explicitly"],
            resource=None,
            subject=d["subject"],
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        d = unseal(authorization_code.code[4:], self._key, ttl=CODE_TTL)
        access_payload = {
            "panorama_jwt": d["panorama_jwt"],
            "subject": d["subject"],
            "client_id": client.client_id,
        }
        access_token = "pat_" + seal(access_payload, self._key)
        return OAuthToken(
            access_token=access_token,
            token_type="bearer",
            expires_in=JWT_TTL,
            scope=None,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        if not token.startswith("pat_"):
            return None
        try:
            d = unseal(token[4:], self._key, ttl=JWT_TTL)
        except SealError:
            return None
        return AccessToken(
            token=token,
            client_id=d["client_id"],
            scopes=[],
            expires_at=None,
            resource=None,
            subject=d["subject"],
            claims={"panorama_jwt": d["panorama_jwt"]},
        )

    async def load_refresh_token(self, client, refresh_token: str) -> RefreshToken | None:
        return None  # no refresh tokens; re-login on expiry

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        raise NotImplementedError("refresh tokens are not supported")

    async def revoke_token(self, token) -> None:
        return None  # stateless: nothing to revoke server-side
