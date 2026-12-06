import asyncio
import os
import re
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, fields
from typing import get_type_hints

from salty_irc_client.command_ids import IrcCommandName, IrcNumeric
from salty_irc_client.message import (
    IrcCommand,
    IrcMessage,
    IrcParameters,
)
from salty_irc_client.net import Connection, decode_line

QUIT_REASON = "Goodbye"
HELP = "Commands: /join #channel, /quit. Join a channel before sending messages."
COLOR_CODE = r"\x03(?:[0-9]{1,2}(?:,[0-9]{1,2})?)?"
HEX_COLOR_CODE = r"\x04(?:[0-9A-Fa-f]{6}(?:,[0-9A-Fa-f]{6})?)?"
TOGGLE_CODES = r"[\x02\x0f\x11\x16\x1d\x1e\x1f]"
FORMATTING_REGEX = re.compile(f"{COLOR_CODE}|{HEX_COLOR_CODE}|{TOGGLE_CODES}")


@dataclass
class IrcConfig:
    server: str = "testnet.ergo.chat"
    port: int = 6697
    nick: str = "SaltyTaro"
    realname: str = "Salty IRC Client"


@dataclass
class ChatState:
    nick: str
    channel: str | None = None


def make_message(command: IrcCommandName, params: Sequence[str]) -> IrcMessage:
    return IrcMessage(
        command=IrcCommand(command),
        parameters=IrcParameters.from_values(params),
    )


def format_numeric(numeric: IrcNumeric, parts: list[str]) -> str:
    details = parts[1:]
    if len(details) == 0:
        return f"* {numeric.name}"

    elif len(details) == 1:
        return f"* {numeric.name}: {details[0]}"

    middle = " ".join(details[:-1])
    return f"* {numeric.name}: {middle}: {details[-1]}"


def strip_formatting(text: str) -> str:
    text = FORMATTING_REGEX.sub("", text)
    shown = ""
    for char in text:
        if unicodedata.category(char) != "Cc":
            shown += char
    return shown


def format_message(message: IrcMessage) -> str:
    return strip_formatting(describe_message(message))


def describe_message(message: IrcMessage) -> str:
    command = message.command.command
    parts = message.parameters.values

    name = "server"
    if message.source is not None and message.source.nick is not None:
        name = message.source.nick
    elif message.source is not None and message.source.server is not None:
        name = message.source.server

    if command == IrcCommandName.PRIVMSG and len(parts) == 2:
        return f"{parts[0]} [{name}] {parts[1]}"

    elif command == IrcCommandName.NOTICE and len(parts) == 2:
        return f"* {parts[0]} [{name}] {parts[1]}"

    elif command == IrcCommandName.JOIN and len(parts) >= 1:
        return f"+ {name} joined {parts[0]}"

    elif command == IrcCommandName.PART and len(parts) >= 1:
        return f"- {name} left {parts[0]}"

    elif command == IrcCommandName.QUIT and len(parts) == 1:
        return f"- {name} quit ({parts[0]})"

    elif command == IrcCommandName.QUIT:
        return f"- {name} quit"

    elif command in IrcNumeric:
        return format_numeric(IrcNumeric(command), parts)

    return message.encode().removesuffix("\r\n")


def joined_channel(message: IrcMessage, nick: str) -> str | None:
    parts = message.parameters.values
    if message.command.command != IrcCommandName.JOIN or len(parts) < 1:
        return None

    if message.source is None or message.source.nick != nick:
        return None

    return parts[0]


def input_to_message(line: str, channel: str | None) -> IrcMessage | None:
    words = line.split(" ")

    if words[0] == "/join" and len(words) == 2 and words[1] != "":
        return make_message(IrcCommandName.JOIN, [words[1]])

    elif line == "/quit":
        return make_message(IrcCommandName.QUIT, [QUIT_REASON])

    elif line.startswith("/") or line == "" or channel is None:
        return None

    return make_message(IrcCommandName.PRIVMSG, [channel, line])


async def receive(connection: Connection) -> IrcMessage | None:
    message = await connection.receive_message()
    if message is not None and message.command.command != IrcCommandName.PING:
        print(format_message(message))
    return message


