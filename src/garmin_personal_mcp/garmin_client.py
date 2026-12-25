import os
from collections.abc import Callable
from typing import Any

from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    HttpError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

from . import config

KEY_PAGE = "https://connect.garmin.com/app/settings/personalApiToken"
RECONNECT_HINT = (
    f"Create a key at {KEY_PAGE} and run `garmin-personal-mcp auth` "
    "(or set GARMIN_PERSONAL_API_KEY)."
)
UNREACHABLE_HINT = "Check your internet connection or proxy, then try again."
NOT_JSON_HINT = (
    "Try again later; a Garmin maintenance page, or a proxy or captive portal "
    "in between, can cause this."
)
UNAUTHORIZED = 401
KEY_REJECTED_STATUSES = {400, 401, 403}
MAX_ERROR_CHARS = 500


class ApiKeyError(RuntimeError):
    pass


class TokenResponseError(GarminPersonalApiError):
    pass


def error_text(exc: GarminPersonalApiError) -> str:
    """HttpError's message holds the whole response body, which can be a
    gateway's full HTML page."""
    text = str(exc)
    if len(text) <= MAX_ERROR_CHARS:
        return text
    return f"{text[:MAX_ERROR_CHARS]}... (truncated)"


def read_or_error(read: Callable, client) -> tuple[Any, str | None]:
    """Garmin answers 4xx for data that doesn't exist (yet), so callers that
    compose several reads keep the rest. A 401 still propagates so call can
    retry with a fresh token."""
    try:
        return read(client), None
    except HttpError as exc:
        if exc.status_code == UNAUTHORIZED:
            raise
        return None, error_text(exc)


def usable_key(api_key: str | None) -> str:
    try:
        key = resolve_api_key(api_key)
    except GarminPersonalApiError as exc:
        env_key = os.environ.get(config.KEY_ENV_VAR)
        if api_key is None and env_key is not None and not env_key.strip():
            raise ApiKeyError(
                f"{config.KEY_ENV_VAR} is set but empty, and it takes precedence "
                "over a saved key. Unset it to use the saved key, or set it to "
                f"your key. Keys come from {KEY_PAGE}."
            ) from exc
        raise ApiKeyError(
            f"No usable Garmin Personal API key was found. {RECONNECT_HINT}"
        ) from exc
    # requests refuses a header with a line break, which would otherwise be
    # reported as a connection problem.
    if len(key.splitlines()) > 1:
        raise ApiKeyError(
            "The Garmin Personal API key contains a line break; copy it again "
            f"as a single line. {RECONNECT_HINT}"
        )
    return key


def bearer_token(
    authenticator: PersonalApiAuthenticator,
    api_key: str | None,
    *,
    force_refresh: bool,
) -> str:
    key = usable_key(api_key)
    try:
        token = authenticator.obtain_token(key, force_refresh=force_refresh)
    except HttpError as exc:
        if exc.status_code not in KEY_REJECTED_STATUSES:
            raise
        raise ApiKeyError(
            f"Garmin rejected the Personal API key (HTTP {exc.status_code}); it "
            f"may have expired or been deleted. {RECONNECT_HINT}"
        ) from exc
    except GarminPersonalApiError as exc:
        raise TokenResponseError(f"{exc} {NOT_JSON_HINT}") from exc
    return token.access_token


def run[T](op: Callable[[GarminPersonalApiClient], T], access_token: str) -> T:
    with GarminPersonalApiClient(access_token) as client:
        return op(client)


def call[T](
    op: Callable[[GarminPersonalApiClient], T], *, api_key: str | None = None
) -> T:
    """Bearer tokens can be revoked before their exp claim, so a 401 gets one
    retry with a freshly exchanged token."""
    with PersonalApiAuthenticator() as authenticator:
        try:
            return run(op, bearer_token(authenticator, api_key, force_refresh=False))
        except HttpError as exc:
            if exc.status_code != UNAUTHORIZED:
                raise
        try:
            return run(op, bearer_token(authenticator, api_key, force_refresh=True))
        except HttpError as exc:
            if exc.status_code != UNAUTHORIZED:
                raise
            raise ApiKeyError(
                f"{error_text(exc)}. Garmin refused a freshly issued token too, so "
                f"the key may have been deleted. {RECONNECT_HINT}"
            ) from exc
