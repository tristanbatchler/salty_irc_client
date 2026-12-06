"""Tests for turning typed lines into messages, and messages into lines to show
(salty_irc_client.client).

Message shapes come from the Modern IRC Client Protocol
(https://modern.ircdocs.horse/), and every example message is copied from it.
How a typed line or a received message is shown is this client's own design,
not a protocol rule; those tests say so in their docstrings.
"""

import pytest

from salty_irc_client.client import format_message, input_to_message, joined_channel
from salty_irc_client.command_ids import IrcNumeric
from salty_irc_client.message import IrcMessage

# ---------------------------------------------------------------------------
# Typed lines -> messages to send
# ---------------------------------------------------------------------------


def test_join_command() -> None:
    """Spec, JOIN message: `Parameters: <channel>{,<channel>} [<key>{,<key>}]`.
    Design: `/join #test` joins one channel. `#test` is from the spec's example
    `:dan-!d@localhost JOIN #test`.
    """
    message = input_to_message("/join #test", None)
    assert message is not None
    assert message.command.command == "JOIN"
    assert message.parameters.values == ["#test"]


def test_text_is_sent_to_the_current_channel() -> None:
    """Spec, PRIVMSG message: `Parameters: <target>{,<target>} <text to be sent>`.
    Design: a line that isn't a command is sent to the channel last joined.
    Values from the spec's example `:dan!~h@localhost PRIVMSG #coolpeople :Hi everyone!`.
    """
    message = input_to_message("Hi everyone!", "#coolpeople")
    assert message is not None
    assert message.command.command == "PRIVMSG"
    assert message.parameters.values == ["#coolpeople", "Hi everyone!"]


def test_quit_command() -> None:
    """Spec, QUIT message: `Parameters: [<reason>]`. Design: `/quit` sends a
    QUIT with at most one parameter, the reason.
    """
    message = input_to_message("/quit", "#coolpeople")
    assert message is not None
    assert message.command.command == "QUIT"
    assert len(message.parameters.values) <= 1


@pytest.mark.parametrize(
    ("line", "channel"),
    [
        ("Hi everyone!", None),
        ("", "#coolpeople"),
        ("/join", None),
        ("/join ", None),
        ("/join #a #b", None),
        ("/part #test", "#test"),
    ],
)
def test_lines_that_send_nothing(line: str, channel: str | None) -> None:
    """Design: nothing is sent for text before joining a channel, an empty
    line, a `/join` without exactly one channel, or an unknown `/` command
    (so a mistyped command is never sent to the channel as text).
    """
    assert input_to_message(line, channel) is None


# ---------------------------------------------------------------------------
# Received messages -> lines to show
# Every input line is a spec example. The output format is this client's
# design, worded like the user's multiplayerv2 chat demo (ajishio).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (
            ":dan!~h@localhost PRIVMSG #coolpeople :Hi everyone!",
            "#coolpeople [dan] Hi everyone!",
        ),
        (
            ":Angel PRIVMSG Wiz :Hello are you receiving this message ?",
            "Wiz [Angel] Hello are you receiving this message ?",
        ),
        (":dan-!d@localhost JOIN #test", "+ dan- joined #test"),
        (":WiZ JOIN #Twilight_zone", "+ WiZ joined #Twilight_zone"),
        (":dan-!d@localhost PART #test", "- dan- left #test"),
        (
            ":dan-!d@localhost QUIT :Quit: Bye for now!",
            "- dan- quit (Quit: Bye for now!)",
        ),
    ],
)
def test_format_spec_examples(line: str, shown: str) -> None:
    """Spec examples, from the PRIVMSG, JOIN, PART and QUIT sections. Each
    shown line keeps what the spec's comment says the message means, e.g.
    "Message from dan to the channel #coolpeople".
    """
    assert format_message(IrcMessage.decode(line + "\r\n")) == shown


