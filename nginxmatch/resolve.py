"""What the chosen block actually does with the request."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .match import Location, Server, all_directives, chain, inherited
from .parse import Config, Directive, first


REPORTED = {"root", "alias", "index", "try_files", "proxy_pass", "return",
            "fastcgi_pass", "uwsgi_pass", "grpc_pass", "server_name", "listen"}


@dataclass
class Result:
    lines: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    also: List[str] = field(default_factory=list)
    served: Optional[str] = None


def args_text(args: List[str]) -> str:
    """Directive arguments as they would be written in the file."""
    parts = []
    for arg in args:
        if " " in arg or "\\" in arg or '"' in arg:
            parts.append('"' + arg.replace('"', '\\"') + '"')
        else:
            parts.append(arg)
    return " ".join(parts)


def extras(location: Optional[Location]) -> List[str]:
    """Directives in the chosen block that change the answer without deciding it."""
    if location is None:
        return []
    out = []
    for directive in location.block.children or []:
        if directive.name in REPORTED or directive.name in ("location", "if"):
            continue
        out.append(f"{directive.name} {args_text(directive.args)};  ({directive.where})")
    return out


def _join(base: str, tail: str) -> str:
    base = base.rstrip("/")
    tail = tail.lstrip("/")
    return f"{base}/{tail}" if tail else base + "/"


def _root_path(blocks: List[Directive], uri: str) -> Optional[str]:
    root = inherited(blocks, "root")
    if not root or not root.args:
        return None
    return _join(root.args[0], uri)


def _named(server: Server, name: str) -> Optional[Location]:
    for child in server.block.children or []:
        if child.name == "location" and child.args and child.args[0] == name:
            return Location(child, "@", name)
    return None


def resolve(config: Config, server: Server, location: Optional[Location], uri: str,
            depth: int = 0) -> Result:
    result = _resolve(config, server, location, uri, depth)
    if depth == 0:
        result.also = extras(location)
    return result


def _resolve(config: Config, server: Server, location: Optional[Location], uri: str,
             depth: int = 0) -> Result:
    result = Result()
    blocks = chain(server, location)

    returns = inherited(blocks, "return")
    if returns:
        result.lines.append(f"return {args_text(returns.args)};  ({returns.where})")
        result.lines.append("the request stops here. Variables in the response are not expanded.")
        return result

    for name, label in (("proxy_pass", "proxied"), ("fastcgi_pass", "passed to FastCGI"),
                        ("uwsgi_pass", "passed to uwsgi"), ("grpc_pass", "passed to gRPC")):
        directive = inherited(blocks, name)
        if directive:
            target = args_text(directive.args)
            result.lines.append(f"{name} {target};  ({directive.where})")
            result.lines.append(f"{label}: the request is handed to {target}. Nothing was "
                                f"contacted, and no upstream or DNS name was resolved.")
            return result

    alias = inherited(blocks, "alias")
    root = inherited(blocks, "root")
    index = inherited(blocks, "index")
    try_files = inherited(blocks, "try_files")

    if alias:
        if location is not None and location.modifier in ("~", "~*"):
            result.lines.append(f"alias {args_text(alias.args)};  ({alias.where})")
            result.notes.append("alias inside a regex location needs capture groups to resolve; "
                                "the path is not computed here")
            return result
        prefix = location.pattern if location is not None else ""
        tail = uri[len(prefix):] if prefix and uri.startswith(prefix) else uri
        path = _join(alias.args[0], tail) if tail else alias.args[0]
        result.lines.append(f"alias {args_text(alias.args)};  ({alias.where})")
        result.served = path
        result.lines.append(f"would serve {path}")
        return result

    if try_files:
        result.lines.append(f"try_files {args_text(try_files.args)};  ({try_files.where})")
        if root:
            result.lines.append(f"root {root.args[0]};  ({root.where})")
        base = root.args[0] if root and root.args else None
        tries: List[str] = []
        fallback = try_files.args[-1]
        for candidate in try_files.args[:-1]:
            if candidate == "$uri":
                tries.append(_join(base, uri) if base else uri)
            elif candidate == "$uri/":
                candidate = _join(base, uri) if base else uri
                tries.append(candidate if candidate.endswith("/") else candidate + "/")
            elif candidate.startswith("$"):
                tries.append(f"{candidate} (a variable, not expanded)")
            elif base:
                tries.append(_join(base, candidate))
            else:
                tries.append(candidate)
        described = ", then ".join(tries) if tries else "(no candidates)"
        if fallback.startswith("="):
            described += f", then status {fallback[1:]}"
        elif fallback.startswith("@"):
            described += f", then named location {fallback}"
        else:
            described += f", then {_join(base, fallback) if base else fallback}"
        result.lines.append(f"tries in order: {described}")
        result.lines.append("nothing was checked on disk: this is what the configuration says, "
                            "not what the filesystem holds.")
        if fallback.startswith("@") and depth < 3:
            named = _named(server, fallback)
            if named:
                inner = resolve(config, server, named, uri, depth + 1)
                result.lines.append(f"named location {fallback} ({named.where}) does:")
                result.lines.extend("  " + line for line in inner.lines)
                result.notes.extend(inner.notes)
        return result

    if root:
        result.lines.append(f"root {root.args[0]};  ({root.where})")
        path = _join(root.args[0], uri)
        if uri.endswith("/"):
            if index and index.args:
                result.lines.append(f"index {args_text(index.args)};  ({index.where})")
            else:
                result.lines.append("no index directive, so nginx looks for index.html")
            result.served = path
            result.lines.append(f"would serve {path} with the first index file that exists")
        else:
            result.served = path
            result.lines.append(f"would serve {path}")
        return result

    result.lines.append("no return, proxy_pass, try_files, alias or root in this block")
    result.lines.append("nginx would answer with its default response for this location.")
    return result


def not_simulated(config: Config, server: Server, location: Optional[Location]) -> List[str]:
    notes: List[str] = []
    blocks = chain(server, location)
    if any(d.name == "if" for block in blocks for d in (block.children or [])):
        notes.append("if blocks are present and were not evaluated: nginx evaluates them per "
                     "request and they can change the answer")
    rewrites = all_directives(blocks, "rewrite")
    if rewrites:
        places = ", ".join(d.where for d in rewrites)
        notes.append(f"rewrite is present ({places}) and was not simulated: a rewrite can restart "
                     f"location matching")
    maps = [b for b in config.blocks if b.name == "map"]
    for http in config.http():
        maps.extend([b for b in (http.children or []) if b.name == "map"])
    if maps:
        notes.append("map blocks are not evaluated: variables built by map keep their $name")
    return notes
