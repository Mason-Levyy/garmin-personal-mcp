from mcp.server.mcpserver import MCPServer

from . import config

GROUPS = {
    "common": (
        "garmin_get_day",
        "garmin_get_daily_summaries",
        "garmin_get_sleep",
        "garmin_get_sleep_summaries",
        "garmin_get_hrv_summaries",
        "garmin_search_activities",
        "garmin_get_activity",
        "garmin_get_profile",
    ),
    "daily": (
        "garmin_get_day",
        "garmin_get_daily_summary",
        "garmin_get_daily_summaries",
        "garmin_get_steps",
        "garmin_get_stress",
        "garmin_get_hydration",
        "garmin_get_body_battery",
        "garmin_get_heart_rate",
        "garmin_get_spo2",
        "garmin_get_wellness_activities",
    ),
    "sleep": (
        "garmin_get_sleep",
        "garmin_get_sleep_summaries",
        "garmin_get_hrv",
        "garmin_get_hrv_summaries",
    ),
    "activities": (
        "garmin_search_activities",
        "garmin_get_activity_types",
        "garmin_get_activity",
        "garmin_get_activity_workouts",
        "garmin_get_activity_laps",
        "garmin_analyze_activity",
        "garmin_download_activity",
    ),
    "body": (
        "garmin_get_weight",
        "garmin_get_weight_goals",
        "garmin_get_food_log",
    ),
    "profile": (
        "garmin_get_profile",
        "garmin_get_heart_rate_zones",
        "garmin_get_vo2_max",
        "garmin_get_fitness_age",
    ),
    "cycle": (
        "garmin_get_menstrual_cycle",
        "garmin_get_menstrual_day",
    ),
}
ALL_TOOLS = frozenset(name for names in GROUPS.values() for name in names)


class ToolSelectionError(ValueError):
    pass


def selected_tools(selection: str) -> frozenset[str]:
    entries = [entry.strip().lower() for entry in selection.split(",")]
    entries = [entry for entry in entries if entry]
    unknown = [e for e in entries if e not in GROUPS and e not in ALL_TOOLS]
    if unknown:
        raise ToolSelectionError(
            f"{config.TOOLS_ENV_VAR} has no group or tool named "
            f"{', '.join(dict.fromkeys(unknown))}. Separate names with commas, using these groups: "
            f"{', '.join(GROUPS)}; or full tool names such as garmin_get_weight. "
            "Unset it to offer every tool."
        )
    if not entries:
        return ALL_TOOLS
    return frozenset(name for entry in entries for name in GROUPS.get(entry, (entry,)))


def limit_tools(mcp: MCPServer, selection: str) -> None:
    for name in sorted(ALL_TOOLS - selected_tools(selection)):
        mcp.remove_tool(name)
