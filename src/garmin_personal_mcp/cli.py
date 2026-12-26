import argparse
import logging
import sys

from mcp.server.transport_security import TransportSecuritySettings

from . import __version__

LOOPBACK_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8491


def transport_security(extra_hosts: list[str]) -> TransportSecuritySettings:
    hosts = LOOPBACK_HOSTS + extra_hosts
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts + [f"{host}:*" for host in hosts],
        allowed_origins=[
            f"{scheme}://{host}{port}"
            for scheme in ("http", "https")
            for host in hosts
            for port in ("", ":*")
        ],
    )


def warn_about_ignored_http_flags(args: argparse.Namespace) -> None:
    """Warn on stderr, never stdout: under stdio, stdout carries the MCP
    protocol. A warning rather than an error, so existing configs that carry
    a stray flag keep working."""
    passed = [
        flag
        for flag, value in (
            ("--host", args.host),
            ("--port", args.port),
            ("--allowed-host", args.allowed_host),
        )
        if value is not None
    ]
    logger = logging.getLogger(__name__)
    if args.command == "auth" and args.http:
        passed.insert(0, "--http")
    verb = "applies"
    if len(passed) > 1:
        verb = "apply"
    if args.command == "auth":
        if passed:
            logger.warning(
                "auth ignores %s, which only %s when serving", ", ".join(passed), verb
            )
        return
    if passed and not args.http:
        logger.warning("%s only %s with --http; serving stdio", ", ".join(passed), verb)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="garmin-personal-mcp",
        description="MCP server for the Garmin Connect Personal API (stdio by default).",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["serve", "auth"],
        default="serve",
        help="serve (default) or auth to save your Garmin Personal API key",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="with auth: report whether the saved key works, without prompting",
    )
    parser.add_argument(
        "--http",
        action="store_true",
        help="serve over streamable HTTP instead of stdio",
    )
    # The HTTP-only flags default to None so a value someone passed can be
    # told apart from a default; the real defaults are applied after parsing.
    parser.add_argument(
        "--host", default=None, help=f"HTTP bind host (default {DEFAULT_HOST})"
    )
    parser.add_argument(
        "--port", type=int, default=None, help=f"HTTP port (default {DEFAULT_PORT})"
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=None,
        help="extra Host header to accept over HTTP, e.g. a reverse proxy's hostname",
    )
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()

    if args.check and args.command != "auth":
        parser.error("--check only applies to the auth command")

    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    warn_about_ignored_http_flags(args)

    if args.command == "auth":
        from .auth import run_auth_flow, run_check

        if args.check:
            raise SystemExit(run_check())
        raise SystemExit(run_auth_flow())

    from . import config, tool_groups
    from .server import mcp

    try:
        tool_groups.limit_tools(mcp, config.tool_selection())
    except tool_groups.ToolSelectionError as exc:
        parser.error(str(exc))

    if not args.http:
        mcp.run()
        return
    host = args.host
    if host is None:
        host = DEFAULT_HOST
    port = args.port
    if port is None:
        port = DEFAULT_PORT
    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        transport_security=transport_security(args.allowed_host or []),
    )


if __name__ == "__main__":
    main()
