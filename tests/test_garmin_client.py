from dataclasses import dataclass

import pytest
import requests
from conftest import http_error
from garmin_personal_api import (
    GarminPersonalApiError,
    HttpError,
    PersonalApiAuthenticator,
)

from garmin_personal_mcp import auth, config, garmin_client


@dataclass
class Token:
    access_token: str


class FakeAuthenticator:
    def __init__(self):
        self.failure = None
        self.requests = []
        self.bearer_token_cache_file = "/cache"

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        pass

    def obtain_token(self, api_key, *, force_refresh=False):
        self.requests.append((api_key, force_refresh))
        if self.failure is not None:
            raise self.failure
        return Token(f"token-{len(self.requests)}")


class TokenClient:
    def __init__(self, access_token):
        self.access_token = access_token

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        pass


@pytest.fixture
def authenticator(monkeypatch):
    fake = FakeAuthenticator()
    monkeypatch.setattr(garmin_client, "PersonalApiAuthenticator", lambda: fake)
    monkeypatch.setattr(garmin_client, "GarminPersonalApiClient", TokenClient)
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", "the-key")
    return fake


def test_call_uses_cached_token(authenticator):
    assert garmin_client.call(lambda c: c.access_token) == "token-1"
    assert authenticator.requests == [("the-key", False)]


def test_explicit_key_overrides_discovery(authenticator):
    garmin_client.call(lambda c: None, api_key="pasted")
    assert authenticator.requests == [("pasted", False)]


def test_call_retries_once_with_fresh_token_on_401(authenticator):
    def op(client):
        if client.access_token == "token-1":
            raise http_error(401)
        return client.access_token

    assert garmin_client.call(op) == "token-2"
    assert authenticator.requests == [("the-key", False), ("the-key", True)]


def test_call_does_not_retry_other_http_errors(authenticator):
    def op(client):
        raise http_error(404)

    with pytest.raises(HttpError):
        garmin_client.call(op)
    assert len(authenticator.requests) == 1


@pytest.mark.parametrize("status", [400, 401, 403])
def test_rejected_key_explains_how_to_fix(authenticator, status):
    authenticator.failure = http_error(status)
    with pytest.raises(garmin_client.ApiKeyError, match="garmin-personal-mcp auth"):
        garmin_client.call(lambda c: None)


def test_token_server_errors_are_not_blamed_on_the_key(authenticator):
    authenticator.failure = http_error(503)
    with pytest.raises(HttpError):
        garmin_client.call(lambda c: None)


def test_missing_key_explains_how_to_fix(authenticator, monkeypatch):
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY")
    with pytest.raises(garmin_client.ApiKeyError, match="personalApiToken") as error:
        garmin_client.call(lambda c: None)
    assert "garmin-personal-mcp auth" in str(error.value)
    assert "--api-key" not in str(error.value)


def test_a_reply_without_a_token_is_not_blamed_on_the_key(authenticator):
    authenticator.failure = GarminPersonalApiError("not a JWT")
    with pytest.raises(GarminPersonalApiError, match="not a JWT.*captive portal"):
        garmin_client.call(lambda c: None)


def test_a_401_that_survives_a_fresh_token_explains_how_to_fix(authenticator):
    def op(client):
        raise http_error(401)

    with pytest.raises(HttpError) as error:
        garmin_client.call(op)
    assert len(authenticator.requests) == 2
    message = garmin_client.explain(error.value)
    assert "accepted the key but refused this request" in message
    assert "try again later" in message


def test_a_web_page_rejecting_the_key_points_at_the_proxy(authenticator):
    authenticator.failure = HttpError(
        status_code=403, method="POST", url="/fake", response_text="<html>blocked"
    )
    with pytest.raises(garmin_client.ApiKeyError, match="proxy or firewall"):
        garmin_client.call(lambda c: None)


@pytest.mark.parametrize("value", ["", "  "])
def test_an_empty_env_var_hiding_a_saved_key_is_named(
    authenticator, monkeypatch, value
):
    auth.save_key("saved-key")
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", value)
    with pytest.raises(garmin_client.ApiKeyError, match="set but empty"):
        garmin_client.call(lambda c: None)
    assert authenticator.requests == []


@pytest.mark.parametrize("separator", ["\n", "\u201d", "\u200b"])
def test_a_key_that_cannot_go_in_a_header_is_rejected_without_showing_it(
    authenticator, monkeypatch, separator
):
    key = f"first-half{separator}second-half"
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", key)
    with pytest.raises(garmin_client.ApiKeyError, match="special character") as env:
        garmin_client.call(lambda c: None)
    assert "GARMIN_PERSONAL_API_KEY" in str(env.value)

    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY")
    auth.save_key(key)
    with pytest.raises(garmin_client.ApiKeyError, match="mcp auth") as saved:
        garmin_client.call(lambda c: None)

    assert "half" not in str(env.value) + str(saved.value)
    assert authenticator.requests == []


def test_long_error_bodies_are_truncated():
    error = HttpError(
        status_code=503, method="GET", url="/fake", response_text="<p>" * 50_000
    )
    text = garmin_client.error_text(error)
    assert text.startswith("GET /fake returned HTTP 503")
    assert text.endswith("(truncated)")
    assert len(text) < 600


def unreadable(path):
    # chmod doesn't stop root, which CI containers often run as; a directory
    # in the file's place fails for everyone.
    path.mkdir(parents=True)


def test_an_unreadable_key_file_is_named(authenticator, monkeypatch):
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY")
    unreadable(config.key_file())
    with pytest.raises(garmin_client.LocalFileError, match="Couldn't read the key"):
        garmin_client.call(lambda c: None)


def test_a_key_file_that_is_not_utf8_says_how_to_fix_it(authenticator, monkeypatch):
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY")
    config.key_file().parent.mkdir(parents=True)
    config.key_file().write_bytes("the-key".encode("utf-16"))
    with pytest.raises(garmin_client.LocalFileError, match="isn't UTF-8.*mcp auth"):
        garmin_client.call(lambda c: None)


@pytest.mark.parametrize(
    "failure",
    [
        PermissionError(13, "Permission denied", "/cache"),
        OSError(28, "No space left on device"),
    ],
)
def test_an_unusable_token_cache_is_named(authenticator, failure):
    authenticator.failure = failure
    with pytest.raises(garmin_client.LocalFileError, match="token cache /cache"):
        garmin_client.call(lambda c: None)


def test_a_damaged_token_cache_says_to_delete_it(monkeypatch, tmp_path):
    cache = tmp_path / "bearer-token.json"
    cache.write_bytes(b"\xff\xfe{\x00")
    monkeypatch.setattr(
        garmin_client,
        "PersonalApiAuthenticator",
        lambda: PersonalApiAuthenticator(bearer_token_cache_file=cache),
    )
    with pytest.raises(garmin_client.LocalFileError, match="Delete it"):
        garmin_client.call(lambda c: None, api_key="the-key")


@pytest.mark.parametrize(
    "failure",
    [
        requests.ConnectionError("refused"),
        ConnectionResetError(104, "Connection reset by peer"),
        OSError("Could not find a suitable TLS CA certificate bundle"),
    ],
)
def test_network_errors_pass_through(authenticator, failure):
    authenticator.failure = failure
    with pytest.raises(type(failure)):
        garmin_client.call(lambda c: None)


def test_a_web_page_401_on_a_data_request_points_at_the_proxy():
    error = HttpError(
        status_code=401, method="GET", url="/fake", response_text="<html>sign in"
    )
    message = garmin_client.explain(error)
    assert "proxy or firewall" in message
    assert "accepted the key" not in message
