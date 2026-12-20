"""Work out which server block and location block answer a request, and why.

The rules here follow nginx's own matching order. Every decision comes with a
line of reasoning, because the point of the tool is the reasoning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from .parse import Config, Directive, first


class MatchError(Exception):
    """The request cannot be answered from this configuration."""


@dataclass
class Server:
    block: Directive
    ports: List[int]
    names: List[str]
    defaults: List[int]

    @property
    def where(self) -> str:
        return self.block.where


@dataclass
class Location:
    block: Directive
    modifier: str
    pattern: str
    parents: List[Directive] = field(default_factory=list)

    @property
    def where(self) -> str:
        return self.block.where

    def label(self) -> str:
        if self.modifier == "@":
            return f"named location {self.pattern}"
        if self.modifier:
            return f"location {self.modifier} {self.pattern}"
        return f"location {self.pattern}"


def _parse_listen(args: Sequence[str]) -> Optional[int]:
    if not args:
        return 80
    address = args[0]
    if address.startswith("unix:"):
        return None
    if address.startswith("["):
        tail = address.split("]", 1)[1]
        return int(tail[1:]) if tail.startswith(":") and tail[1:].isdigit() else 80
    if address.isdigit():
        return int(address)
    if ":" in address:
        port = address.rsplit(":", 1)[1]
        if port.isdigit():
            return int(port)
    return 80


def server_blocks(config: Config) -> List[Directive]:
    """Every server block, whether it sits inside http{} or came from an included file.

    `nginx -T` prints each file separately, so a server block from an included
    file appears at the top level of the dump even though nginx reads it inside
    http{}. Both shapes count.
    """
    out: List[Directive] = []
    for block in config.blocks:
        if block.name == "server":
            out.append(block)
    for http in config.http():
        for block in http.children or []:
            if block.name == "server":
                out.append(block)
    return out


def servers(config: Config) -> List[Server]:
    found: List[Server] = []
    for block in server_blocks(config):
        ports: List[int] = []
        defaults: List[int] = []
        listens = [d for d in (block.children or []) if d.name == "listen"]
        if not listens:
            ports.append(80)
        for listen in listens:
            port = _parse_listen(listen.args)
            if port is None:
                continue
            ports.append(port)
            if "default_server" in listen.args or "default" in listen.args:
                defaults.append(port)
        names = []
        name_directive = first(block.children or [], "server_name")
        if name_directive:
            names = [a.strip('"').strip("'") for a in name_directive.args]
        found.append(Server(block, ports, names, defaults))
    return found


def _host_matches(pattern: str, host: str) -> bool:
    if pattern.startswith("~"):
        flags = re.IGNORECASE if pattern.startswith("~*") else 0
        expression = pattern[2:] if pattern.startswith("~*") else pattern[1:]
        try:
            return re.search(expression, host, flags) is not None
        except re.error:
            return False
    if pattern.startswith("*."):
        return host.endswith(pattern[1:]) or host == pattern[2:]
    if pattern.endswith(".*"):
        return host.startswith(pattern[:-1])
    return pattern.lower() == host


def pick_server(candidates: List[Server], port: int,
                host: str) -> Tuple[Server, List[str], bool]:
    """nginx's server_name order: exact, leading wildcard, trailing wildcard, regex, default."""
    trace: List[str] = []
    listening = [s for s in candidates if port in s.ports]
    if not listening:
        raise MatchError(f"no server block listens on port {port}")

    host = host.lower().rstrip(".")

    for server in listening:
        for name in server.names:
            if not name.startswith("~") and not name.startswith("*") and not name.endswith("*"):
                if name.lower() == host:
                    trace.append(f'exact server_name "{name}" matches {host} ({server.where})')
                    return server, trace, True
    trace.append("no exact server_name matches")

    leading = []
    for server in listening:
        for name in server.names:
            if name.startswith("*."):
                leading.append((len(name), name, server))
    for _length, name, server in sorted(leading, key=lambda item: -item[0]):
        if _host_matches(name, host):
            trace.append(f'wildcard server_name "{name}" matches {host} ({server.where})')
            return server, trace, True
    trace.append("no leading-wildcard server_name matches")

    trailing = []
    for server in listening:
        for name in server.names:
            if name.endswith(".*"):
                trailing.append((len(name), name, server))
    for _length, name, server in sorted(trailing, key=lambda item: -item[0]):
        if _host_matches(name, host):
            trace.append(f'wildcard server_name "{name}" matches {host} ({server.where})')
            return server, trace, True
    trace.append("no trailing-wildcard server_name matches")

    for server in listening:
        for name in server.names:
            if name.startswith("~"):
                if _host_matches(name, host):
                    trace.append(f'regex server_name {name} matches {host} ({server.where})')
                    return server, trace, True
    trace.append("no regex server_name matches")

    for server in listening:
        if port in server.defaults:
            trace.append(f"no server_name matched, so the default_server for port {port} "
                         f"answers ({server.where})")
            return server, trace, False

    trace.append(f"no server_name matched and no default_server is set on port {port}, "
                 f"so the first server block on that port answers ({listening[0].where})")
    return listening[0], trace, False


