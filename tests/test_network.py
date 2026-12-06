"""Tests for the parts of the client that talk to a server
(salty_irc_client.net and the async functions in salty_irc_client.client).

Each test starts a small IRC server on this machine that speaks real TLS,
with a certificate from a throwaway certificate authority (trustme). The
client trusts it only because SSL_CERT_FILE points OpenSSL at that authority
for the test; the client's own code still verifies certificates as usual.

Most servers replay a real session from tests/data/captures/, byte for byte,
so the client is tested against what real servers send.
"""

import asyncio
import logging
import os
import runpy
import ssl
import sys
from collections.abc import AsyncGenerator, Coroutine, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
import trustme

from salty_irc_client import client, net
from salty_irc_client.client import (
    HELP,
    QUIT_REASON,
    ChatState,
    IrcConfig,
    format_message,
    main,
    read_keyboard,
    register,
    run,
    stay_connected,
)
from salty_irc_client.command_ids import IrcCommandName, IrcNumeric
from salty_irc_client.message import IrcMessage
from salty_irc_client.net import Connection
from tests.captures import (
    CAPTURE_FILES,
    CAPTURE_NAMES,
    CHANNEL,
    RECEIVED,
    captured_data,
)

HOST = "127.0.0.1"
END_TOKEN = "salty-end"
SECONDS_TO_WAIT = 10

# ---------------------------------------------------------------------------
# A fake server, a keyboard, and the certificates they need
# ---------------------------------------------------------------------------


@dataclass
class FakeServer:
    """Sends `lines` as soon as a client connects, then records each line the
    client sends. It hangs up when the client sends a line starting with
    `hang_up_on`, after sending `farewell`; if that's None, it waits for the
    client to hang up. If `hang_up_at_once` is set, it hangs up as soon as
    `lines` are sent.
    """

    lines: list[bytes]
    hang_up_on: str | None = "QUIT"
    hang_up_at_once: bool = False
    farewell: list[bytes] = field(default_factory=list)
    received: list[str] = field(default_factory=list)
    finished: asyncio.Event = field(default_factory=asyncio.Event)

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        for line in self.lines:
            writer.write(line + b"\r\n")
        await writer.drain()

        while not self.hang_up_at_once:
            data = await reader.readline()
            if not data:
                break

            line = data.decode("utf-8").removesuffix("\r\n")
            self.received.append(line)
            if self.hang_up_on is not None and line.startswith(self.hang_up_on):
                for goodbye in self.farewell:
                    writer.write(goodbye + b"\r\n")
                await writer.drain()
                break

        writer.close()
        self.finished.set()

    @asynccontextmanager
    async def serving(self, tls: ssl.SSLContext) -> AsyncGenerator[int]:
        """Listens on HOST while inside `async with`, giving the port."""
        listener = await asyncio.start_server(self.handle, HOST, 0, ssl=tls)
        address = cast("tuple[str, int]", listener.sockets[0].getsockname())
        try:
            yield address[1]
        finally:
            listener.close()
            await listener.wait_closed()

    async def wait_until_finished(self) -> None:
        _ = await self.finished.wait()

    async def wait_until_received(self, line: str) -> None:
        async with asyncio.timeout(SECONDS_TO_WAIT):
            while line not in self.received:
                await asyncio.sleep(0.01)


@dataclass
class Keyboard:
    """Stands in for stdin: a pipe the client reads typed lines from."""

    write_end: int
    is_open: bool = True

    def type(self, text: str) -> None:
        _ = os.write(self.write_end, text.encode("utf-8"))

    def close(self) -> None:
        if self.is_open:
            os.close(self.write_end)
            self.is_open = False


@pytest.fixture
def keyboard(monkeypatch: pytest.MonkeyPatch) -> Iterator[Keyboard]:
    read_end, write_end = os.pipe()
    stdin = os.fdopen(read_end)
    monkeypatch.setattr(sys, "stdin", stdin)
    typing = Keyboard(write_end)
    yield typing
    typing.close()
    stdin.close()


@pytest.fixture
def certificate_authority() -> trustme.CA:
    return trustme.CA()


