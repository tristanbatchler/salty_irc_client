"""Tests for building outgoing IRC messages (salty_irc_client.message).

Every expected value here comes from an outside source, not from guesswork:

* ircdocs/parser-tests, msg-join.yaml and userhost-split.yaml (CC0), installed
  as the `irc-parser-tests` package: https://github.com/ircdocs/parser-tests
* Modern IRC Client Protocol: https://modern.ircdocs.horse/
* IRCv3 Message Tags: https://ircv3.net/specs/extensions/message-tags

Each test's docstring names its source and quotes the rule it checks.
"""

from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
from typing import cast

import pytest
import yaml

from salty_irc_client.command_ids import IrcCommandName, IrcNumeric
from salty_irc_client.message import (
    IrcCommand,
    IrcMessage,
    IrcParameter,
    IrcParameters,
    IrcSource,
    IrcTag,
    IrcTagKey,
    IrcTags,
)

# ---------------------------------------------------------------------------
# Test data: ircdocs/parser-tests YAML files, read into typed records.
# The package ships no type information, so each value is checked as it's read.
# ---------------------------------------------------------------------------


def _load_tests(name: str) -> list[dict[str, object]]:
    """The `tests:` list of one parser-tests data file."""
    text = (files("parser_tests") / "data" / f"{name}.yaml").read_text(encoding="utf-8")
    document = _as_dict(cast("object", yaml.safe_load(text)))
    return [_as_dict(case) for case in _as_list(document["tests"])]


def _as_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict), f"expected a mapping, got {value!r}"
    return {
        _as_str(key): item for key, item in cast("dict[object, object]", value).items()
    }


def _as_list(value: object) -> list[object]:
    assert isinstance(value, list), f"expected a list, got {value!r}"
    return list(cast("list[object]", value))


def _as_str(value: object) -> str:
    assert isinstance(value, str), f"expected a string, got {value!r}"
    return value


@dataclass(frozen=True)
class JoinCase:
    """One msg-join.yaml test. Missing keys mean "not present", as the file says."""

    desc: str
    tags: dict[str, str]
    source: str | None
    verb: str
    params: list[str]
    matches: list[str]


@dataclass(frozen=True)
class UserhostCase:
    """One userhost-split.yaml test. A missing atom is an empty string, as the file says."""

    source: str
    nick: str
    user: str
    host: str


def _join_case(case: dict[str, object]) -> JoinCase:
    atoms = _as_dict(case["atoms"])
    tags = atoms.get("tags")
    source = atoms.get("source")
    return JoinCase(
        desc=_as_str(case.get("desc", "?")),
        tags={key: _as_str(value) for key, value in _as_dict(tags).items()}
        if tags
        else {},
        source=_as_str(source) if source is not None else None,
        verb=_as_str(atoms["verb"]),
        params=[_as_str(param) for param in _as_list(atoms.get("params", []))],
        matches=[_as_str(match) for match in _as_list(case["matches"])],
    )


def _userhost_case(case: dict[str, object]) -> UserhostCase:
    atoms = _as_dict(case["atoms"])
    return UserhostCase(
        source=_as_str(case["source"]),
        nick=_as_str(atoms.get("nick", "")),
        user=_as_str(atoms.get("user", "")),
        host=_as_str(atoms.get("host", "")),
    )


def _tag_keys(case: dict[str, object]) -> list[str]:
    """The tag keys in one msg-split.yaml test (none if it has no tags)."""
    tags = _as_dict(case.get("atoms", {})).get("tags")
    return list(_as_dict(tags)) if tags else []


@dataclass(frozen=True)
class TagCase:
    """One `key[=value]` from a msg-split.yaml input, with its expected atoms.
    A tag with no value is an empty string in the file.
    """

    text: str
    key: str
    value: str


def _tag_cases(case: dict[str, object]) -> list[TagCase]:
    """Each tag in one msg-split.yaml input, cut out of the raw line.

    The tags section runs from after the '@' to the first SPACE, and tags are
    separated by ';' (IRCv3: `<tags> ::= <tag> [';' <tag>]*`; an escaped value
    can't contain a raw SPACE or ';'). Keys that appear more than once in one
    line are skipped: which one wins is a rule for the whole tags section
    ("SHOULD disregard all but the final occurrence"), not for one tag.
    """
    expected = _as_dict(_as_dict(case.get("atoms", {})).get("tags") or {})
    line = _as_str(case["input"])
    if not expected or not line.startswith("@"):
        return []
    parts = line[1:].split(" ", 1)[0].split(";")
    keys = [part.split("=", 1)[0] for part in parts]
    return [
        TagCase(text=part, key=key, value=_as_str(expected[key]))
        for part, key in zip(parts, keys, strict=True)
        if keys.count(key) == 1
    ]


MSG_JOIN = [_join_case(case) for case in _load_tests("msg-join")]
USERHOST_SPLIT = [_userhost_case(case) for case in _load_tests("userhost-split")]
MSG_SPLIT_TAG_KEYS = sorted(
    {key for case in _load_tests("msg-split") for key in _tag_keys(case)}
)
# Left out: msg-split.yaml expects these, but IRCv3 only says SHOULD
# ("If a lone \ exists at the end of an escaped value ... there SHOULD be no
# output character"; "the invalid backslash SHOULD be dropped").
SHOULD_ONLY_TAGS = {"tag1=value1\\", "tag1=value\\1"}

MSG_SPLIT_TAGS = [
    tag
    for tag in {
        tag.text: tag for case in _load_tests("msg-split") for tag in _tag_cases(case)
    }.values()
    if tag.text not in SHOULD_ONLY_TAGS
]