def test_format_other_messages_shows_the_line() -> None:
    """Design: anything not shown specially is shown as the message's IRC line,
    without the CR-LF. Example from the spec's KICK section:
    `:WiZ!jto@tolsun.oulu.fi KICK #Finnish John`. It shows with `:John`
    because the encoder always marks the last parameter with `:`, which the
    spec's grammar allows (`[ SPACE ":" trailing ]`).
    """
    message = IrcMessage.decode(":WiZ!jto@tolsun.oulu.fi KICK #Finnish John\r\n")
    assert format_message(message) == ":WiZ!jto@tolsun.oulu.fi KICK #Finnish :John"


@pytest.mark.parametrize(
    ("line", "numeric", "rest"),
    [
        (
            ":ircd.stealth.net 302 yournick :syrk=+syrk@millennium.stealth.net",
            IrcNumeric.RPL_USERHOST,
            "syrk=+syrk@millennium.stealth.net",
        ),
        (
            ":server.example 406 val someone :There was no such nickname",
            IrcNumeric.ERR_WASNOSUCHNICK,
            "someone: There was no such nickname",
        ),
        (
            ":calcium.libera.chat 319 val val :#ircv3 #libera +#limnoria",
            IrcNumeric.RPL_WHOISCHANNELS,
            "val: #ircv3 #libera +#limnoria",
        ),
        (
            ":example.com 400 dan!~d@n PACK :Could not process multiple invalid parameters",
            IrcNumeric.ERR_UNKNOWNERROR,
            "PACK: Could not process multiple invalid parameters",
        ),
        (
            ":example.com 400 dan!~d@n PACK BOX :Could not find box to pack",
            IrcNumeric.ERR_UNKNOWNERROR,
            "PACK BOX: Could not find box to pack",
        ),
    ],
)
def test_format_numerics(line: str, numeric: IrcNumeric, rest: str) -> None:
    """Spec examples from the USERHOST, WHOWAS, WHOIS and ERR_UNKNOWNERROR
    sections. Spec, Numerics: "the first parameter of most numerics is the
    target of that numeric (the nickname of the client that is receiving it)",
    and every numeric listed there starts with `<client>` except RPL_NONE.
    Design: show the numeric's name, then the parameters after `<client>`, with
    the last one (usually the human-readable text) after a colon.
    """
    assert (
        format_message(IrcMessage.decode(line + "\r\n")) == f"* {numeric.name}: {rest}"
    )


def test_format_numeric_not_in_spec_shows_the_line() -> None:
    """Design: a numeric the spec doesn't list is shown as its raw line, since
    there's no name to give it. `250` isn't in the spec's Numerics section;
    this line is one Libera.Chat sent during registration.
    """
    line = ":zirconium.libera.chat 250 SaltyTaro :Highest connection count: 2668 (2667 clients) (36101 connections received)"
    assert format_message(IrcMessage.decode(line + "\r\n")) == line


# ---------------------------------------------------------------------------
# Which channel we're in: only a JOIN the server sends back for our own nick
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "nick", "channel"),
    [
        (":dan-!d@localhost JOIN #test", "dan-", "#test"),
        (":WiZ JOIN #Twilight_zone", "WiZ", "#Twilight_zone"),
        (":dan-!d@localhost JOIN #test", "SaltyTaro", None),
        (":dan-!d@localhost PART #test", "dan-", None),
        (
            ":zirconium.libera.chat 403 SaltyTaro saltytaro-test :No such channel",
            "SaltyTaro",
            None,
        ),
    ],
)
def test_joined_channel(line: str, nick: str, channel: str | None) -> None:
    """Spec, JOIN message: "If a client’s JOIN command to the server is
    successful, the server MUST send, in this order: A JOIN message with the
    client as the message <source> and the channel they have joined as the
    first parameter of the message." The JOIN lines are the spec's examples.
    Design: only that JOIN switches the current channel; someone else's JOIN,
    a PART, or an error reply doesn't. The 403 line is Libera.Chat's reply to
    a failed `/join saltytaro-test`.
    """
    assert joined_channel(IrcMessage.decode(line + "\r\n"), nick) == channel