@pytest.fixture
def tls(certificate_authority: trustme.CA, tmp_path: Path) -> ssl.SSLContext:
    """The fake server's TLS settings, with a certificate for HOST."""
    path = tmp_path / "server.pem"
    certificate = certificate_authority.issue_cert(HOST)
    certificate.private_key_and_cert_chain_pem.write_to_path(str(path))
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(path)
    return context


@pytest.fixture
def trusted(
    certificate_authority: trustme.CA,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "ca.pem"
    certificate_authority.cert_pem.write_to_path(str(path))
    monkeypatch.setenv("SSL_CERT_FILE", str(path))


def run_scenario[T](scenario: Coroutine[object, object, T]) -> T:
    """Runs the async part of a test, failing it if it hangs."""

    async def limited() -> T:
        async with asyncio.timeout(SECONDS_TO_WAIT):
            return await scenario

    return asyncio.run(limited())


def config_for(port: int) -> IrcConfig:
    return IrcConfig(server=HOST, port=port)


def ping(token: str) -> bytes:
    return f"PING :{token}".encode()


def pong(token: str) -> str:
    return f"PONG :{token}"


# ---------------------------------------------------------------------------
# Splitting a captured session into its registration and the rest
# ---------------------------------------------------------------------------


def is_welcome(data: bytes) -> bool:
    message = IrcMessage.decode(data.decode("utf-8") + "\r\n")
    return message.command.command == IrcNumeric.RPL_WELCOME


def registration_part(path: Path) -> list[bytes]:
    """Every line received up to and including RPL_WELCOME (001)."""
    lines: list[bytes] = []
    for data in captured_data(path, RECEIVED):
        lines.append(data)
        if is_welcome(data):
            return lines
    raise AssertionError(f"{path.name} has no RPL_WELCOME")


def chat_part(path: Path) -> list[bytes]:
    """Every line received after RPL_WELCOME (001)."""
    received = captured_data(path, RECEIVED)
    return received[len(registration_part(path)) :]


def decoded(lines: list[bytes]) -> list[IrcMessage]:
    return [IrcMessage.decode(data.decode("utf-8") + "\r\n") for data in lines]


def welcomed_nick(path: Path) -> str:
    """The nick RPL_WELCOME was sent to: its first parameter, `<client>`."""
    welcome = decoded(registration_part(path))[-1]
    return welcome.parameters.values[0]


def pongs_for(messages: list[IrcMessage]) -> list[str]:
    """Spec, PING: "When receiving a PING message, clients or servers must
    reply to it with a PONG message with the same <token> value."
    """
    expected: list[str] = []
    for message in messages:
        if message.command.command == IrcCommandName.PING:
            expected.append("PONG" + message.parameters.encode())
    return expected


def cap_ls_ends(messages: list[IrcMessage]) -> int:
    """How many CAP LS replies finished. IRCv3 Capability Negotiation: when a
    reply is split over several lines, "the client MUST NOT send CAP END
    until the last line", and every line but the last has `*` before the list
    of capabilities, so the last one is `CAP <nick> LS :<caps>`.
    """
    ends = 0
    for message in messages:
        parts = message.parameters.values
        is_cap_ls = message.command.command == IrcCommandName.CAP and parts[1:2] == [
            "LS"
        ]
        if is_cap_ls and len(parts) == 3:
            ends += 1
    return ends


def sent_commands(lines: list[str]) -> list[str]:
    return [IrcMessage.decode(line + "\r\n").command.command for line in lines]


# ---------------------------------------------------------------------------
# net.Connection
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("trusted")
def test_connection_sends_and_receives(tls: ssl.SSLContext) -> None:
    async def scenario() -> None:
        server = FakeServer([ping("hello")], hang_up_on=pong("hello"))
        async with server.serving(tls) as port:
            connection = await Connection.open(HOST, port)

            message = await connection.receive_message()
            assert message is not None
            assert message.command.command == IrcCommandName.PING

            await client.answer_ping(connection, message)
            await server.wait_until_finished()
            assert await connection.receive_message() is None
            await connection.close()
            assert server.received == [pong("hello")]

    run_scenario(scenario())


def test_connection_refuses_an_untrusted_certificate(
    tls: ssl.SSLContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Design: the client always checks the server's certificate, so a
    certificate from an authority it doesn't trust is refused.
    """
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)

    async def scenario() -> None:
        server = FakeServer([])
        with pytest.raises(ssl.SSLCertVerificationError):
            async with server.serving(tls) as port:
                _ = await Connection.open(HOST, port)

    run_scenario(scenario())


@pytest.mark.usefixtures("trusted")
def test_receive_skips_empty_and_malformed_lines(
    tls: ssl.SSLContext, caplog: pytest.LogCaptureFixture
) -> None:
    """Design: an empty line is skipped, and a line that won't decode is
    logged and skipped, so one bad line doesn't end the connection. A NUL
    can't be in any parameter (`nospcrlfcl` and `trailing` both exclude it).
    """
    first_real_line = captured_data(CAPTURE_FILES[0], RECEIVED)[0]
    bad_line = "PRIVMSG #a :\0"
    with pytest.raises(ValueError) as error:
        _ = IrcMessage.decode(bad_line + "\r\n")

    async def scenario() -> None:
        server = FakeServer(
            [b"", bad_line.encode(), first_real_line], hang_up_at_once=True
        )
        async with server.serving(tls) as port:
            connection = await Connection.open(HOST, port)
            message = await connection.receive_message()
            assert message == decoded([first_real_line])[0]
            assert await connection.receive_message() is None
            await connection.close()

    with caplog.at_level(logging.WARNING):
        run_scenario(scenario())
    assert caplog.messages == [f"skipping malformed line {bad_line}: {error.value}"]


def test_connection_gives_up_when_the_server_never_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Design: connecting has a time limit, so a server that accepts the
    connection but never answers can't leave the client waiting forever.
    This server never starts TLS, so the client's handshake never finishes.
    """
    monkeypatch.setattr(net, "CONNECT_TIMEOUT_SECONDS", 0.1)

    async def never_answer(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        _ = await reader.read()
        writer.close()

    async def scenario() -> None:
        listener = await asyncio.start_server(never_answer, HOST, 0)
        address = cast("tuple[str, int]", listener.sockets[0].getsockname())
        with pytest.raises(TimeoutError):
            _ = await Connection.open(HOST, address[1])
        listener.close()
        await listener.wait_closed()

    run_scenario(scenario())


@pytest.mark.usefixtures("trusted")
def test_receive_falls_back_to_latin_1(tls: ssl.SSLContext) -> None:
    """Spec, Character Encodings: "When decoding, we generally recommend trying
    UTF-8 and falling back to Latin-1". The byte E9 on its own isn't valid
    UTF-8; in Latin-1 it's "é".
    """

    async def scenario() -> None:
        server = FakeServer(
            [b":irc.example.com NOTICE * :caf\xe9"], hang_up_at_once=True
        )
        async with server.serving(tls) as port:
            connection = await Connection.open(HOST, port)
            message = await connection.receive_message()
            await connection.close()
            assert message is not None
            assert message.parameters.values == ["*", "café"]

    run_scenario(scenario())


# ---------------------------------------------------------------------------
# client.register, replaying each captured registration
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("trusted")
@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_register_replays_capture(path: Path, tls: ssl.SSLContext) -> None:
    """Spec, Connection Registration: the client sends `CAP LS 302`, then NICK
    and USER (`USER <username> 0 * <realname>`), and CAP END ends capability
    negotiation. "Servers may send PING during connection registration and
    clients must reply to them". Registration is done at RPL_WELCOME (001).
    """
    lines = registration_part(path)

    async def scenario() -> str:
        server = FakeServer(lines, hang_up_on=None)
        async with server.serving(tls) as port:
            config = config_for(port)
            connection = await Connection.open(config.server, config.port)
            nick = await register(connection, config)
            await connection.close()
            await server.wait_until_finished()

            assert server.received[:3] == [
                "CAP LS :302",
                f"NICK :{config.nick}",
                f"USER {config.nick} 0 * :{config.realname}",
            ]
            later = server.received[3:]
            assert [line for line in later if line.startswith("PONG")] == pongs_for(
                decoded(lines)
            )
            caps = [line for line in later if line.startswith("CAP")]
            assert caps == ["CAP :END"] * cap_ls_ends(decoded(lines))
            return nick

    assert run_scenario(scenario()) == welcomed_nick(path)


@pytest.mark.usefixtures("trusted")
def test_register_tries_another_nick_when_taken(tls: ssl.SSLContext) -> None:
    """Spec, NICK: ERR_NICKNAMEINUSE (433) is "Returned when a NICK command
    cannot be successfully completed as the desired nickname is already in
    use on the network." Design: try again with `_` on the end. The 433 line
    is real (hackint), followed by that session's RPL_WELCOME.
    """
    hackint = CAPTURE_FILES[CAPTURE_NAMES.index("hackint-plain")]
    taken = [data for data in captured_data(hackint, RECEIVED) if b" 433 " in data]
    welcome = registration_part(hackint)[-1]

    async def scenario() -> str:
        server = FakeServer([taken[0], welcome], hang_up_on=None)
        async with server.serving(tls) as port:
            config = config_for(port)
            connection = await Connection.open(config.server, config.port)
            nick = await register(connection, config)
            await connection.close()
            await server.wait_until_finished()
            assert f"NICK :{config.nick}_" in server.received
            return nick

    assert run_scenario(scenario()) == IrcConfig().nick + "_"


@pytest.mark.usefixtures("trusted")
def test_register_fails_when_the_server_hangs_up(tls: ssl.SSLContext) -> None:
    """Spec, ERROR: "This message is sent from a server to a client to report
    a fatal error, before terminating the client's connection." The line is
    the last one a real server (Libera.Chat) sent.
    """
    libera = CAPTURE_FILES[CAPTURE_NAMES.index("libera-plain")]
    error = captured_data(libera, RECEIVED)[-1]

    async def scenario() -> None:
        server = FakeServer([error], hang_up_at_once=True)
        async with server.serving(tls) as port:
            config = config_for(port)
            connection = await Connection.open(config.server, config.port)
            with pytest.raises(ConnectionError, match="closed the connection"):
                _ = await register(connection, config)
            await connection.close()

    run_scenario(scenario())


# ---------------------------------------------------------------------------
# client.stay_connected, replaying each captured chat session
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("trusted")
@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_stay_connected_replays_capture(
    path: Path, tls: ssl.SSLContext, capsys: pytest.CaptureFixture[str]
) -> None:
    """Spec, PING: clients "must reply to it with a PONG message with the same
    <token> value". Spec, JOIN: a successful join is confirmed by "A JOIN
    message with the client as the message <source> and the channel they have
    joined as the first parameter". Design: every other message is shown, one
    line each. The session ends with our own PING so we know when the client
    has handled everything before it.
    """
    lines = [*chat_part(path), ping(END_TOKEN)]

    async def scenario() -> ChatState:
        server = FakeServer(lines, hang_up_on=pong(END_TOKEN))
        async with server.serving(tls) as port:
            connection = await Connection.open(HOST, port)
            state = ChatState(nick=welcomed_nick(path))
            await stay_connected(connection, state)
            await connection.close()
            assert server.received == pongs_for(decoded(lines))
            return state

    state = run_scenario(scenario())
    assert state.channel == CHANNEL

    expected: list[str] = []
    for message in decoded(lines):
        if message.command.command != IrcCommandName.PING:
            expected.append(format_message(message))
    assert capsys.readouterr().out.removesuffix("\n").split("\n") == expected


# ---------------------------------------------------------------------------
# client.read_keyboard
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("trusted")
def test_keyboard_lines_are_sent_until_quit(
    tls: ssl.SSLContext, keyboard: Keyboard, capsys: pytest.CaptureFixture[str]
) -> None:
    """Design: text goes to the current channel and is shown as ours; an
    unknown command shows the help; a line that can't be sent (a NUL can't be
    in a parameter) shows why; `/join` is sent as JOIN; `/quit` sends QUIT and
    stops reading.
    """
    keyboard.type(f"hello\n/nope\n/join #a\0b\n/join {CHANNEL}\n/quit\n")

    async def scenario() -> None:
        server = FakeServer([])
        async with server.serving(tls) as port:
            connection = await Connection.open(HOST, port)
            state = ChatState(nick="SaltyTaro", channel=CHANNEL)
            await read_keyboard(connection, state)
            await server.wait_until_finished()
            await connection.close()
            assert server.received == [
                f"PRIVMSG {CHANNEL} :hello",
                f"JOIN :{CHANNEL}",
                f"QUIT :{QUIT_REASON}",
            ]

    run_scenario(scenario())
    shown = capsys.readouterr().out.splitlines()
    assert shown[0] == f"{CHANNEL} [SaltyTaro] hello"
    assert shown[1] == HELP
    assert "NUL" in shown[2]


@pytest.mark.usefixtures("trusted")
def test_keyboard_falls_back_to_latin_1(
    tls: ssl.SSLContext, keyboard: Keyboard
) -> None:
    """Spec, Character Encodings: "When decoding, we generally recommend trying
    UTF-8 and falling back to Latin-1". Design: typed lines are read the same
    way as lines from the server, so a terminal using Latin-1 still works.
    The byte E9 on its own isn't valid UTF-8; in Latin-1 it's "é".
    """
    _ = os.write(keyboard.write_end, b"caf\xe9\n")
    keyboard.close()

    async def scenario() -> None:
        server = FakeServer([])
        async with server.serving(tls) as port:
            connection = await Connection.open(HOST, port)
            state = ChatState(nick="SaltyTaro", channel=CHANNEL)
            await read_keyboard(connection, state)
            await server.wait_until_finished()
            await connection.close()
            assert server.received[0] == f"PRIVMSG {CHANNEL} :café"

    run_scenario(scenario())


@pytest.mark.usefixtures("trusted")
def test_keyboard_closing_sends_quit(tls: ssl.SSLContext, keyboard: Keyboard) -> None:
    """Design: when stdin ends (Ctrl+D), the client quits properly."""
    keyboard.close()

    async def scenario() -> None:
        server = FakeServer([])
        async with server.serving(tls) as port:
            connection = await Connection.open(HOST, port)
            await read_keyboard(connection, ChatState(nick="SaltyTaro"))
            await server.wait_until_finished()
            await connection.close()
            assert server.received == [f"QUIT :{QUIT_REASON}"]

    run_scenario(scenario())


# ---------------------------------------------------------------------------
# client.run: a whole session
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("trusted", "keyboard")
@pytest.mark.parametrize("path", CAPTURE_FILES, ids=CAPTURE_NAMES)
def test_run_until_the_server_hangs_up(
    path: Path, tls: ssl.SSLContext, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whole captured session, from connecting to the server hanging up.
    Design: when the server hangs up, the client stops reading the keyboard
    too (which closes stdin) and nothing more is sent.
    """
    lines = [*registration_part(path), *chat_part(path), ping(END_TOKEN)]

    async def scenario() -> None:
        server = FakeServer(lines, hang_up_on=pong(END_TOKEN))
        async with server.serving(tls) as port:
            await run(config_for(port))
            assert sent_commands(server.received).count(IrcCommandName.QUIT) == 0
            assert sys.stdin.closed

    run_scenario(scenario())
    assert f"Registered as {welcomed_nick(path)}." in capsys.readouterr().out


@pytest.mark.usefixtures("trusted", "keyboard")
def test_run_quits_when_cancelled(
    tls: ssl.SSLContext, capsys: pytest.CaptureFixture[str]
) -> None:
    """Design: Ctrl+C cancels the client, which then sends QUIT and shows
    everything the server sends until it closes the connection. Spec, QUIT:
    "The server acknowledges this by replying with an ERROR message and
    closing the connection to the client." The farewell is the last two lines
    the Ergo testnet really sent: our own QUIT, then ERROR.
    """
    ergo = CAPTURE_FILES[CAPTURE_NAMES.index("ergo-plain")]
    lines = [*registration_part(ergo), ping(END_TOKEN)]
    farewell = captured_data(ergo, RECEIVED)[-2:]

    async def scenario() -> None:
        server = FakeServer(lines, farewell=farewell)
        async with server.serving(tls) as port:
            task = asyncio.create_task(run(config_for(port)))
            await server.wait_until_received(pong(END_TOKEN))
            _ = task.cancel()
            await task
            assert server.received[-1] == f"QUIT :{QUIT_REASON}"

    run_scenario(scenario())
    shown = capsys.readouterr().out.splitlines()
    assert shown[-2:] == [format_message(message) for message in decoded(farewell)]


@pytest.mark.usefixtures("trusted")
def test_run_chats_in_the_joined_channel(
    tls: ssl.SSLContext, keyboard: Keyboard, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whole session with typing: registration and our own JOIN are real
    lines from Libera.Chat. Once the server confirms the JOIN, typed text goes
    to that channel, shown with our nick; `/quit` ends the session.
    """
    libera = CAPTURE_FILES[CAPTURE_NAMES.index("libera-plain")]
    nick = welcomed_nick(libera)
    joins = [
        data
        for data, message in zip(chat_part(libera), decoded(chat_part(libera)))
        if client.joined_channel(message, nick) == CHANNEL
    ]
    lines = [*registration_part(libera), joins[0], ping(END_TOKEN)]

    async def scenario() -> None:
        server = FakeServer(lines)
        async with server.serving(tls) as port:
            task = asyncio.create_task(run(config_for(port)))
            await server.wait_until_received(pong(END_TOKEN))
            keyboard.type("hello\n")
            await server.wait_until_received(f"PRIVMSG {CHANNEL} :hello")
            keyboard.type("/quit\n")
            await task
            assert server.received[-1] == f"QUIT :{QUIT_REASON}"

    run_scenario(scenario())
    assert f"{CHANNEL} [{nick}] hello" in capsys.readouterr().out.splitlines()


# ---------------------------------------------------------------------------
# client.main
# ---------------------------------------------------------------------------


def answer_prompts(monkeypatch: pytest.MonkeyPatch, answers: list[str]) -> None:
    remaining = iter(answers)

    def fake_input(prompt: str) -> str:
        assert prompt.endswith(": ")
        return next(remaining)

    monkeypatch.setattr("builtins.input", fake_input)


@pytest.mark.usefixtures("keyboard")
def test_main_uses_the_answers_and_defaults(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Design: each prompt shows a default, an empty answer keeps it (and the
    later prompts are still asked), and the port is turned into a number.
    Reading the keyboard makes stdin non-blocking; main sets it back, so the
    shell isn't left broken.
    """
    used: list[IrcConfig] = []

    async def fake_run(config: IrcConfig) -> None:
        used.append(config)
        os.set_blocking(sys.stdin.fileno(), False)

    monkeypatch.setattr(client, "run", fake_run)
    answer_prompts(monkeypatch, ["", "7000", "", "Salty"])
    main()
    assert used == [IrcConfig(port=7000, realname="Salty")]
    assert os.get_blocking(sys.stdin.fileno())
    assert capsys.readouterr().out == "Disconnected\n"


@pytest.mark.usefixtures("keyboard")
def test_main_after_ctrl_c(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def interrupted_run(_config: IrcConfig) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(client, "run", interrupted_run)
    answer_prompts(monkeypatch, ["", "", "", ""])
    main()
    assert capsys.readouterr().out == "Disconnected\n"


@pytest.mark.usefixtures("trusted", "keyboard")
def test_main_reports_a_failed_connection(
    tls: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Design: a connection that can't be made is reported in one line, not
    a traceback. The port is one a fake server used; that server stopped when
    its event loop ended, so nothing is listening there.
    """

    async def get_port() -> int:
        async with FakeServer([]).serving(tls) as port:
            return port

    port = run_scenario(get_port())
    answer_prompts(monkeypatch, [HOST, str(port), "", ""])
    main()
    shown = capsys.readouterr().out.splitlines()
    assert shown[0].startswith("Connection failed: ")
    assert shown[-1] == "Disconnected"


@pytest.mark.usefixtures("keyboard")
def test_main_when_stdin_is_already_closed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Design: closing the keyboard (as read_keyboard does when it stops)
    closes stdin, and main must still finish cleanly.
    """

    async def run_that_closes_stdin(_config: IrcConfig) -> None:
        _ = sys.stdin.close()

    monkeypatch.setattr(client, "run", run_that_closes_stdin)
    answer_prompts(monkeypatch, ["", "", "", ""])
    main()
    assert capsys.readouterr().out == "Disconnected\n"


def test_python_dash_m_runs_main(monkeypatch: pytest.MonkeyPatch) -> None:
    """`python -m salty_irc_client` runs client.main; importing the module
    without running it doesn't.
    """
    calls: list[str] = []
    monkeypatch.setattr(client, "main", lambda: calls.append("main"))
    _ = runpy.run_module("salty_irc_client", run_name="salty_irc_client.__main__")
    assert calls == []
    _ = runpy.run_module("salty_irc_client", run_name="__main__")
    assert calls == ["main"]