@dataclass(frozen=True)
class TagsCase:
    """The tags section of one msg-split.yaml input (without the '@'), with the
    tags the file expects. A tag with no value is an empty string in the file.
    """

    text: str
    tags: dict[str, str]


def _tags_case(case: dict[str, object]) -> TagsCase | None:
    """The tags section of one msg-split.yaml input, or None if it has no tags
    or relies on a SHOULD.

    Left out when a key appears twice: the file keeps the last value, but IRCv3
    only says "Implementations receiving messages with more than one occurrence
    of a tag key name SHOULD disregard all but the final occurrence".
    """
    expected = _as_dict(_as_dict(case.get("atoms", {})).get("tags") or {})
    line = _as_str(case["input"])
    if not expected or not line.startswith("@"):
        return None
    text = line[1:].split(" ", 1)[0]
    parts = text.split(";")
    keys = [part.split("=", 1)[0] for part in parts]
    if len(set(keys)) != len(keys) or SHOULD_ONLY_TAGS & set(parts):
        return None
    return TagsCase(text, {key: _as_str(value) for key, value in expected.items()})


MSG_SPLIT_TAG_SECTIONS = list(
    {
        tags_case.text: tags_case
        for case in _load_tests("msg-split")
        if (tags_case := _tags_case(case)) is not None
    }.values()
)


def _verb_and_params(case: dict[str, object]) -> tuple[str, list[str]]:
    """The expected verb and params of one msg-split.yaml test ("if the params
    key does not exist, assume it is empty", as the file says).
    """
    atoms = _as_dict(case["atoms"])
    return _as_str(atoms["verb"]), [
        _as_str(p) for p in _as_list(atoms.get("params", []))
    ]


MSG_SPLIT_VERBS_AND_PARAMS = [
    _verb_and_params(case) for case in _load_tests("msg-split")
]


# ---------------------------------------------------------------------------
# Helpers: turn test data into this library's objects
# ---------------------------------------------------------------------------


def message_from_case(case: JoinCase) -> IrcMessage:
    if case.source is not None:
        # Every source in msg-join.yaml is a bare word ("src", "coolguy"),
        # which the source grammar reads as a <nickname> with no user/host.
        assert not set("!@.") & set(case.source), (
            f"unexpected source in test data: {case.source!r}"
        )
    return IrcMessage(
        command=IrcCommand(case.verb),
        parameters=IrcParameters.from_values(case.params),
        # msg-join.yaml: "tags with no value are an empty string".
        tags=IrcTags(
            tuple(
                IrcTag(IrcTagKey.decode(key), value if value != "" else None)
                for key, value in case.tags.items()
            )
        )
        if case.tags
        else None,
        source=IrcSource(nick=case.source) if case.source is not None else None,
    )


def render(message: IrcMessage) -> str:
    """str(message) without the final CRLF, which is tested separately."""
    text = str(message)
    CRLF = "\r\n"
    assert text.endswith(CRLF), f"{text!r} does not end in CRLF"
    return text.removesuffix(CRLF)


# ---------------------------------------------------------------------------
# 1. ircdocs/parser-tests msg-join.yaml, run case by case
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", MSG_JOIN, ids=[case.desc for case in MSG_JOIN])
def test_msg_join(case: JoinCase) -> None:
    """msg-join.yaml: building atoms into a line must give one of the `matches`."""
    assert render(message_from_case(case)) in case.matches


# ---------------------------------------------------------------------------
# 2. Parameter examples from the modern spec, "Parameters" section
# ---------------------------------------------------------------------------

SPEC_SERVER = IrcSource(server="irc.example.com")
SPEC_DAN = IrcSource(nick="dan", user="d", host="localhost")


@pytest.mark.parametrize(
    ("lines", "source", "command", "params"),
    [
        ({":irc.example.com CAP * LIST :"}, SPEC_SERVER, "CAP", ["*", "LIST", ""]),
        (
            {"CAP * LS :multi-prefix sasl"},
            None,
            "CAP",
            ["*", "LS", "multi-prefix sasl"],
        ),
        (
            {"CAP REQ :sasl message-tags foo"},
            None,
            "CAP",
            ["REQ", "sasl message-tags foo"],
        ),
        (
            {
                ":dan!d@localhost PRIVMSG #chan :Hey!",
                ":dan!d@localhost PRIVMSG #chan Hey!",
            },
            SPEC_DAN,
            "PRIVMSG",
            ["#chan", "Hey!"],
        ),
        (
            {":dan!d@localhost PRIVMSG #chan ::-)"},
            SPEC_DAN,
            "PRIVMSG",
            ["#chan", ":-)"],
        ),
    ],
)
def test_modern_spec_parameter_examples(
    lines: set[str], source: IrcSource | None, command: str, params: list[str]
) -> None:
    """modern.ircdocs.horse, Parameters: the spec's example lines, exactly as
    written. Where the spec gives two lines for the same params (`:Hey!` and
    `Hey!`), either is accepted; the others need the ':' because the last param
    is empty, has a space, or starts with ':'.
    """
    message = IrcMessage(
        IrcCommand(command), IrcParameters.from_values(params), source=source
    )
    assert render(message) in lines


def test_message_without_parameters() -> None:
    """modern.ircdocs.horse: `parameters ::= *( SPACE middle ) [ SPACE ":" trailing ]`
    allows zero parameters, so a bare command is a valid message.
    (msg-join.yaml "Simple test with source and no params" checks the same:
    `:src AWAY`.)
    """
    assert (
        render(IrcMessage(IrcCommand("AWAY"), IrcParameters.from_values([]))) == "AWAY"
    )


