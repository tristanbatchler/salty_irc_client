"""Tests run over every line real IRC servers sent us (tests/data/captures/).

The captures were recorded with scripts/capture.py from nine public networks
running eight different server programs. Each line is real server output, so
these tests check the decoder against what servers actually send, not just
what the specs say they send. What's checked is this library's design:

* every line decodes (they're all well-formed: irctokens reads all of them)
* decode -> encode -> decode gives back the same message
* the message agrees with irctokens, an established IRC parser
  (https://github.com/jesopo/irctokens) built on the same parser-tests data
* every message can be shown as one line of text
"""

from pathlib import Path

import pytest
from irctokens.line import tokenise

from salty_irc_client.client import format_message
from salty_irc_client.message import IrcMessage
from tests.captures import (
    CAPTURE_FILES,
    CAPTURE_NAMES,
    RECEIVED,
    SENT,
    captured_lines,
    received_messages,
)
from tests.test_client import has_control_characters


def test_there_are_captures() -> None:
    assert len(CAPTURE_FILES) >= 18


@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_every_captured_line_decodes(path: Path) -> None:
    lines = captured_lines(path, RECEIVED)
    assert len(lines) > 100

    for line in lines:
        _ = IrcMessage.decode(line + "\r\n")


@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_every_captured_line_round_trips(path: Path) -> None:
    for line, message in received_messages(path):
        assert IrcMessage.decode(message.encode()) == message, line


@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_every_captured_line_agrees_with_irctokens(path: Path) -> None:
    for line, message in received_messages(path):
        expected = tokenise(line)
        assert message.command.command == expected.command, line
        assert message.parameters.values == expected.params, line

        source = None
        if message.source is not None:
            source = message.source.encode()
        assert source == expected.source, line

        tags = None
        if message.tags is not None:
            tags = {}
            for tag in message.tags.tags:
                tags[tag.key.encode()] = tag.value or ""
        assert tags == expected.tags, line


@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_every_captured_line_shows_as_one_line(path: Path) -> None:
    for line, message in received_messages(path):
        shown = format_message(message)
        assert shown != "", line
        assert not has_control_characters(shown), line


@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_every_line_we_sent_decodes(path: Path) -> None:
    """The probes include lines servers reject (e.g. `NICK #bad`), but every
    one is still a well-formed message, so the decoder must accept it.
    """
    for line in captured_lines(path, SENT):
        _ = IrcMessage.decode(line + "\r\n")