def _locations(block: Directive, parents: List[Directive]) -> List[Location]:
    out = []
    for child in block.children or []:
        if child.name != "location":
            continue
        args = child.args
        if not args:
            continue
        if args[0] in ("=", "^~", "~", "~*") and len(args) > 1:
            out.append(Location(child, args[0], args[1], parents))
        elif args[0].startswith("@"):
            out.append(Location(child, "@", args[0], parents))
        else:
            out.append(Location(child, "", args[0], parents))
    return out


def _regex_matches(location: Location, uri: str) -> bool:
    flags = re.IGNORECASE if location.modifier == "~*" else 0
    try:
        return re.search(location.pattern, uri, flags) is not None
    except re.error:
        return False


def pick_location(block: Directive, uri: str,
                  parents: Optional[List[Directive]] = None) -> Tuple[Optional[Location], List[str]]:
    """nginx's location order, applied again inside the winning location."""
    trace: List[str] = []
    parents = list(parents or [])
    locations = _locations(block, parents)
    if not locations:
        return None, trace

    for location in locations:
        if location.modifier == "=" and location.pattern == uri:
            trace.append(f"exact match: location = {location.pattern} ({location.where})")
            return location, trace
    trace.append("exact match: none")

    prefixes = [loc for loc in locations
                if loc.modifier in ("", "^~") and uri.startswith(loc.pattern)]
    prefixes.sort(key=lambda loc: -len(loc.pattern))
    longest = prefixes[0] if prefixes else None
    if longest:
        trace.append(f"longest prefix: {longest.pattern} ({longest.where})")
    else:
        trace.append("longest prefix: none")

    if longest and longest.modifier == "^~":
        trace.append("that prefix is ^~, so regular expressions are skipped")
        chosen, inner = pick_location(longest.block, uri, parents + [longest.block])
        trace.extend(f"inside {longest.pattern}: {line}" for line in inner)
        return chosen or longest, trace

    for location in locations:
        if location.modifier in ("~", "~*"):
            if _regex_matches(location, uri):
                trace.append(f"first matching regex: {location.pattern} ({location.where})")
                return location, trace
    if any(loc.modifier in ("~", "~*") for loc in locations):
        trace.append("no regex matched")

    if longest:
        trace.append("so the longest prefix answers")
        chosen, inner = pick_location(longest.block, uri, parents + [longest.block])
        trace.extend(f"inside {longest.pattern}: {line}" for line in inner)
        return chosen or longest, trace
    return None, trace


def chain(server: Server, location: Optional[Location]) -> List[Directive]:
    """Directives from the server block down to the chosen location, outermost first."""
    blocks: List[Directive] = [server.block]
    if location is not None:
        blocks.extend(location.parents)
        blocks.append(location.block)
    return blocks


def _all_blocks(root: Directive) -> List[Directive]:
    out: List[Directive] = []
    for child in root.children or []:
        out.append(child)
        if child.children:
            out.extend(_all_blocks(child))
    return out


def inherited(blocks: List[Directive], name: str) -> Optional[Directive]:
    """Innermost definition wins; nginx inherits these downward."""
    found = None
    for block in blocks:
        for directive in block.children or []:
            if directive.name == name:
                found = directive
    return found


def all_directives(blocks: List[Directive], name: str) -> List[Directive]:
    out = []
    for block in blocks:
        out.extend([d for d in (block.children or []) if d.name == name])
    return out
