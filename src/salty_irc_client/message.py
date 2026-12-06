from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from re import Pattern
from typing import ClassVar, Literal, Self, override


class TextCodec(ABC):
    @abstractmethod
    def encode(self) -> str: ...

    @classmethod
    @abstractmethod
    def decode(cls, text: str) -> Self: ...

    @override
    def __str__(self) -> str:
        return self.encode()


@dataclass(frozen=True)
class IrcTagKey(TextCodec):
    """```
    <key>           ::= [ <client_prefix> ] [ <vendor> '/' ] <sequence of letters, digits, hyphens (`-`)>
    <client_prefix> ::= '+'
    <vendor>        ::= <host>
    ```"""

    identifier: str
    include_prefix: bool = False
    vendor: str | None = None

    _PREFIX: ClassVar[str] = "+"
    _FORBIDDEN_CHARS: ClassVar[set[str]] = {"\0", "\r", "\n", " ", ";", "="}

    def __post_init__(self):
        if any(char in self._FORBIDDEN_CHARS for char in self.identifier):
            raise ValueError(
                "tag key name must not contain NUL, CR, LF, space, ';' or '='"
            )

        if "/" in self.identifier:
            raise ValueError("tag key name must not contain '/'")

        if self.vendor is not None and any(
            char in self._FORBIDDEN_CHARS for char in self.vendor
        ):
            raise ValueError(
                "tag vendor must not contain NUL, CR, LF, space, ';' or '='"
            )

        if not self.include_prefix and self.encode().startswith(self._PREFIX):
            raise ValueError("tag key can only start with '+' if include_prefix is set")

    @override
    def encode(self) -> str:
        return f"{self._PREFIX * self.include_prefix}{self.vendor + '/' if self.vendor is not None else ''}{self.identifier}"

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        include_prefix = False
        if text.startswith(cls._PREFIX):
            include_prefix = True
            text = text[1:]

        vendor: str | None = None
        if "/" in text:
            vendor, text = text.rsplit("/", 1)

        return cls(identifier=text, include_prefix=include_prefix, vendor=vendor)


@dataclass(frozen=True)
class IrcTag(TextCodec):
    """```
    <tag>           ::= <key> ['=' <escaped value>]
    <escaped value> ::= <sequence of any characters except NUL, CR, LF, semicolon (`;`) and SPACE>
    ```"""

    key: IrcTagKey
    value: str | None = None
    _FORBIDDEN_VALUE_CHARS: ClassVar[set[str]] = {"\0", "\r", "\n", ";", " "}
    _ESCAPE_TABLE: ClassVar[dict[str, str]] = {
        "\\": r"\\",
        ";": r"\:",
        " ": r"\s",
        "\r": r"\r",
        "\n": r"\n",
    }
    _ESCAPE_REGEX: ClassVar[Pattern[str]] = re.compile(
        "|".join(re.escape(k) for k in _ESCAPE_TABLE)
    )
    _UNESCAPE_TABLE: ClassVar[dict[str, str]] = {v: k for k, v in _ESCAPE_TABLE.items()}
    _UNESCAPE_REGEX: ClassVar[Pattern[str]] = re.compile(
        "|".join(re.escape(k) for k in _UNESCAPE_TABLE)
    )

    @classmethod
    def _apply_table_rules(
        cls, direction: Literal["escape", "unescape"], text: str
    ) -> str:
        is_escape = direction == "escape"
        regex = cls._ESCAPE_REGEX if is_escape else cls._UNESCAPE_REGEX
        table = cls._ESCAPE_TABLE if is_escape else cls._UNESCAPE_TABLE
        return regex.sub(repl=lambda match: table[match[0]], string=text)

    @cached_property
    def _escaped_value(self) -> str:
        assert self.value is not None, "attempted to escape value before value was set"
        return self._apply_table_rules("escape", self.value)

    def __post_init__(self):
        if not self.value:
            return

        if "\0" in self.value:
            raise ValueError("tag value must not contain NUL")

    @override
    def encode(self) -> str:
        if self.value is None:
            return f"{self.key}"

        return f"{self.key}={self._escaped_value}"

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        escaped_value: str | None = None
        value: str | None = None
        if "=" in text:
            text, escaped_value = text.split("=", maxsplit=1)
            value = cls._apply_table_rules("unescape", escaped_value)

        key = IrcTagKey.decode(text)
        return cls(key, value=value)