# ---------------------------------------------------------------------------
# 3. Parameter validation, modern spec grammar
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [":starts-with-colon", "has space", ""])
def test_middle_parameter_rejects(bad: str) -> None:
    """modern.ircdocs.horse:
    `middle ::= nospcrlfcl *( ":" / nospcrlfcl )` - no SPACE, can't start with
    ':'; and "Parameters that contain spaces, are empty, or begin with a ':'
    character MUST be sent with a preceding ':'", which only the last one can be.
    """
    with pytest.raises(ValueError):
        _ = IrcParameters.from_values([bad, "last"])


@pytest.mark.parametrize("ok", ["a:b", "x:::", "#chan"])
def test_middle_parameter_allows_inner_colons(ok: str) -> None:
    """modern.ircdocs.horse: in `middle`, colons are allowed after the first character."""
    message = IrcMessage(IrcCommand("FOO"), IrcParameters.from_values([ok, "last"]))
    assert render(message) in {f"FOO {ok} last", f"FOO {ok} :last"}


@pytest.mark.parametrize("char", ["\0", "\r", "\n"])
@pytest.mark.parametrize("position", ["middle", "trailing"])
def test_parameter_rejects_nul_cr_lf(char: str, position: str) -> None:
    """modern.ircdocs.horse: neither `nospcrlfcl` nor `trailing` may contain
    NUL, CR or LF.
    """
    params = ["ok", f"bad{char}x"] if position == "trailing" else [f"bad{char}x", "ok"]
    with pytest.raises(ValueError):
        _ = IrcParameters.from_values(params)


def test_message_ends_with_crlf() -> None:
    """modern.ircdocs.horse: `message ::= ... <command> <parameters> <crlf>`,
    `crlf ::= %x0D %x0A`.
    """
    assert str(
        IrcMessage(IrcCommand("PING"), IrcParameters.from_values(["x"]))
    ).endswith("\r\n")


# ---------------------------------------------------------------------------
# 4. Tags, IRCv3 message-tags spec
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "escaped"),
    [
        (";", r"\:"),
        (" ", r"\s"),
        ("\\", "\\\\"),
        ("\r", r"\r"),
        ("\n", r"\n"),
        ("abc", "abc"),
    ],
)
def test_tag_value_escaping_table(raw: str, escaped: str) -> None:
    """IRCv3 message-tags, "Escaping values" table:
    ; -> \\:   SPACE -> \\s   \\ -> \\\\   CR -> \\r   LF -> \\n   others unchanged.
    """
    assert str(IrcTag(IrcTagKey("k"), raw)) == f"k={escaped}"


def test_tag_value_escaping_each_character_once() -> None:
    """IRCv3 escaping table, applied to a mix: each input character maps to its
    own sequence, so the backslash that "\\:" produces must not be escaped again.
    (msg-join.yaml "Tags with escaped values" has the same value: `d=gh\\:764`.)
    """
    assert str(IrcTag(IrcTagKey("d"), "gh;764")) == r"d=gh\:764"


def test_tag_value_rejects_nul() -> None:
    """IRCv3: `<escaped_value> ::= <sequence of zero or more utf8 characters
    except NUL, CR, LF, semicolon (`;`) and SPACE>`. The escaping table has no
    entry for NUL, so a value containing NUL can't be sent.
    """
    with pytest.raises(ValueError):
        _ = IrcTag(IrcTagKey("k"), "a\0b")


def test_missing_tag_value_stays_missing() -> None:
    """IRCv3: implementations "MUST NOT convert values from missing to empty"."""
    assert str(IrcTag(IrcTagKey("url"), None)) == "url"


def test_empty_tag_value_either_form() -> None:
    """IRCv3: "Implementations MAY normalise tag values by converting the empty
    form to the missing form" - so an empty value may be sent as `url=` or `url`.
    """
    assert str(IrcTag(IrcTagKey("url"), "")) in {"url", "url="}


@pytest.mark.parametrize("name", ["abc", "ABC", "MiXeD-123", "-"])
def test_tag_key_name_accepts_ascii_letters_digits_hyphens(name: str) -> None:
    """IRCv3: `<key_name> ::= <non-empty sequence of ascii letters, digits,
    hyphens ('-')>` - upper and lower case letters are both ascii letters.
    """
    assert str(IrcTagKey(name)) == name


@pytest.mark.parametrize("name", ["", "a_b", "a.b", "\u00e9", "\u212a"])
def test_tag_key_name_outside_the_grammar_is_still_received(name: str) -> None:
    """IRCv3: "Implementations MUST treat tag key names as case-sensitive opaque
    identifiers and MUST NOT perform any validation that would reject the
    message if an invalid tag key name is used." None of these fit
    `<key_name>` (U+00E9 is "e" with an acute accent; U+212A is KELVIN SIGN),
    but the message must still decode. The line is the spec's 3-tag example
    with the first key name swapped.
    """
    line = f"@{name}=bbb;ccc;example.com/ddd=eee :nick!ident@host.com PRIVMSG me :Hello\r\n"
    message = IrcMessage.decode(line)
    assert message.tags is not None
    assert message.tags.tags[0].key.identifier == name
    assert message.parameters.values == ["me", "Hello"]


@pytest.mark.parametrize("char", ["\0", "\r", "\n", " ", ";", "=", "/"])
def test_tag_key_name_rejects_characters_that_end_it(char: str) -> None:
    """IRCv3 grammar: tags are split on `;`, a key ends at `=` (`<tag> ::= <key>
    ['=' <escaped_value>]`), the vendor ends at the last `/`, and the tags part
    ends at SPACE; no part of a message may contain NUL, CR or LF. A key name
    holding one of these can't be sent, because it would be read back as
    something else.
    """
    with pytest.raises(ValueError):
        _ = IrcTagKey(f"a{char}b")


