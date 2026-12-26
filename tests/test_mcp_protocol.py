import asyncio
import json
import sys

import requests
from conftest import FakeClient
from fit_files import LAP, LAP_LAYOUT, definition, fit_file, lap_values, message, zipped
from garmin_personal_api import HttpError
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from garmin_personal_mcp import __version__, cli, garmin_client, server


def test_server_reports_the_package_version():
    async def exercise():
        async with Client(server.mcp) as client:
            info = client.server_info
            assert info.name == "garmin"
            assert info.version == __version__
            assert client.instructions == server.INSTRUCTIONS

    asyncio.run(exercise())


def test_stdio_lists_tools_and_returns_input_errors():
    async def exercise():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "garmin_personal_mcp.cli"]
        )
        async with Client(params) as client:
            tools = (await client.list_tools()).tools
            assert len(tools) == 30
            for tool in tools:
                annotations = tool.annotations
                assert annotations.open_world_hint is True
                if tool.name == "garmin_download_activity":
                    assert annotations.read_only_hint is False
                    assert annotations.destructive_hint is False
                    assert annotations.idempotent_hint is True
                else:
                    assert annotations.read_only_hint is True

            result = await client.call_tool(
                "garmin_get_steps", {"start": "2026-01-02", "end": "2026-01-01"}
            )
            assert result.is_error
            assert (
                "start (2026-01-02) must be on or before end (2026-01-01); swap them"
                in result.content[0].text
            )

    asyncio.run(exercise())


def test_http_rejects_unapproved_hosts():
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    headers = {"accept": "application/json, text/event-stream"}
    for extra_hosts in ([], ["example.test"]):
        app = MCPServer("test").streamable_http_app(
            transport_security=cli.transport_security(extra_hosts)
        )
        with TestClient(app) as client:
            for host in ("127.0.0.1:8491", "localhost:8491", "[::1]:8491"):
                local = client.post(
                    "/mcp", headers={**headers, "host": host}, json=request
                )
                assert local.status_code == 200, host
            other = client.post(
                "/mcp", headers={**headers, "host": "example.test:8491"}, json=request
            )
            if extra_hosts:
                assert other.status_code == 200
            else:
                assert other.status_code == 421


def test_client_receives_data_and_expected_errors(monkeypatch, tmp_path):
    fake = FakeClient({"search/activities": []})
    monkeypatch.setattr(garmin_client, "call", lambda op: op(fake))
    monkeypatch.setenv("GARMIN_MCP_DOWNLOAD_DIR", str(tmp_path / "downloads"))

    async def exercise():
        async with Client(server.mcp) as client:
            result = await client.call_tool("garmin_search_activities", {})
            assert not result.is_error
            assert json.loads(result.content[0].text) == {"results": []}

            result = await client.call_tool("garmin_get_hrv", {"date": "2026-01-01"})
            assert not result.is_error
            assert json.loads(result.content[0].text) == server.NO_DATA

            result = await client.call_tool(
                "garmin_download_activity", {"activity_id": 1, "directory": ".."}
            )
            assert result.is_error
            assert "directory must be inside" in result.content[0].text
            assert "GARMIN_MCP_DOWNLOAD_DIR" in result.content[0].text

            result = await client.call_tool("garmin_search_activities", {"north": 1})
            assert result.is_error
            assert "all four" in result.content[0].text

            def rejected_key(op):
                raise garmin_client.ApiKeyError(garmin_client.RECONNECT_HINT)

            monkeypatch.setattr(garmin_client, "call", rejected_key)
            result = await client.call_tool("garmin_get_profile", {})
            assert result.is_error
            assert garmin_client.RECONNECT_HINT in result.content[0].text

            def unexpected_error(op):
                raise RuntimeError("private diagnostic")

            monkeypatch.setattr(garmin_client, "call", unexpected_error)
            result = await client.call_tool("garmin_get_profile", {})
            assert result.is_error
            assert "private diagnostic" not in result.content[0].text

    asyncio.run(exercise())


def test_client_sees_why_garmin_requests_failed(monkeypatch):
    def failing_with(exc):
        def call(op):
            raise exc

        return call

    def http_error(status, text):
        return HttpError(
            status_code=status,
            method="GET",
            url="https://apis.garmin.com/wellness-api/rest/hrv",
            response_text=text,
        )

    cases = [
        (http_error(429, "rate limited"), ["returned HTTP 429: rate limited", "wait"]),
        (http_error(503, ""), ["returned HTTP 503", "try again later"]),
        (http_error(503, "<p>" * 50_000), ["(truncated)", "try again later"]),
        (http_error(404, "not found"), ["returned HTTP 404: not found"]),
        (
            requests.ConnectionError("connection refused"),
            ["Couldn't reach Garmin (ConnectionError)", "internet connection"],
        ),
        (
            PermissionError(13, "Permission denied", "/downloads/activity-1.zip"),
            ["Couldn't save /downloads/activity-1.zip: Permission denied"],
        ),
        (
            OSError(28, "No space left on device"),
            ["Couldn't save the file: No space left on device"],
        ),
        (
            requests.JSONDecodeError("Expecting value", "<html>maintenance</html>", 0),
            ["Garmin's response wasn't JSON", "Try again later"],
        ),
    ]

    async def exercise():
        async with Client(server.mcp) as client:
            for exc, expected in cases:
                monkeypatch.setattr(garmin_client, "call", failing_with(exc))
                result = await client.call_tool("garmin_get_hrv", {})
                assert result.is_error
                text = result.content[0].text
                for fragment in expected:
                    assert fragment in text
                assert "Personal API key" not in text
                if isinstance(exc, requests.JSONDecodeError):
                    assert "Couldn't reach" not in text

    asyncio.run(exercise())


def test_download_that_is_not_a_zip_tells_the_client_why(monkeypatch, tmp_path):
    fake = FakeClient()
    fake.downloads[123] = b"<html>maintenance</html>"
    monkeypatch.setattr(garmin_client, "call", lambda op: op(fake))
    monkeypatch.setenv("GARMIN_MCP_DOWNLOAD_DIR", str(tmp_path))

    async def exercise():
        async with Client(server.mcp) as client:
            return await client.call_tool(
                "garmin_download_activity", {"activity_id": 123}
            )

    result = asyncio.run(exercise())
    assert result.is_error
    assert "wasn't a ZIP file (24 bytes), so nothing was saved" in (
        result.content[0].text
    )
    assert not (tmp_path / "activity-123.zip").exists()


def call_laps_tool(monkeypatch, archive):
    fake = FakeClient()
    fake.downloads[123] = archive
    monkeypatch.setattr(garmin_client, "call", lambda op: op(fake))

    async def exercise():
        async with Client(server.mcp) as client:
            return await client.call_tool(
                "garmin_get_activity_laps", {"activity_id": 123}
            )

    return asyncio.run(exercise())


def test_laps_come_back_as_results(monkeypatch):
    archive = zipped(
        "123_ACTIVITY.fit",
        fit_file(definition(0, LAP, LAP_LAYOUT), message(0, LAP_LAYOUT, lap_values())),
    )
    result = call_laps_tool(monkeypatch, archive)
    assert not result.is_error
    rows = json.loads(result.content[0].text)["results"]
    assert [row["distance_m"] for row in rows] == [1000.0]


def test_laps_of_an_activity_without_a_fit_file_tell_the_client_why(monkeypatch):
    result = call_laps_tool(monkeypatch, zipped("123_ACTIVITY.gpx", b"<gpx/>"))
    assert result.is_error
    assert "has no FIT file" in result.content[0].text
