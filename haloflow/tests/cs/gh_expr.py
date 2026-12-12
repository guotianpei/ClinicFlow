"""A strict evaluator for the GitHub Actions expression subset the CS workflow uses.

Supported: string literals ('x', '' escapes), integers, true/false/null, context paths
(a.b.c with letters, digits, '_' and '-'), ==, !=, &&, ||, !, parentheses, and the functions
format(), always(), and toJSON() of a context path. Anything else raises Unsupported
(row CG00), so a test can never pass by silently mis-evaluating an unfamiliar construct.

Semantics follow GitHub's documented rules for this subset: && / || return an operand (not a
bool), falsy = false, 0, '', null; string == string is case-insensitive.
"""

from __future__ import annotations

import json
import re
from typing import Any

TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>\d+)|(?P<op>==|!=|&&|\|\||!|\(|\)|,)"
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)*))"
)
EMBED = re.compile(r"\$\{\{(.*?)\}\}", re.S)


class Unsupported(Exception):
    pass


def _tokens(src: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pos = 0
    src = src.rstrip()
    while pos < len(src):
        m = TOKEN.match(src, pos)
        if not m or m.end() == pos:
            raise Unsupported(f"cannot tokenize at {src[pos:]!r}")
        kind = m.lastgroup
        assert kind is not None
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, src: str, ctx: dict[str, Any]) -> None:
        self.t = _tokens(src)
        self.i = 0
        self.ctx = ctx

    def peek(self) -> tuple[str, str] | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, value: str | None = None) -> tuple[str, str]:
        tok = self.peek()
        if tok is None or (value is not None and tok[1] != value):
            raise Unsupported(f"expected {value!r}, got {tok!r}")
        self.i += 1
        return tok

    def parse(self) -> Any:
        v = self.or_()
        if self.peek() is not None:
            raise Unsupported(f"trailing tokens {self.t[self.i :]!r}")
        return v

    def or_(self) -> Any:
        v = self.and_()
        while self.peek() == ("op", "||"):
            self.take()
            r = self.and_()
            v = v if truthy(v) else r
        return v

    def and_(self) -> Any:
        v = self.eq()
        while self.peek() == ("op", "&&"):
            self.take()
            r = self.eq()
            v = r if truthy(v) else v
        return v

    def eq(self) -> Any:
        v = self.unary()
        while self.peek() in (("op", "=="), ("op", "!=")):
            op = self.take()[1]
            r = self.unary()
            same = equal(v, r)
            v = same if op == "==" else not same
        return v

    def unary(self) -> Any:
        if self.peek() == ("op", "!"):
            self.take()
            return not truthy(self.unary())
        return self.atom()

    def atom(self) -> Any:
        tok = self.take()
        kind, val = tok
        if kind == "str":
            return val[1:-1].replace("''", "'")
        if kind == "num":
            return int(val)
        if kind == "op" and val == "(":
            v = self.or_()
            self.take(")")
            return v
        if kind == "name":
            if self.peek() == ("op", "("):
                return self.call(val)
            if val in ("true", "false"):
                return val == "true"
            if val == "null":
                return None
            return self.lookup(val)
        raise Unsupported(f"unexpected token {tok!r}")

    def call(self, name: str) -> Any:
        self.take("(")
        args: list[Any] = []
        if self.peek() != ("op", ")"):
            args.append(self.or_())
            while self.peek() == ("op", ","):
                self.take()
                args.append(self.or_())
        self.take(")")
        if name == "format":
            if not args or not isinstance(args[0], str):
                raise Unsupported("format needs a string")
            return _format(args[0], args[1:])
        if name == "toJSON" and len(args) == 1 and isinstance(args[0], dict):
            return json.dumps(args[0], indent=2)
        if name == "always" and not args:
            return True
        raise Unsupported(f"function {name}")

    def lookup(self, path: str) -> Any:
        cur: Any = self.ctx
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return None
            cur = cur[part]
        return cur


def _format(fmt: str, args: list[Any]) -> str:
    def rep(m: re.Match[str]) -> str:
        idx = int(m.group(1))
        if idx >= len(args):
            raise Unsupported("format index out of range")
        return to_str(args[idx])

    out = re.sub(r"\{(\d+)\}", rep, fmt.replace("{{", "\0").replace("}}", "\1"))
    return out.replace("\0", "{").replace("\1", "}")


def truthy(v: Any) -> bool:
    return v not in (None, False, 0, "")


def to_str(v: Any) -> str:
    if v is None:
        return ""
    if v is True:
        return "true"
    if v is False:
        return "false"
    return str(v)


def equal(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a is b)
    if isinstance(a, int) and isinstance(b, str):
        return b.isdigit() and int(b) == a
    if isinstance(b, int) and isinstance(a, str):
        return a.isdigit() and int(a) == b
    return bool(a == b)


def evaluate(expr: str, ctx: dict[str, Any]) -> Any:
    """Evaluate a bare expression or one wholly wrapped in ${{ }}."""
    s = expr.strip()
    m = EMBED.fullmatch(s)
    if m:
        s = m.group(1)
    return _Parser(s, ctx).parse()


def render(text: str, ctx: dict[str, Any]) -> str:
    """Substitute every ${{ }} in a string (as GitHub does for non-`if` fields)."""
    return EMBED.sub(lambda m: to_str(_Parser(m.group(1), ctx).parse()), text)


def check_supported(text: str) -> None:
    """Raise Unsupported if any embedded expression in ``text`` is outside the subset."""
    for m in EMBED.finditer(text):
        _tokens(m.group(1))
        _Parser(m.group(1), {}).parse()