@pytest.mark.parametrize("char", ["\0", "\r", "\n", " ", ";", "="])
def test_tag_vendor_rejects_characters_that_end_it(char: str) -> None:
    """IRCv3: `<key> ::= [ <client_prefix> ] [ <vendor> '/' ] <key_name>`. Tags
    are split on `;`, a key ends at `=`, the tags part ends at SPACE, and no
    part of a message may hold NUL, CR or LF.
    """
    with pytest.raises(ValueError):
        _ = IrcTagKey("foo", vendor=f"example{char}com")


@pytest.mark.parametrize(("name", "vendor"), [("+foo", None), ("foo", "+example.com")])
def test_tag_key_rejects_plus_without_client_prefix(
    name: str, vendor: str | None
) -> None:
    """IRCv3: `<client_prefix> ::= '+'` comes first in a key, so a key without
    the client prefix can't start with `+`: it would be read back as one.
    """
    with pytest.raises(ValueError):
        _ = IrcTagKey(name, include_prefix=False, vendor=vendor)


def test_tag_key_with_client_prefix_and_vendor() -> None:
    """IRCv3: `<key> ::= [ <client_prefix> ] [ <vendor> '/' ] <key_name>`,
    `<client_prefix> ::= '+'`; the spec's own example key is `+example.com/foo`.
    """
    key = IrcTagKey("foo", include_prefix=True, vendor="example.com")
    assert str(key) == "+example.com/foo"


# Every tag key that appears in an example on the IRCv3 message-tags page.
IRCV3_EXAMPLE_TAG_KEYS = [
    "+example",
    "+example-client-tag",
    "+example.com/foo",
    "+icon",
    "aaa",
    "example-tag",
    "label",
    "msgid",
    "znc.in/server-time",
    "xn--e1afmkfd.org/foo",
]


@pytest.mark.parametrize("text", MSG_SPLIT_TAG_KEYS + IRCV3_EXAMPLE_TAG_KEYS)
def test_tag_key_decode_round_trip(text: str) -> None:
    """IRCv3: "Full tag names, including any vendor prefixes MUST be treated as
    an opaque identifier" - so decoding a key and encoding it again must give
    back exactly the same text. Keys from msg-split.yaml and the IRCv3 page.
    """
    assert IrcTagKey.decode(text).encode() == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("msgid", IrcTagKey("msgid"), id="msgid"),
        pytest.param("+icon", IrcTagKey("icon", include_prefix=True), id="+icon"),
        pytest.param(
            "+example.com/foo",
            IrcTagKey("foo", include_prefix=True, vendor="example.com"),
            id="+example.com/foo",
        ),
        pytest.param(
            "znc.in/server-time",
            IrcTagKey("server-time", vendor="znc.in"),
            id="znc.in/server-time",
        ),
        pytest.param(
            "xn--e1afmkfd.org/foo",
            IrcTagKey("foo", vendor="xn--e1afmkfd.org"),
            id="xn--e1afmkfd.org/foo",
        ),
    ],
)
def test_tag_key_decode_parts(text: str, expected: IrcTagKey) -> None:
    """IRCv3 message-tags:
    "A client-only tag is prefixed with a plus sign (+)."
    "Names which contain a slash character (/) designate a vendor-specific tag
    namespace. These names are prefixed by a valid DNS domain name. For example:
    znc.in/server-time." ... "punycode MUST be used, e.g. xn--e1afmkfd.org/foo."
    "An example of a vendor-prefixed client-only tag: ... @+example.com/foo=bar"
    """
    assert IrcTagKey.decode(text) == expected


@pytest.mark.parametrize(
    "case", MSG_SPLIT_TAGS, ids=[case.text for case in MSG_SPLIT_TAGS]
)
def test_tag_decode_msg_split(case: TagCase) -> None:
    """msg-split.yaml: each tag in the input decodes to the key and unescaped
    value in the file's `atoms`. The file writes a missing value as "", and
    IRCv3 says "Implementations MUST interpret empty tag values (e.g. foo=) as
    equivalent to missing tag values (e.g. foo)", so None and "" both pass.
    """
    tag = IrcTag.decode(case.text)
    assert (str(tag.key), tag.value or "") == (case.key, case.value)


@pytest.mark.parametrize(
    ("text", "key", "value"),
    [
        pytest.param(
            r"+example=raw+:=,escaped\:\s\\",
            "+example",
            "raw+:=,escaped; \\",
            id="raw-and-escaped",
        ),
        pytest.param(
            "+example-client-tag=example-value",
            "+example-client-tag",
            "example-value",
            id="client-tag",
        ),
        pytest.param("+example.com/foo=bar", "+example.com/foo", "bar", id="vendor"),
    ],
)
def test_tag_decode_ircv3_examples(text: str, key: str, value: str) -> None:
    """IRCv3 message-tags, Examples: "A client-only tag +example with a value
    containing valid raw and escaped characters: Raw value: raw+:=,escaped; \\
    Escaped value: raw+:=,escaped\\:\\s\\\\ ... plus signs, colons, equals signs
    and commas are transmitted raw in tag values". The other two are tags from
    the page's example lines.
    """
    tag = IrcTag.decode(text)
    assert (str(tag.key), tag.value) == (key, value)


def test_tags_need_at_least_one_tag() -> None:
    """IRCv3: `<tags> ::= <tag> [';' <tag>]*` - at least one tag."""
    with pytest.raises(ValueError):
        _ = IrcTags(())


