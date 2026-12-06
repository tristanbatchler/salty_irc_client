"""Property-based tests (Hypothesis) for salty_irc_client.message.

Instead of fixed examples, Hypothesis generates many messages from the
grammar and checks a rule holds for every one. When a rule fails, it shrinks
the input to the smallest one that still fails.

The generators follow the grammars quoted in message.py (modern.ircdocs.horse
and IRCv3 message-tags), with one exception, because the grammar itself is
ambiguous there:

* A bare nick (no user or host) never contains '.': the modern spec says
  nicknames "SHOULD NOT contain any dot character", and a bare source with a
  dot is read as a server name.

The rules themselves (round trips, nothing but ValueError, no CR/LF/NUL
inside a line) are this library's design, not quotes from a spec.
"""

import string

from hypothesis import assume, example, given
from hypothesis import strategies as st
from irctokens.line import tokenise

from salty_irc_client.client import format_message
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
from tests.test_client import has_control_characters

# ---------------------------------------------------------------------------
# Generators, one per grammar rule
# ---------------------------------------------------------------------------


def text_without(chars: str, min_size: int = 0) -> st.SearchStrategy[str]:
    """Any text that can be sent as UTF-8, except the given characters."""
    return st.text(
        st.characters(codec="utf-8", exclude_characters=chars), min_size=min_size
    )


def join(first: str, rest: str) -> str:
    return first + rest


def first_then_rest(first_without: str, rest_without: str) -> st.SearchStrategy[str]:
    first = st.characters(codec="utf-8", exclude_characters=first_without)
    return st.builds(join, first, text_without(rest_without))


def to_parameters(middle: list[str], last: list[str]) -> IrcParameters:
    return IrcParameters.from_values(middle + last)


def to_server(left: str, right: str) -> str:
    return left + "." + right


commands = st.one_of(
    st.text(string.ascii_letters, min_size=1, max_size=12),
    st.text(string.digits, min_size=3, max_size=3),
).map(IrcCommand)

middles = first_then_rest("\0\r\n :", "\0\r\n ")
trailings = text_without("\0\r\n")
parameters = st.builds(
    to_parameters,
    st.lists(middles, max_size=14),
    st.lists(trailings, max_size=1),
)


@st.composite
def tag_keys(draw: st.DrawFn) -> IrcTagKey:
    include_prefix = draw(st.booleans())
    vendor = draw(st.none() | text_without("\0\r\n ;="))
    identifier = draw(text_without("\0\r\n ;=/"))
    if vendor is not None:
        _ = assume(include_prefix or not vendor.startswith("+"))
    else:
        _ = assume(include_prefix or not identifier.startswith("+"))
    return IrcTagKey(identifier, include_prefix=include_prefix, vendor=vendor)


tags = st.builds(IrcTag, tag_keys(), st.none() | text_without("\0"))
tag_lists = st.lists(tags, min_size=1, max_size=6).map(
    lambda items: IrcTags(tuple(items))
)

NICK_FORBIDDEN = "\0\r\n ,*?!@"
nicks = first_then_rest(NICK_FORBIDDEN + "$:#&~%+", NICK_FORBIDDEN)
servers = st.builds(
    to_server,
    text_without("\0\r\n !@"),
    text_without("\0\r\n !@"),
)


@st.composite
def sources(draw: st.DrawFn) -> IrcSource:
    if draw(st.booleans()):
        return IrcSource(server=draw(servers))

    nick = draw(nicks)
    user = draw(st.none() | text_without("\0\r\n @"))
    host = draw(st.none() | text_without("\0\r\n "))
    if user is None and host is None:
        _ = assume("." not in nick)
    return IrcSource(nick=nick, user=user, host=host)


messages = st.builds(
    IrcMessage,
    command=commands,
    parameters=parameters,
    tags=st.none() | tag_lists,
    source=st.none() | sources(),
)

