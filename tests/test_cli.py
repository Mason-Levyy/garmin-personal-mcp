import logging
import sys

import pytest

from garmin_personal_mcp import auth, cli, server


def test_transport_security_accepts_an_extra_host_on_any_port():
    settings = cli.transport_security(["box.example.ts.net"])
    assert "box.example.ts.net:*" in settings.allowed_hosts
    assert "127.0.0.1:*" in settings.allowed_hosts
    assert "https://box.example.ts.net:*" in settings.allowed_origins


def test_transport_security_accepts_ipv6_loopback():
    settings = cli.transport_security([])
    assert "[::1]:*" in settings.allowed_hosts
    assert "http://[::1]:*" in settings.allowed_origins


def test_check_only_applies_to_auth(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["garmin-personal-mcp", "--check"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 2


def test_auth_check_exit_code(monkeypatch):
    monkeypatch.setattr(auth, "run_check", lambda: 1)
    monkeypatch.setattr(sys, "argv", ["garmin-personal-mcp", "auth", "--check"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 1


@pytest.fixture
def runs(monkeypatch):
    calls = []
    monkeypatch.setattr(server.mcp, "run", lambda **kwargs: calls.append(kwargs))
    return calls


def test_http_flags_without_http_warn_and_still_serve_stdio(
    monkeypatch, runs, caplog, capsys
):
    monkeypatch.setattr(
        sys, "argv", ["garmin-personal-mcp", "--port", "9999", "--host", "0.0.0.0"]
    )
    with caplog.at_level(logging.WARNING):
        cli.main()
    assert runs == [{}]
    assert "--host, --port only apply with --http; serving stdio" in caplog.text
    assert capsys.readouterr().out == ""


def test_allowed_host_without_http_warns(monkeypatch, runs, caplog):
    monkeypatch.setattr(
        sys, "argv", ["garmin-personal-mcp", "--allowed-host", "box.example.ts.net"]
    )
    with caplog.at_level(logging.WARNING):
        cli.main()
    assert runs == [{}]
    assert "--allowed-host only applies with --http" in caplog.text


def test_plain_stdio_and_http_do_not_warn(monkeypatch, runs, caplog):
    with caplog.at_level(logging.WARNING):
        monkeypatch.setattr(sys, "argv", ["garmin-personal-mcp"])
        cli.main()
        monkeypatch.setattr(
            sys, "argv", ["garmin-personal-mcp", "--http", "--port", "9999"]
        )
        cli.main()
    assert caplog.text == ""
    assert runs[0] == {}
    assert runs[1]["port"] == 9999
    assert runs[1]["host"] == "127.0.0.1"


def test_http_keeps_its_defaults(monkeypatch, runs):
    monkeypatch.setattr(sys, "argv", ["garmin-personal-mcp", "--http"])
    cli.main()
    assert runs[0]["transport"] == "streamable-http"
    assert runs[0]["host"] == "127.0.0.1"
    assert runs[0]["port"] == 8491
    allowed = runs[0]["transport_security"].allowed_hosts
    assert allowed == cli.transport_security([]).allowed_hosts


def test_auth_warns_about_serving_flags(monkeypatch, caplog):
    monkeypatch.setattr(auth, "run_check", lambda: 0)
    monkeypatch.setattr(
        sys, "argv", ["garmin-personal-mcp", "auth", "--check", "--http", "--port", "1"]
    )
    with caplog.at_level(logging.WARNING), pytest.raises(SystemExit):
        cli.main()
    assert "auth ignores --http, --port, which only apply when serving" in caplog.text