def test_tags_joined_with_semicolons() -> None:
    """IRCv3 `<tags>` grammar, checked against msg-split.yaml's input
    `@a=b;c=32;k;rt=ql7 foo`. `k` has a missing value, which IRCv3 says
    MUST NOT become empty, so it must print as `k`, not `k=`.
    """
    pairs = [("a", "b"), ("c", "32"), ("k", None), ("rt", "ql7")]
    tags = IrcTags(tuple(IrcTag(IrcTagKey(key), value) for key, value in pairs))
    assert str(tags) == "a=b;c=32;k;rt=ql7"


def _decoded(tags: IrcTags) -> dict[str, str]:
    """Decoded tags as {key: value}, with a missing value as "".

    IRCv3: "The ordering of tags is not meaningful", so a dict is compared,
    and "Implementations MUST interpret empty tag values (e.g. foo=) as
    equivalent to missing tag values (e.g. foo)", so None and "" are the same.
    """
    return {str(tag.key): tag.value or "" for tag in tags.tags}


@pytest.mark.parametrize(
    "case", MSG_SPLIT_TAG_SECTIONS, ids=[case.text for case in MSG_SPLIT_TAG_SECTIONS]
)
def test_tags_decode_msg_split(case: TagsCase) -> None:
    """msg-split.yaml: the tags section of each input decodes to the tags in the
    file's `atoms`, with none lost or added.
    """
    tags = IrcTags.decode(case.text)
    assert len(tags.tags) == len(case.tags)
    assert _decoded(tags) == case.tags


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "aaa=bbb;ccc;example.com/ddd=eee",
            {"aaa": "bbb", "ccc": "", "example.com/ddd": "eee"},
            id="three-tags",
        ),
        pytest.param(
            "label=123;msgid=abc;+example-client-tag=example-value",
            {"label": "123", "msgid": "abc", "+example-client-tag": "example-value"},
            id="label-msgid-client-tag",
        ),
        pytest.param(
            "msgid=abc;+example-client-tag=example-value",
            {"msgid": "abc", "+example-client-tag": "example-value"},
            id="msgid-client-tag",
        ),
        pytest.param("unknown-tag", {"unknown-tag": ""}, id="one-tag-no-value"),
    ],
)
def test_tags_decode_ircv3_examples(text: str, expected: dict[str, str]) -> None:
    """IRCv3 message-tags, Examples. The first is spelled out on the page: "A
    message sent by the server with 3 tags: @aaa=bbb;ccc;example.com/ddd=eee ...
    standardized tag aaa with value bbb / standardized tag ccc with no value /
    tag ddd specific to software of example.com with value eee". The others are
    tag sections from the page's labeled-response and TAGMSG example lines.
    """
    tags = IrcTags.decode(text)
    assert len(tags.tags) == len(expected)
    assert _decoded(tags) == expected


# ---------------------------------------------------------------------------
# 5. Source, modern spec "Source" section
# ---------------------------------------------------------------------------


def _is_well_formed(case: UserhostCase) -> bool:
    """userhost-split.yaml is written for *parsers*, so some inputs are
    deliberately broken ("!ag@127.0.0.1" has no nick, "coolguy!@127.0.0.1" has
    an empty user, "coolguy!ag@" an empty host). Building can never produce
    those strings, so only cases with no empty part are used here.
    """
    canonical = (
        case.nick
        + (f"!{case.user}" if case.user else "")
        + (f"@{case.host}" if case.host else "")
    )
    return bool(case.nick) and case.source == canonical


WELL_FORMED_USERHOSTS = [case for case in USERHOST_SPLIT if _is_well_formed(case)]


@pytest.mark.parametrize(
    "case",
    WELL_FORMED_USERHOSTS,
    ids=[repr(case.source) for case in WELL_FORMED_USERHOSTS],
)
def test_userhost_split(case: UserhostCase) -> None:
    """userhost-split.yaml: nick/user/host atoms join back into the source string.

    modern.ircdocs.horse: `source ::= <servername> / ( <nickname> [ "!" <user> ] [ "@" <host> ] )`
    """
    built = IrcSource(nick=case.nick, user=case.user or None, host=case.host or None)
    assert str(built) == case.source


USERHOSTS_WITH_NICK = [case for case in USERHOST_SPLIT if case.nick]


@pytest.mark.parametrize(
    "case", USERHOSTS_WITH_NICK, ids=[repr(case.source) for case in USERHOSTS_WITH_NICK]
)
def test_source_decode_userhost_split(case: UserhostCase) -> None:
    """userhost-split.yaml: decoding each source gives the file's nick, user and
    host ("if a key does not exist, assume it is an empty string", so None and
    "" are the same here). `!ag@127.0.0.1` is left out: the file expects an
    empty nick, but "Nicknames are non-empty strings" (modern.ircdocs.horse).
    """
    decoded = IrcSource.decode(case.source)
    assert (decoded.nick, decoded.user or "", decoded.host or "") == (
        case.nick,
        case.user,
        case.host,
    )


def test_source_is_written_after_tags_with_a_colon() -> None:
    """modern.ircdocs.horse, Message Format:
    `message ::= ['@' <tags> SPACE] [':' <source> SPACE] <command> ...`
    Line from msg-join.yaml "Tag with no value and space-filled trailing".
    """
    message = IrcMessage(
        IrcCommand("foo"),
        IrcParameters.from_values(["bar", "baz", "  "]),
        tags=IrcTags((IrcTag(IrcTagKey("asd")),)),
        source=IrcSource(nick="coolguy"),
    )
    assert render(message) == "@asd :coolguy foo bar baz :  "