# Text made mostly of the characters that matter to the grammar, so random
# text often comes close to being a valid message.
IRC_PIECES = list("ab:;@!=/+.#*$\\ \r\n\0é") + [" :", "\\s", "PRIVMSG", "001"]
irc_like_text = st.lists(st.sampled_from(IRC_PIECES), max_size=20).map("".join)


# ---------------------------------------------------------------------------
# Every codec: decode(encode(x)) gives back x
# ---------------------------------------------------------------------------


@given(tag_keys())
def test_tag_key_round_trip(key: IrcTagKey) -> None:
    assert IrcTagKey.decode(key.encode()) == key


@given(tags)
def test_tag_round_trip(tag: IrcTag) -> None:
    assert IrcTag.decode(tag.encode()) == tag


@given(tag_lists)
def test_tags_round_trip(items: IrcTags) -> None:
    assert IrcTags.decode(items.encode()) == items


@given(commands)
def test_command_round_trip(command: IrcCommand) -> None:
    assert IrcCommand.decode(command.encode()) == command


@given(trailings)
def test_parameter_round_trip(value: str) -> None:
    parameter = IrcParameter(value)
    assert IrcParameter.decode(parameter.encode()) == parameter


@given(parameters)
def test_parameters_round_trip(params: IrcParameters) -> None:
    assert IrcParameters.decode(params.encode()) == params


@given(sources())
def test_source_round_trip(source: IrcSource) -> None:
    assert IrcSource.decode(source.encode()) == source


@given(messages)
def test_message_round_trip(message: IrcMessage) -> None:
    assert IrcMessage.decode(message.encode()) == message


# ---------------------------------------------------------------------------
# Encoding is always one safe line
# ---------------------------------------------------------------------------


@given(messages)
def test_encoded_message_is_exactly_one_line(message: IrcMessage) -> None:
    """Whatever is inside a message, encoding it must not let a CR, LF or NUL
    through, or one message could be read as two (or be cut short).
    """
    text = message.encode()
    assert text.endswith("\r\n")
    body = text.removesuffix("\r\n")
    assert "\r" not in body
    assert "\n" not in body
    assert "\0" not in body


# ---------------------------------------------------------------------------
# Decoding anything: either a message, or ValueError
# ---------------------------------------------------------------------------


@given(st.one_of(st.text(), irc_like_text))
@example("")
@example("@")
@example(":")
@example("@ :")
@example(":a!")
@example("@/a")
def test_decode_anything_gives_a_message_or_value_error(text: str) -> None:
    """net.py skips a line by catching ValueError. Any other error would end
    the connection, so decoding must never raise anything else, whatever the
    server sends. A decoded message must also survive a round trip.
    """
    try:
        message = IrcMessage.decode(text)
    except ValueError:
        return

    assert IrcMessage.decode(message.encode()) == message


@given(messages)
def test_format_never_fails(message: IrcMessage) -> None:
    """Whatever a message holds, it's shown without control characters, so a
    server or user can't send the terminal escape codes or line breaks.
    """
    assert not has_control_characters(format_message(message))


# ---------------------------------------------------------------------------
# Agreement with irctokens on generated lines
# ---------------------------------------------------------------------------


@given(messages)
def test_agrees_with_irctokens(message: IrcMessage) -> None:
    """irctokens (https://github.com/jesopo/irctokens) is an established
    parser built on the same ircdocs parser-tests. It upper-cases commands,
    and gives "" for a missing tag value, so both are compared that way.
    """
    line = message.encode().removesuffix("\r\n")
    expected = tokenise(line)

    assert message.command.command.upper() == expected.command
    assert message.parameters.values == expected.params

    source = None
    if message.source is not None:
        source = message.source.encode()
    assert source == expected.source

    expected_tags = None
    if message.tags is not None:
        expected_tags = {}
        for tag in message.tags.tags:
            expected_tags[tag.key.encode()] = tag.value or ""
    assert expected_tags == expected.tags