@dataclass(frozen=True)
class IrcTags(TextCodec):
    """```
    <tags>          ::= <tag> [';' <tag>]*
    ```"""

    tags: tuple[IrcTag, ...]

    def __post_init__(self):
        if len(self.tags) < 1:
            raise ValueError("tags must contain at least one tag")

    @override
    def encode(self) -> str:
        return ";".join(f"{tag}" for tag in self.tags)

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        parts = text.split(";")
        return cls(tags=tuple(IrcTag.decode(part) for part in parts))


@dataclass(frozen=True)
class IrcCommand(TextCodec):
    """```
    command         ::=  letter* / 3digit
    ```
    "The command must either be a valid IRC command or a numeric", so it
    can't be empty."""

    command: str
    _COMMAND_REGEX: ClassVar[Pattern[str]] = re.compile(
        r"(?:[A-Za-z]+|[0-9]{3})", re.ASCII
    )

    def __post_init__(self):
        if not re.fullmatch(self._COMMAND_REGEX, self.command):
            raise ValueError(
                "command must be one or more letters, or a 3-digit numeric code"
            )

    @override
    def encode(self) -> str:
        return f"{self.command}"

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        return cls(command=text)


@dataclass(frozen=True)
class IrcParameter(TextCodec):
    identifier: str

    _FORBIDDEN_CHARS: ClassVar[set[str]] = {"\0", "\r", "\n"}

    def __post_init__(self):
        if any(char in self.identifier for char in self._FORBIDDEN_CHARS):
            raise ValueError("parameter must not contain NUL, CR or LF")

    @override
    def encode(self) -> str:
        return self.identifier

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        return cls(identifier=text)


@dataclass(frozen=True)
class IrcParameters(TextCodec):
    """```
    parameters      ::=  *( SPACE middle ) [ SPACE ":" trailing ]
    nospcrlfcl      ::=  <sequence of any characters except NUL, CR, LF, colon (`:`) and SPACE>
    middle          ::=  nospcrlfcl *( ":" / nospcrlfcl )
    trailing        ::=  *( ":" / " " / nospcrlfcl )
    ```"""

    parameters: tuple[IrcParameter, ...]

    @classmethod
    def from_values(cls, values: Sequence[str]) -> Self:
        return cls(parameters=tuple(IrcParameter(value) for value in values))

    @property
    def values(self) -> list[str]:
        return [param.identifier for param in self.parameters]

    def __post_init__(self):
        if len(self.parameters) < 1:
            return

        middles = self.parameters[:-1]
        if any(
            param.identifier.startswith(":") or " " in param.identifier
            for param in middles
        ):
            raise ValueError(
                "middle parameter must not start with ':' or contain a space"
            )

        if any(len(param.identifier) == 0 for param in middles):
            raise ValueError("middle parameter must not be empty")

    @override
    def encode(self) -> str:
        if len(self.parameters) < 1:
            return ""

        middles = self.parameters[:-1]
        trailing = self.parameters[-1]
        return (
            (" " if middles else "")
            + (" ".join(f"{param}" for param in middles))
            + (f" :{trailing}")
        )

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        middle: str = text
        trailing: str | None = None
        if " :" in text:
            middle, trailing = text.split(" :", maxsplit=1)

        all_parts: list[str] = []
        for word in middle.split(" "):
            if word != "":
                all_parts.append(word)

        if trailing is not None:
            all_parts.append(trailing)

        return cls.from_values(all_parts)