def test_message_without_source_has_no_colon_prefix() -> None:
    """modern.ircdocs.horse: "The source ... is optional", and "Clients MUST NOT
    include a source when sending a message" - so a message with no source
    starts straight with the command. (The ':' before `x` is OPTIONAL, so
    both forms are accepted.)
    """
    assert render(IrcMessage(IrcCommand("PING"), IrcParameters.from_values(["x"]))) in {
        "PING :x",
        "PING x",
    }


@pytest.mark.parametrize(
    ("server", "nick", "user", "host"),
    [
        pytest.param(None, None, None, None, id="nothing"),
        pytest.param("", None, None, None, id="empty-server"),
        pytest.param("irc.example.com", "dan", None, None, id="server+nick"),
        pytest.param("irc.example.com", None, "d", None, id="server+user"),
        pytest.param("irc.example.com", None, None, "localhost", id="server+host"),
        pytest.param(None, None, "d", "localhost", id="user+host-no-nick"),
    ],
)
def test_source_shape(
    server: str | None, nick: str | None, user: str | None, host: str | None
) -> None:
    """modern.ircdocs.horse:
    `source ::= <servername> / ( <nickname> [ "!" <user> ] [ "@" <host> ] )`
    `/` means exactly one of the two: a server name on its own, or a nickname
    (optionally with user and host). user/host only exist on the nickname side.
    An empty string is no server name, as "Nicknames are non-empty strings".
    """
    with pytest.raises(ValueError):
        _ = IrcSource(server=server, nick=nick, user=user, host=host)


def test_nick_rejects_empty() -> None:
    """modern.ircdocs.horse, Clients: "Nicknames are non-empty strings"."""
    with pytest.raises(ValueError):
        _ = IrcSource(nick="")


@pytest.mark.parametrize("bad", [" ", ",", "*", "?", "!", "@"])
def test_nick_rejects_forbidden_characters(bad: str) -> None:
    """modern.ircdocs.horse, Clients: nicknames "MUST NOT contain any of the
    following characters: space, comma, asterisk, question mark, exclamation
    mark, at sign". `!` and `@` matter most here: they'd make the source
    impossible to split back into nick/user/host.
    """
    with pytest.raises(ValueError):
        _ = IrcSource(nick=f"da{bad}n")


@pytest.mark.parametrize("bad", ["$dan", ":dan"])
def test_nick_rejects_forbidden_first_character(bad: str) -> None:
    """modern.ircdocs.horse, Clients: nicknames "MUST NOT start with any of the
    following characters: dollar ('$'), colon (':')".
    """
    with pytest.raises(ValueError):
        _ = IrcSource(nick=bad)


@pytest.mark.parametrize("first", ["#", "&", "~", "@", "%", "+"])
def test_nick_rejects_channel_or_membership_prefix(first: str) -> None:
    """modern.ircdocs.horse, Clients: nicknames "MUST NOT start with a character
    listed as a channel type, channel membership prefix, or prefix listed in the
    IRCv3 multi-prefix Extension": the channel types `#` and `&`, and the
    membership prefixes `~`, `@`, `%` and `+` (`&` is also the admin prefix).
    """
    with pytest.raises(ValueError):
        _ = IrcSource(nick=f"{first}dan")


@pytest.mark.parametrize("char", ["\0", "\r", "\n", " ", "!", "@"])
def test_server_rejects(char: str) -> None:
    """modern.ircdocs.horse: the source "starts with a (':', 0x3A) character"
    and is followed by SPACE, and no part of a message may hold NUL, CR or LF.
    `!` and `@` would make `source ::= <servername> / ( <nickname> [ "!" <user> ]
    [ "@" <host> ] )` read it back as a nickname.
    """
    with pytest.raises(ValueError):
        _ = IrcSource(server=f"irc{char}example.com")


@pytest.mark.parametrize("char", ["\0", "\r", "\n", " "])
def test_host_rejects_nul_cr_lf_space(char: str) -> None:
    """modern.ircdocs.horse: the source ends at SPACE, and no part of a message
    may hold NUL, CR or LF, so a host can't either.
    """
    with pytest.raises(ValueError):
        _ = IrcSource(nick="dan", host=f"local{char}host")


def test_user_rejects_at_sign() -> None:
    """userhost-split.yaml splits the host off at the first `@` (e.g.
    `coolguy!ag@net\x035w\x03ork.admin`), so a user containing `@` would be
    read back with part of it in the host.
    """
    with pytest.raises(ValueError):
        _ = IrcSource(nick="dan", user="d@n", host="localhost")


@pytest.mark.parametrize("char", ["\0", "\r", "\n", " "])
def test_user_rejects_nul_cr_lf_space(char: str) -> None:
    """modern.ircdocs.horse: `user ::= <sequence of any characters except NUL,
    CR, LF, and SPACE>`.
    """
    with pytest.raises(ValueError):
        _ = IrcSource(nick="dan", user=f"a{char}b")


# ---------------------------------------------------------------------------
# 6. Decoding commands and parameters
# ---------------------------------------------------------------------------


KNOWN_COMMANDS = [command.value for command in IrcCommandName] + [
    numeric.value for numeric in IrcNumeric
]


@pytest.mark.parametrize("text", KNOWN_COMMANDS)
def test_command_decode_round_trip(text: str) -> None:
    """modern.ircdocs.horse: `command ::= letter* / 3digit`, and "The command
    must either be a valid IRC command or a numeric (a three-digit number
    represented as text)" - so every command in IrcCommandName (Client Messages)
    and numeric in IrcNumeric (Numerics) decodes, and encodes back to the
    same text; a numeric stays three digits.
    """
    assert IrcCommand.decode(text).encode() == text


