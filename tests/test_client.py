"""Tests for turning typed lines into messages, and messages into lines to show
(salty_irc_client.client).

Message shapes come from the Modern IRC Client Protocol
(https://modern.ircdocs.horse/), and every example message is copied from it.
How a typed line or a received message is shown is this client's own design,
not a protocol rule; those tests say so in their docstrings.
"""

import unicodedata

import pytest

from salty_irc_client.client import (
    format_message,
    input_to_message,
    joined_channel,
    strip_formatting,
)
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
        (":dan-!d@localhost QUIT", "- dan- quit"),
    ],
)
def test_format_spec_examples(line: str, shown: str) -> None:
    """Spec examples, from the PRIVMSG, JOIN, PART and QUIT sections. Each
    shown line keeps what the spec's comment says the message means, e.g.
    "Message from dan to the channel #coolpeople". The last is the QUIT
    example without its reason, which is optional (`Parameters: [<reason>]`).
    """
    assert format_message(IrcMessage.decode(line + "\r\n")) == shown


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (
            ":calamity.esper.net NOTICE * :*** Looking up your hostname...",
            "* * [calamity.esper.net] *** Looking up your hostname...",
        ),
        (
            "NOTICE AUTH :*** Processing connection to irc.Prison.NET",
            "* AUTH [server] *** Processing connection to irc.Prison.NET",
        ),
    ],
)
def test_format_real_notices(line: str, shown: str) -> None:
    """Real lines from EsperNet and EFnet (tests/data/captures). Spec, NOTICE:
    `Parameters: <target> <text to be sent>`. Spec, Source: "If the source is
    missing from a message, it's is assumed to have originated from the
    client/server on the other end of the connection", so a NOTICE without
    one is shown as from the server. Design: notices start with `*`.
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


def test_format_numeric_with_only_the_client() -> None:
    """Design: a numeric with nothing after `<client>` shows just its name.
    RPL_WELCOME's format is `"<client> :Welcome to the <networkname> Network,
    <nick>[!<user>@<host>]"`; this one leaves the text out.
    """
    assert format_message(IrcMessage.decode(":irc.example.com 001 dan\r\n")) == (
        f"* {IrcNumeric.RPL_WELCOME.name}"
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


# ---------------------------------------------------------------------------
# Formatting codes and control characters are never shown
# ---------------------------------------------------------------------------


def has_control_characters(text: str) -> bool:
    for char in text:
        if unicodedata.category(char) == "Cc":
            return True
    return False


BOLD = "\x02"
COLOR = "\x03"
ITALICS = "\x1d"
RESET = "\x0f"


@pytest.mark.parametrize(
    ("code", "shown"),
    [
        (
            f"I love {COLOR}3IRC! {COLOR}It is the {COLOR}7best protocol ever!",
            "I love IRC! It is the best protocol ever!",
        ),
        (
            f"This is a {ITALICS}{COLOR}13,9cool {COLOR}message",
            "This is a cool message",
        ),
        (
            f"IRC {BOLD}is {COLOR}4,12so {COLOR}great{RESET}!",
            "IRC is so great!",
        ),
        (
            f"Rules: Don't spam 5{COLOR}13,8,6{COLOR},7,8, and especially not "
            + f"{BOLD}9{BOLD}{ITALICS}!",
            "Rules: Don't spam 5,6,7,8, and especially not 9!",
        ),
    ],
)
def test_strip_formatting_spec_examples(code: str, shown: str) -> None:
    """IRC Formatting (https://modern.ircdocs.horse/formatting), Examples: "the
    color formatting character (0x03) is displayed as C, the bold character
    (0x02) is displayed as B, the italics character (0x1D) is displayed as I,
    and the reset character (0x0F) is displayed as O." Each code here is the
    spec's, with those letters swapped back for the characters, and `shown`
    is the spec's "Output". Design: the client doesn't display formatting,
    which the spec allows: "Simply not display the formatting."
    """
    assert strip_formatting(code) == shown


@pytest.mark.parametrize(
    ("code", "shown"),
    [
        ("\x0399,99a", "a"),
        ("\x03123", "3"),
        ("\x03,1", ",1"),
        ("\x04FF0000red", "red"),
        ("\x04FF0000,00FF00both", "both"),
        (
            "\x11mono\x11 \x16reverse\x16 \x1fline\x1f \x1estrike\x1e",
            "mono reverse line strike",
        ),
    ],
)
def test_strip_formatting_forms(code: str, shown: str) -> None:
    """IRC Formatting, Forms of Color Codes: `<COLOR>` is "one or two ASCII
    digits", and "If there are two ASCII digits available where a <COLOR> is
    allowed, then two characters MUST always be read for it" (so `123` is
    colour 12, then "3"). `<CODE>,` means "display the , character as text".
    Hex colour (0x04) keeps "these same rules" with six hex digits. 0x11
    (monospace), 0x16 (reverse), 0x1F (underline) and 0x1E (strikethrough) are
    the other formatting characters.
    """
    assert strip_formatting(code) == shown


def test_strip_formatting_drops_terminal_escapes() -> None:
    """Design: control characters that aren't formatting, such as ESC (0x1B),
    which starts a terminal escape sequence, are never printed, so no one can
    change the user's terminal by sending a message.
    """
    assert strip_formatting("\x1b[31mred\x1b[0m") == "[31mred[0m"


def test_format_real_italics_line() -> None:
    """A real MOTD line from the Ergo testnet (tests/data/captures/ergo-plain.log)
    that uses italics (0x1D) and reset (0x0F).
    """
    line = ":testnet.ergo.chat 372 SaltyTaro :- - this is \x1ditalics text\x0f.\r\n"
    assert format_message(IrcMessage.decode(line)) == (
        "* RPL_MOTD: - - this is italics text."
    )
