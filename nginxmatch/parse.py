"""Parse nginx configuration, including the `nginx -T` dump format.

The dump is a series of files pasted together, each preceded by a line like

    # configuration file /etc/nginx/conf.d/site.conf:

so every directive can keep the file and line it came from.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

MARKER = re.compile(r"^# configuration file (.+):\s*$")


@dataclass
class Directive:
    name: str
    args: List[str]
    file: str
    line: int
    children: Optional[List["Directive"]] = None

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}"

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{self.name} {' '.join(self.args)} @ {self.where}>"


@dataclass
class Config:
    files: List[str] = field(default_factory=list)
    blocks: List[Directive] = field(default_factory=list)

    def http(self) -> List[Directive]:
        return [b for b in self.blocks if b.name == "http"]


class ConfigError(Exception):
    """The text cannot be read as nginx configuration."""


def _split_line(line: str, file: str, number: int):
    """Split one line into tokens: ('word'|'str'|'{'|'}'|';', value)."""
    out = []
    index = 0
    while index < len(line):
        char = line[index]
        if char in " \t\r":
            index += 1
        elif char == "#":
            break
        elif char in "{};":
            out.append((char, char))
            index += 1
        elif char in "\"'":
            quote = char
            index += 1
            buffer = []
            while index < len(line) and line[index] != quote:
                if line[index] == "\\" and index + 1 < len(line):
                    buffer.append(line[index:index + 2])
                    index += 2
                else:
                    buffer.append(line[index])
                    index += 1
            if index >= len(line):
                raise ConfigError(f"{file}:{number}: unterminated quoted string")
            index += 1
            out.append(("str", "".join(buffer)))
        else:
            buffer = []
            while index < len(line) and line[index] not in " \t\r{};#":
                if line[index] == "\\" and index + 1 < len(line):
                    buffer.append(line[index:index + 2])
                    index += 2
                else:
                    buffer.append(line[index])
                    index += 1
            out.append(("word", "".join(buffer)))
    return out


def parse(text: str, default_file: str = "nginx.conf") -> Config:
    """Parse a config file, or the output of `nginx -T`."""
    config = Config()
    current_file = default_file
    current_line = 0
    stack: List[Directive] = []
    pending: List[str] = []
    pending_at = ("", 0)

    def add(directive: Directive) -> None:
        if stack:
            stack[-1].children.append(directive)  # type: ignore[union-attr]
        else:
            config.blocks.append(directive)

    for number, line in enumerate(text.splitlines(), start=1):
        marker = MARKER.match(line)
        if marker:
            current_file = marker.group(1)
            current_line = 0
            config.files.append(current_file)
            continue
        current_line += 1
        number = current_line
        for kind, value in _split_line(line, current_file, number):
            if kind in ("word", "str"):
                if not pending:
                    pending_at = (current_file, number)
                pending.append(value)
            elif kind == "{":
                if not pending:
                    raise ConfigError(f"{current_file}:{number}: block with no name")
                block = Directive(pending[0], pending[1:], pending_at[0], pending_at[1], [])
                add(block)
                stack.append(block)
                pending = []
            elif kind == ";":
                if pending:
                    add(Directive(pending[0], pending[1:], pending_at[0], pending_at[1]))
                pending = []
            elif kind == "}":
                if pending:
                    raise ConfigError(f"{pending_at[0]}:{pending_at[1]}: "
                                      f"directive has no ';'")
                if not stack:
                    raise ConfigError(f"{current_file}:{number}: unexpected '}}'")
                stack.pop()
    if stack:
        raise ConfigError(f"{stack[-1].where}: '{stack[-1].name}' block is never closed")
    if pending:
        raise ConfigError(f"{pending_at[0]}:{pending_at[1]}: directive has no ';'")
    if not config.blocks:
        raise ConfigError("no directives found")
    return config


def find(directives: List[Directive], name: str) -> List[Directive]:
    return [d for d in directives if d.name == name]


def first(directives: List[Directive], name: str) -> Optional[Directive]:
    for directive in directives:
        if directive.name == name:
            return directive
    return None
