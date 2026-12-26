import os
from collections.abc import Callable
from typing import Any

import requests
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
WEB_PAGE_HINT = (
    "The reply was a web page, so a proxy or firewall may have answered instead "
    "of Garmin; check that first."
)
UNAUTHORIZED = 401
TOO_MANY_REQUESTS = 429
FIRST_SERVER_ERROR = 500
KEY_REJECTED_STATUSES = {400, 401, 403}
MAX_ERROR_CHARS = 500


class ApiKeyError(RuntimeError):
    pass


class TokenResponseError(GarminPersonalApiError):
    pass


class LocalFileError(GarminPersonalApiError):
    pass


def error_text(exc: GarminPersonalApiError) -> str:
    """HttpError's message holds the whole response body, which can be a
    gateway's full HTML page."""
    text = str(exc)
    if len(text) <= MAX_ERROR_CHARS:
        return text
    return f"{text[:MAX_ERROR_CHARS]}... (truncated)"


def is_network_error(exc: OSError) -> bool:
    """requests' errors subclass OSError, as local file errors do, and a missing
    CA bundle raises a bare OSError without an errno."""
    network = (requests.RequestException, ConnectionError, TimeoutError)
    return isinstance(exc, network) or exc.errno is None


def is_web_page(exc: HttpError) -> bool:
    return exc.response_text.lstrip().startswith("<")


def explain(exc: GarminPersonalApiError) -> str:
    text = error_text(exc)
    status = getattr(exc, "status_code", None)
    if status == UNAUTHORIZED:
        if is_web_page(exc):
            return f"{text}. {WEB_PAGE_HINT}"
        return (
            f"{text}. Garmin accepted the key but refused this request, even with "
            "a new token; try again later. If it keeps happening, create a new "
            f"key at {KEY_PAGE}."
        )
    if status == TOO_MANY_REQUESTS:
        return f"{text}. Garmin is rate limiting requests; wait a minute and retry."
    if status is not None and status >= FIRST_SERVER_ERROR:
        return f"{text}. Garmin's servers had a problem; try again later."
    return text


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
    from_env = api_key is None and config.KEY_ENV_VAR in os.environ
    try:
        key = resolve_api_key(api_key)
    except GarminPersonalApiError as exc:
        if from_env and not os.environ[config.KEY_ENV_VAR].strip():
            raise ApiKeyError(
                f"{config.KEY_ENV_VAR} is set but empty, and it takes precedence "
                "over a saved key. Unset it to use the saved key, or set it to "
                f"your key. Keys come from {KEY_PAGE}."
            ) from exc
        raise ApiKeyError(
            f"No usable Garmin Personal API key was found. {RECONNECT_HINT}"
        ) from exc
    except UnicodeDecodeError as exc:
        raise LocalFileError(
            f"The key file {config.key_file()} isn't UTF-8 text, which PowerShell's "
            "> can cause. Run `garmin-personal-mcp auth` to save the key again."
        ) from exc
    except OSError as exc:
        raise LocalFileError(
            f"Couldn't read the key file {config.key_file()}: {exc.strerror}. "
            "Check its permissions."
        ) from exc
    # The key travels in an HTTP header, which can't hold these: a line break
    # would be reported as a connection problem, and a curly quote would crash.
    if not (key.isascii() and key.isprintable()):
        where = "Copy it again and run `garmin-personal-mcp auth`."
        if from_env:
            where = f"Copy it again into {config.KEY_ENV_VAR}, where it was read from."
        raise ApiKeyError(
            "The Garmin Personal API key contains a line break or a special "
            f"character, such as a curly quote or an invisible space. {where}"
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
        message = (
            f"Garmin rejected the Personal API key (HTTP {exc.status_code}); it "
            f"may have expired or been deleted. {RECONNECT_HINT}"
        )
        if is_web_page(exc):
            message += f" {WEB_PAGE_HINT}"
        raise ApiKeyError(message) from exc
    except GarminPersonalApiError as exc:
        raise TokenResponseError(f"{exc} {NOT_JSON_HINT}") from exc
    except UnicodeDecodeError as exc:
        raise LocalFileError(
            f"The token cache {authenticator.bearer_token_cache_file} is damaged. "
            "Delete it and try again; a new one is created."
        ) from exc
    except OSError as exc:
        if is_network_error(exc):
            raise
        path = exc.filename or authenticator.bearer_token_cache_file
        raise LocalFileError(
            f"Couldn't use the token cache {path}: {exc.strerror}. "
            "Check its permissions and the free disk space."
        ) from exc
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
        return run(op, bearer_token(authenticator, api_key, force_refresh=True))