@dataclass(frozen=True)
class IrcSource(TextCodec):
    """```
    source          ::=  <servername> / ( <nickname> [ "!" <user> ] [ "@" <host> ] )
    nick            ::=  <any characters except NUL, CR, LF, chantype character, and SPACE> <possibly empty sequence of any characters except NUL, CR, LF, and SPACE>
    user            ::=  <sequence of any characters except NUL, CR, LF, and SPACE>
    ```"""

    server: str | None = None
    nick: str | None = None
    user: str | None = None
    host: str | None = None

    _FORBIDDEN_USER_CHARS: ClassVar[set[str]] = {"\0", "\r", "\n", " "}
    _FORBIDDEN_SERVER_CHARS: ClassVar[set[str]] = {"!", "@"} | _FORBIDDEN_USER_CHARS
    _FORBIDDEN_NICK_CHARS: ClassVar[set[str]] = {
        " ",
        ",",
        "*",
        "?",
        "!",
        "@",
    } | _FORBIDDEN_USER_CHARS
    _CHANTYPE_OR_MEMBERSHIP_PREFIXES: ClassVar[set[str]] = {
        "#",
        "&",
        "~",
        "@",
        "%",
        "+",
    }

    def __post_init__(self):
        has_server = self.server not in (None, "")
        has_nick = self.nick not in (None, "")
        if not (has_server ^ has_nick):
            raise ValueError("source must have either a server or a nick, not both")

        has_user_and_or_host_info = self.user is not None or self.host is not None
        if not has_nick and has_user_and_or_host_info:
            raise ValueError("source can only have a user or host if it has a nick")

        if self.nick:
            if any(char in self._FORBIDDEN_USER_CHARS for char in self.nick):
                raise ValueError("nick must not contain NUL, CR, LF or space")

            if any(char in self._FORBIDDEN_NICK_CHARS for char in self.nick):
                raise ValueError(
                    "nick must not contain space, ',', '*', '?', '!' or '@'"
                )

            if self.nick.startswith("$") or self.nick.startswith(":"):
                raise ValueError("nick must not start with '$' or ':'")

            if any(
                self.nick.startswith(char)
                for char in self._CHANTYPE_OR_MEMBERSHIP_PREFIXES
            ):
                raise ValueError(
                    "nick must not start with a channel type or membership prefix"
                )

        if self.server and any(
            char in self._FORBIDDEN_SERVER_CHARS for char in self.server
        ):
            raise ValueError("server must not contain NUL, CR, LF, space, '!' or '@'")

        if self.user and any(char in self._FORBIDDEN_USER_CHARS for char in self.user):
            raise ValueError("user must not contain NUL, CR, LF or space")

        if self.user and "@" in self.user:
            raise ValueError("user must not contain '@'")

        if self.host and any(char in self._FORBIDDEN_USER_CHARS for char in self.host):
            raise ValueError("host must not contain NUL, CR, LF or space")

    @override
    def encode(self) -> str:
        if self.server:
            return self.server

        assert self.nick is not None, "source does not contain either server or nick"
        return (
            (f"{self.nick}")
            + (f"!{self.user}" if self.user is not None else "")
            + (f"@{self.host}" if self.host is not None else "")
        )

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        if "!" in text or "@" in text:
            nick_and_user: str = text
            host: str | None = None
            if "@" in text:
                nick_and_user, host = text.split("@", maxsplit=1)

            nick: str = nick_and_user
            user: str | None = None
            if "!" in nick_and_user:
                nick, user = nick_and_user.split("!", maxsplit=1)

            return cls(nick=nick, user=user, host=host)

        elif "." in text:
            return cls(server=text)

        else:
            return cls(nick=text)


@dataclass(frozen=True)
class IrcMessage(TextCodec):
    """```
    message         ::= ['@' <tags> SPACE] [':' <source> SPACE] <command> <parameters> <crlf>
    SPACE           ::=  %x20 *( %x20 )   ; space character(s)
    crlf            ::=  %x0D %x0A        ; "carriage return" "linefeed"
    ```"""

    command: IrcCommand
    parameters: IrcParameters
    tags: IrcTags | None = None
    source: IrcSource | None = None

    @override
    def encode(self) -> str:
        return (
            (f"@{self.tags} " if self.tags else "")
            + (f":{self.source} " if self.source else "")
            + (f"{self.command}{self.parameters}\r\n")
        )

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        text = text.removesuffix("\r\n")

        encoded_tags: str | None = None
        if text.startswith("@"):
            first_word = text.split(" ", maxsplit=1)[0]
            encoded_tags = first_word.removeprefix("@")
            text = text.removeprefix(first_word).lstrip(" ")

        encoded_source: str | None = None
        if text.startswith(":"):
            first_word = text.split(" ", maxsplit=1)[0]
            encoded_source = first_word.removeprefix(":")
            text = text.removeprefix(first_word).lstrip(" ")

        encoded_command = text.split(" ", maxsplit=1)[0]
        encoded_params = text.removeprefix(encoded_command)

        return cls(
            command=IrcCommand.decode(encoded_command),
            parameters=IrcParameters.decode(encoded_params),
            source=IrcSource.decode(encoded_source)
            if encoded_source is not None
            else None,
            tags=IrcTags.decode(encoded_tags) if encoded_tags is not None else None,
        )