def test_command_accepts_lowercase_letters() -> None:
    """RFC 2812 section 2.3.1: `letter = %x41-5A / %x61-7A ; A-Z / a-z`.
    `foo` is a verb in msg-join.yaml.
    """
    assert IrcCommand("foo").encode() == "foo"


def test_command_rejects_no_letters() -> None:
    """modern.ircdocs.horse: `command ::= letter* / 3digit`, but the next
    sentence is "The command must either be a valid IRC command or a numeric",
    and an empty string is neither. RFC 1459 (`<letter> { <letter> }`) and
    RFC 2812 (`1*letter`) both require at least one letter, and so does every
    captured server line (tests/data/captures).
    """
    with pytest.raises(ValueError):
        _ = IrcCommand("")


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param("12", id="two digits"),
        pytest.param("0001", id="four digits"),
        pytest.param("PRIVMSG1", id="letters then a digit"),
        pytest.param("1PRIVMSG", id="a digit then letters"),
        pytest.param("PRIV MSG", id="space"),
        pytest.param("PRIV-MSG", id="hyphen"),
        pytest.param("PRIVMSG\r\n", id="CR LF"),
        pytest.param("PRIVMSGÉ", id="non-ASCII letter"),
    ],
)
def test_command_rejects(bad: str) -> None:
    """modern.ircdocs.horse: `command ::= letter* / 3digit` - only letters, or
    exactly three digits, never a mix. RFC 2812 section 2.3.1 defines the
    characters: `letter = %x41-5A / %x61-7A ; A-Z / a-z` and
    `digit = %x30-39 ; 0-9`.
    """
    with pytest.raises(ValueError):
        _ = IrcCommand(bad)


def test_command_decode_rejects() -> None:
    """Decoding checks the same `command ::= letter* / 3digit` rule."""
    with pytest.raises(ValueError):
        _ = IrcCommand.decode("12")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(" * LIST :", ["*", "LIST", ""], id="CAP * LIST :"),
        pytest.param(
            " * LS :multi-prefix sasl", ["*", "LS", "multi-prefix sasl"], id="CAP * LS"
        ),
        pytest.param(
            " REQ :sasl message-tags foo",
            ["REQ", "sasl message-tags foo"],
            id="CAP REQ",
        ),
        pytest.param(" #chan :Hey!", ["#chan", "Hey!"], id="PRIVMSG :Hey!"),
        pytest.param(" #chan Hey!", ["#chan", "Hey!"], id="PRIVMSG Hey!"),
        pytest.param(" #chan ::-)", ["#chan", ":-)"], id="PRIVMSG ::-)"),
    ],
)
def test_parameters_decode_modern_spec_examples(text: str, expected: list[str]) -> None:
    """modern.ircdocs.horse, Parameters: "Here are some examples of messages and
    how the parameters would be represented as JSON lists". `text` is the part
    of each example line after the command, with its leading SPACE, as in
    `parameters ::= *( SPACE middle ) [ SPACE ":" trailing ]`.
    """
    assert IrcParameters.decode(text).values == expected


def test_parameters_decode_nothing() -> None:
    """modern.ircdocs.horse: `parameters ::= *( SPACE middle ) [ SPACE ":" trailing ]`
    matches the empty string, which is zero parameters, not one empty one.
    (msg-split.yaml has `COMMAND` on its own with no params.)
    """
    assert list(IrcParameters.decode("").parameters) == []


# ---------------------------------------------------------------------------
# 7. Round trips: decode(encode(x)) gives back x
#
# No spec sentence says "this must round-trip": it's a design requirement of
# this codec (encode and decode follow the same grammar). The objects come
# from the sourced test data above. Only this direction is tested, because
# the spec allows several texts for one object (an OPTIONAL ':', a MAY-
# normalised empty tag value, "one or more" spaces), so text -> object -> text
# can't always give back the original text.
# ---------------------------------------------------------------------------

NOT_WRITTEN_YET = pytest.mark.xfail(
    raises=NotImplementedError, strict=True, reason="decode() not written yet"
)


def _unique[T](items: list[T], key: Callable[[T], str]) -> dict[str, T]:
    """Items keyed (and de-duplicated) by a readable id."""
    return {key(item): item for item in items}


ROUND_TRIP_TAG_KEYS = _unique(
    [IrcTagKey.decode(key) for key in MSG_SPLIT_TAG_KEYS + IRCV3_EXAMPLE_TAG_KEYS], str
)


@pytest.mark.parametrize(
    "key", ROUND_TRIP_TAG_KEYS.values(), ids=ROUND_TRIP_TAG_KEYS.keys()
)
def test_tag_key_round_trip(key: IrcTagKey) -> None:
    """Design requirement: IrcTagKey.decode(key.encode()) == key."""
    assert IrcTagKey.decode(key.encode()) == key


ROUND_TRIP_TAGS = _unique(
    [IrcTag(IrcTagKey.decode(tag.key), tag.value) for tag in MSG_SPLIT_TAGS]
    + [IrcTag(IrcTagKey("k"), raw) for raw in [";", " ", "\\", "\r", "\n", "abc"]]
    + [IrcTag(IrcTagKey("example", include_prefix=True), "raw+:=,escaped; \\")],
    str,
)


@pytest.mark.parametrize("tag", ROUND_TRIP_TAGS.values(), ids=ROUND_TRIP_TAGS.keys())
def test_tag_round_trip(tag: IrcTag) -> None:
    """Design requirement: IrcTag.decode(tag.encode()) gives back the same tag.
    An empty value is sent as `key=`, so it comes back empty, not missing.
    """
    assert IrcTag.decode(tag.encode()) == tag


def _tags(pairs: dict[str, str]) -> IrcTags:
    return IrcTags(
        tuple(IrcTag(IrcTagKey.decode(key), value) for key, value in pairs.items())
    )


