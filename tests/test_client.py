"""Tests for turning typed lines into messages, and messages into lines to show
(salty_irc_client.client).

Message shapes come from the Modern IRC Client Protocol
(https://modern.ircdocs.horse/), and every example message is copied from it.
How a typed line or a received message is shown is this client's own design,
not a protocol rule; those tests say so in their docstrings.
"""

import pytest

from salty_irc_client.client import format_message, input_to_message
from salty_irc_client.message import IrcMessage


def _parts(message: IrcMessage) -> list[str]:
    return [param.identifier for param in message.parameters.parameters]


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
    assert _parts(message) == ["#test"]


def test_text_is_sent_to_the_current_channel() -> None:
    """Spec, PRIVMSG message: `Parameters: <target>{,<target>} <text to be sent>`.
    Design: a line that isn't a command is sent to the channel last joined.
    Values from the spec's example `:dan!~h@localhost PRIVMSG #coolpeople :Hi everyone!`.
    """
    message = input_to_message("Hi everyone!", "#coolpeople")
    assert message is not None
    assert message.command.command == "PRIVMSG"
    assert _parts(message) == ["#coolpeople", "Hi everyone!"]


def test_quit_command() -> None:
    """Spec, QUIT message: `Parameters: [<reason>]`. Design: `/quit` sends a
    QUIT with at most one parameter, the reason.
    """
    message = input_to_message("/quit", "#coolpeople")
    assert message is not None
    assert message.command.command == "QUIT"
    assert len(_parts(message)) <= 1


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
