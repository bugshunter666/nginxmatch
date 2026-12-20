"""Command line entry point for nginxmatch."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from . import __version__
from .match import MatchError, pick_location, pick_server, servers
from .parse import ConfigError, parse
from .resolve import not_simulated, resolve

EXIT_ANSWERED = 0
EXIT_FALLBACK = 1
EXIT_REFUSED = 2
EXIT_USAGE = 3


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {message}", file=sys.stderr)
        raise SystemExit(EXIT_USAGE)


def render(host: str, port: int, uri: str, server_trace: List[str], location_trace: List[str],
           chosen_server, chosen_location, result, notes: List[str], fallback: bool) -> str:
    out = [f"nginxmatch {__version__}",
           f"request: host {host}  port {port}  uri {uri}",
           "",
           "SERVER"]
    out.extend("  " + line for line in server_trace)
    out.append(f"  answering server block: {chosen_server.where}"
               + (f" (server_name {' '.join(chosen_server.names)})" if chosen_server.names
                  else " (no server_name)"))
    out.append("")
    out.append("LOCATION")
    if location_trace:
        out.extend("  " + line for line in location_trace)
    else:
        out.append("  this server block has no location blocks")
    if chosen_location is not None:
        out.append(f"  chosen: {chosen_location.label()}  ({chosen_location.where})")
    out.append("")
    out.append("RESULT")
    out.extend("  " + line for line in result.lines)
    if result.also:
        out.append("")
        out.append("ALSO IN THIS BLOCK")
        out.extend("  " + line for line in result.also)
    if notes:
        out.append("")
        out.append("NOT SIMULATED")
        out.extend("  - " + note for note in notes)
    if fallback:
        out.append("")
        out.append("WARNING")
        out.append("  no server_name matched this host: nginx answers with the default server "
                   "for this port, which is probably not the block you meant.")
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    parser = Parser(
        prog="nginxmatch",
        description="Say which server block and location block answer a request, and why.",
        epilog="Examples:\n"
               "  nginx -T > dump.txt; nginxmatch --config dump.txt --host example.com --uri /api/x\n"
               "  nginx -T | nginxmatch --config - --host example.com --uri /",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--config", required=True,
                        help="a config file, or - to read `nginx -T` output from stdin")
    parser.add_argument("--host", default="", help="Host header, e.g. example.com")
    parser.add_argument("--port", type=int, default=80, help="port the connection arrived on")
    parser.add_argument("--uri", default="/", help="request URI, including the query string")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--version", action="version", version=f"nginxmatch {__version__}")
    args = parser.parse_args(argv)

    if not args.uri.startswith("/"):
        print(f"nginxmatch: --uri must start with /, got {args.uri!r}", file=sys.stderr)
        return EXIT_USAGE
    if not args.host:
        print("nginxmatch: --host is required: server_name matching needs a Host header",
              file=sys.stderr)
        return EXIT_USAGE

    try:
        if args.config == "-":
            text = sys.stdin.read()
            default_file = "stdin"
        else:
            with open(args.config, "r", encoding="utf-8") as handle:
                text = handle.read()
            default_file = args.config
        config = parse(text, default_file)
    except OSError as exc:
        print(f"nginxmatch: cannot read {args.config}: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except ConfigError as exc:
        print(f"nginxmatch: cannot read this as nginx configuration: {exc}", file=sys.stderr)
        return EXIT_REFUSED

    candidates = servers(config)
    if not candidates:
        print("nginxmatch: no server block found: is this an nginx configuration?",
              file=sys.stderr)
        return EXIT_REFUSED

    try:
        chosen_server, server_trace, matched_by_name = pick_server(candidates, args.port, args.host)
    except MatchError as exc:
        print(f"nginxmatch: {exc}", file=sys.stderr)
        print(f"nginxmatch: {len(candidates)} server block(s) found, on ports "
              f"{sorted({p for s in candidates for p in s.ports})}", file=sys.stderr)
        return EXIT_FALLBACK

    # nginx matches locations against the URI without the query string
    match_uri = args.uri.split("?", 1)[0]
    chosen_location, location_trace = pick_location(chosen_server.block, match_uri)
    result = resolve(config, chosen_server, chosen_location, match_uri)
    notes = not_simulated(config, chosen_server, chosen_location)

    if args.json:
        print(json.dumps({
            "tool": "nginxmatch",
            "version": __version__,
            "request": {"host": args.host, "port": args.port, "uri": args.uri},
            "server": {
                "file": chosen_server.where,
                "server_name": chosen_server.names,
                "matched_by_name": matched_by_name,
                "trace": server_trace,
            },
            "location": {
                "file": chosen_location.where if chosen_location else None,
                "pattern": chosen_location.pattern if chosen_location else None,
                "modifier": chosen_location.modifier if chosen_location else None,
                "trace": location_trace,
            },
            "result": result.lines,
            "also": result.also,
            "served": result.served,
            "not_simulated": notes,
        }, indent=2))
    else:
        print(render(args.host, args.port, args.uri, server_trace, location_trace,
                     chosen_server, chosen_location, result, notes, not matched_by_name))

    return EXIT_ANSWERED if matched_by_name else EXIT_FALLBACK


if __name__ == "__main__":
    raise SystemExit(main())
