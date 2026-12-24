import httpx
import jwt
from flask import current_app
from jwt import PyJWKClient


class SupabaseTokenError(Exception):
    """Raised when a Supabase access token cannot be verified."""


def _verify_es256_token(token):
    supabase_url = current_app.config["SUPABASE_URL"]

    if not supabase_url:
        raise SupabaseTokenError("Supabase URL is not configured.")

    jwks_url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
    issuer = f"{supabase_url}/auth/v1"

    try:
        jwks_client = PyJWKClient(jwks_url, timeout=5)
        signing_key = jwks_client.get_signing_key_from_jwt(token)

        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256"],
            audience="authenticated",
            issuer=issuer,
            leeway=5,
            options={
                "require": ["exp", "iat", "sub", "iss", "aud"],
            },
        )

        return claims

    except (jwt.PyJWTError, httpx.HTTPError, OSError, TimeoutError, ValueError) as exc:
        raise SupabaseTokenError("Invalid or expired access token.") from exc


def _verify_legacy_hs256_token(token):
    supabase_url = current_app.config["SUPABASE_URL"]
    publishable_key = current_app.config["SUPABASE_PUBLISHABLE_KEY"]

    if not supabase_url or not publishable_key:
        raise SupabaseTokenError("Supabase Auth is not configured.")

    try:
        response = httpx.get(
            f"{supabase_url}/auth/v1/user",
            headers={
                "apikey": publishable_key,
                "Authorization": f"Bearer {token}",
            },
            timeout=5,
        )

        if response.status_code != 200:
            raise SupabaseTokenError("Invalid or expired access token.")

        user = response.json()
        unverified_claims = jwt.decode(
            token,
            options={
                "verify_signature": False,
                "verify_exp": False,
                "verify_aud": False,
            },
            algorithms=["HS256"],
        )

        if user.get("id") != unverified_claims.get("sub"):
            raise SupabaseTokenError("Token identity validation failed.")

        if unverified_claims.get("iss") != f"{supabase_url}/auth/v1":
            raise SupabaseTokenError("Invalid token issuer.")

        if unverified_claims.get("aud") != "authenticated":
            raise SupabaseTokenError("Invalid token audience.")

        return unverified_claims

    except SupabaseTokenError:
        raise
    except (httpx.HTTPError, ValueError, jwt.PyJWTError) as exc:
        raise SupabaseTokenError("Invalid or expired access token.") from exc


def verify_supabase_token(token):
    if not token or not isinstance(token, str):
        raise SupabaseTokenError("Access token is required.")

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise SupabaseTokenError("Malformed access token.") from exc

    algorithm = header.get("alg")

    if algorithm == "ES256":
        return _verify_es256_token(token)

    if algorithm == "HS256":
        return _verify_legacy_hs256_token(token)

    raise SupabaseTokenError("Unsupported token signing algorithm.")
