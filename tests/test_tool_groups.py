import asyncio
import os
import sys

import pytest
from mcp import Client, StdioServerParameters

from garmin_personal_mcp import cli, server, tool_groups


def test_groups_cover_exactly_the_tools_the_server_has():
    registered = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert tool_groups.ALL_TOOLS == registered


@pytest.mark.parametrize("selection", ["", "  ", ","])
def test_an_empty_selection_offers_every_tool(selection):
    assert tool_groups.selected_tools(selection) == tool_groups.ALL_TOOLS


def test_groups_and_tool_names_combine():
    selected = tool_groups.selected_tools(" Sleep, garmin_get_weight,")
    assert selected == {*tool_groups.GROUPS["sleep"], "garmin_get_weight"}


def test_an_unknown_name_stops_startup_and_lists_the_groups(monkeypatch, capsys):
    monkeypatch.setenv("GARMIN_MCP_TOOLS", "sleep,slep,slep")
    monkeypatch.setattr(sys, "argv", ["garmin-personal-mcp"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 2
    captured = capsys.readouterr()
    assert "no group or tool named slep." in captured.err
    assert "common, daily, sleep" in captured.err
    assert captured.out == ""


def test_stdio_offers_only_the_selected_tools():
    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "garmin_personal_mcp.cli"],
            env={**os.environ, "GARMIN_MCP_TOOLS": "cycle,garmin_get_steps"},
        )
        async with Client(params) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == {
                "garmin_get_menstrual_cycle",
                "garmin_get_menstrual_day",
                "garmin_get_steps",
            }

    asyncio.run(exercise())