ROUND_TRIP_TAG_SECTIONS = _unique(
    [_tags(case.tags) for case in MSG_SPLIT_TAG_SECTIONS]
    + [_tags(case.tags) for case in MSG_JOIN if case.tags]
    + [
        _tags({"aaa": "bbb", "ccc": "", "example.com/ddd": "eee"}),
        _tags({"label": "123", "msgid": "abc", "+example-client-tag": "example-value"}),
    ],
    str,
)


@pytest.mark.parametrize(
    "tags", ROUND_TRIP_TAG_SECTIONS.values(), ids=ROUND_TRIP_TAG_SECTIONS.keys()
)
def test_tags_round_trip(tags: IrcTags) -> None:
    """Design requirement: IrcTags.decode(tags.encode()) has the same tags.
    Compared as {key: value} because "The ordering of tags is not meaningful".
    """
    decoded = IrcTags.decode(tags.encode())
    assert len(decoded.tags) == len(tags.tags)
    assert _decoded(decoded) == _decoded(tags)


ROUND_TRIP_COMMANDS = sorted(
    {case.verb for case in MSG_JOIN}
    | {verb for verb, _ in MSG_SPLIT_VERBS_AND_PARAMS}
    | set(KNOWN_COMMANDS)
)


@pytest.mark.parametrize("command", ROUND_TRIP_COMMANDS)
def test_command_round_trip(command: str) -> None:
    """Design requirement: IrcCommand.decode(c.encode()) == c."""
    original = IrcCommand(command)
    assert IrcCommand.decode(original.encode()) == original


ROUND_TRIP_PARAMETERS = _unique(
    [case.params for case in MSG_JOIN]
    + [params for _, params in MSG_SPLIT_VERBS_AND_PARAMS]
    + [
        ["*", "LIST", ""],
        ["*", "LS", "multi-prefix sasl"],
        ["REQ", "sasl message-tags foo"],
        ["#chan", "Hey!"],
        ["#chan", ":-)"],
    ],
    repr,
)


@pytest.mark.parametrize(
    "params", ROUND_TRIP_PARAMETERS.values(), ids=ROUND_TRIP_PARAMETERS.keys()
)
def test_parameters_round_trip(params: list[str]) -> None:
    """Design requirement: IrcParameters.decode(p.encode()) has the same
    parameters, in order (parameter order is meaningful).
    """
    decoded = IrcParameters.decode(IrcParameters.from_values(params).encode())
    assert decoded.values == params


ROUND_TRIP_PARAMETER_VALUES = sorted(
    {value for params in ROUND_TRIP_PARAMETERS.values() for value in params}
)


@pytest.mark.parametrize("value", ROUND_TRIP_PARAMETER_VALUES)
def test_parameter_round_trip(value: str) -> None:
    """Design requirement: IrcParameter.decode(parameter.encode()) gives back
    the same parameter. The values are every parameter in the round trips above.
    """
    parameter = IrcParameter(value)
    assert IrcParameter.decode(parameter.encode()) == parameter


def _source_parts(source: IrcSource) -> tuple[str | None, ...]:
    """A source's parts, with "" and None treated alike.

    The server name and nickname are compared as one "name": a bare word like
    `coolguy` or `irc.example.com` matches both sides of
    `source ::= <servername> / ( <nickname> ... )`, and the only tie-breakers
    in the spec are SHOULDs ("Servers SHOULD pick a name which contains a dot
    character"; nicknames "SHOULD NOT contain any dot character").
    """
    return (
        source.server or source.nick or None,
        source.user or None,
        source.host or None,
    )


ROUND_TRIP_SOURCES = _unique(
    [SPEC_SERVER, SPEC_DAN]
    + [IrcSource(nick=case.source) for case in MSG_JOIN if case.source is not None]
    + [
        IrcSource(nick=case.nick, user=case.user or None, host=case.host or None)
        for case in WELL_FORMED_USERHOSTS
    ],
    str,
)


@pytest.mark.parametrize(
    "source", ROUND_TRIP_SOURCES.values(), ids=ROUND_TRIP_SOURCES.keys()
)
def test_source_round_trip(source: IrcSource) -> None:
    """Design requirement: IrcSource.decode(s.encode()) has the same parts."""
    assert _source_parts(IrcSource.decode(source.encode())) == _source_parts(source)


def _message_parts(message: IrcMessage) -> tuple[object, ...]:
    return (
        message.command.encode(),
        message.parameters.values,
        _decoded(message.tags) if message.tags else {},
        _source_parts(message.source) if message.source else None,
    )


ROUND_TRIP_MESSAGES = _unique(
    [message_from_case(case) for case in MSG_JOIN]
    + [
        IrcMessage(
            IrcCommand("CAP"),
            IrcParameters.from_values(["*", "LIST", ""]),
            source=SPEC_SERVER,
        ),
        IrcMessage(
            IrcCommand("PRIVMSG"),
            IrcParameters.from_values(["#chan", "Hey!"]),
            source=SPEC_DAN,
        ),
        IrcMessage(
            IrcCommand("PRIVMSG"),
            IrcParameters.from_values(["#chan", ":-)"]),
            source=SPEC_DAN,
        ),
    ],
    render,
)


@pytest.mark.parametrize(
    "message", ROUND_TRIP_MESSAGES.values(), ids=ROUND_TRIP_MESSAGES.keys()
)
def test_message_round_trip(message: IrcMessage) -> None:
    """Design requirement: IrcMessage.decode(m.encode()) has the same command,
    parameters, tags and source.
    """
    assert _message_parts(IrcMessage.decode(message.encode())) == _message_parts(
        message
    )