async def answer_ping(connection: Connection, ping: IrcMessage) -> None:
    pong = IrcMessage(
        command=IrcCommand(IrcCommandName.PONG), parameters=ping.parameters
    )
    await connection.send_message(pong)


async def register(connection: Connection, config: IrcConfig) -> str:
    # The recommended order of commands during registration is as follows:
    # CAP LS 302
    # PASS
    # NICK and USER
    # Capability Negotiation
    # SASL (if negotiated)
    # CAP END
    nick = config.nick
    await connection.send_message(make_message(IrcCommandName.CAP, ["LS", "302"]))
    await connection.send_message(make_message(IrcCommandName.NICK, [nick]))
    await connection.send_message(
        make_message(IrcCommandName.USER, [nick, "0", "*", config.realname])
    )

    while True:
        message = await receive(connection)
        if message is None:
            raise ConnectionError("server closed the connection during registration")

        command = message.command.command
        parts = message.parameters.values

        if command == IrcCommandName.PING:
            await answer_ping(connection, message)

        elif command == IrcCommandName.CAP and len(parts) == 3 and parts[1] == "LS":
            await connection.send_message(make_message(IrcCommandName.CAP, ["END"]))

        elif command == IrcNumeric.ERR_NICKNAMEINUSE:
            nick = nick + "_"
            await connection.send_message(make_message(IrcCommandName.NICK, [nick]))

        elif command == IrcNumeric.RPL_WELCOME:
            return nick


async def stay_connected(connection: Connection, state: ChatState) -> None:
    while True:
        message = await receive(connection)
        if message is None:
            return

        if message.command.command == IrcCommandName.PING:
            await answer_ping(connection, message)

        channel = joined_channel(message, state.nick)
        if channel is not None:
            state.channel = channel


async def open_keyboard() -> tuple[asyncio.StreamReader, asyncio.ReadTransport]:
    keyboard = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    transport, _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(keyboard), sys.stdin
    )
    return keyboard, transport


async def read_keyboard(connection: Connection, state: ChatState) -> None:
    keyboard, transport = await open_keyboard()
    try:
        await send_typed_lines(connection, state, keyboard)
    finally:
        transport.close()


async def send_typed_lines(
    connection: Connection, state: ChatState, keyboard: asyncio.StreamReader
) -> None:
    while True:
        data = await keyboard.readline()
        if not data:
            await connection.send_message(
                make_message(IrcCommandName.QUIT, [QUIT_REASON])
            )
            return

        line = decode_line(data).strip()
        try:
            message = input_to_message(line, state.channel)
        except ValueError as exc:
            print(exc)
            continue

        if message is None:
            print(HELP)
            continue

        await connection.send_message(message)

        command = message.command.command
        if command == IrcCommandName.PRIVMSG:
            print(f"{state.channel} [{state.nick}] {line}")

        elif command == IrcCommandName.QUIT:
            return


async def chat(connection: Connection, nick: str) -> None:
    state = ChatState(nick=nick)
    keyboard_task = asyncio.create_task(read_keyboard(connection, state))
    try:
        await stay_connected(connection, state)
    finally:
        _ = keyboard_task.cancel()


async def disconnect(connection: Connection) -> None:
    await connection.send_message(make_message(IrcCommandName.QUIT, [QUIT_REASON]))
    while await receive(connection) is not None:
        pass


async def run(config: IrcConfig) -> None:
    connection = await Connection.open(config.server, config.port)
    try:
        nick = await register(connection, config)
        print(f"Registered as {nick}. {HELP}")
        await chat(connection, nick)
    except asyncio.CancelledError:
        await disconnect(connection)
    await connection.close()


def main() -> None:
    config = IrcConfig()
    type_hints = get_type_hints(IrcConfig)

    for f in fields(config):
        raw = input(f"{f.name.title()} [{f.default}]: ").strip()
        if not raw:
            continue

        target_type = type_hints.get(f.name)
        value = target_type(raw) if callable(target_type) else raw
        setattr(config, f.name, value)

    try:
        asyncio.run(run(config))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"Connection failed: {exc}")
    finally:
        if not sys.stdin.closed:
            os.set_blocking(sys.stdin.fileno(), True)
    print("Disconnected")
