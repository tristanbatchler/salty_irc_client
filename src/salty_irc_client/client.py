import asyncio
import os
import sys
from dataclasses import dataclass, fields
from typing import get_type_hints

from salty_irc_client.command_ids import IrcCommandId
from salty_irc_client.message import (
    IrcCommand,
    IrcMessage,
    IrcParameter,
    IrcParameters,
)
from salty_irc_client.net import Connection

RPL_WELCOME = "001"
ERR_NICKNAMEINUSE = "433"

QUIT_REASON = "Goodbye"
HELP = "Commands: /join #channel, /quit. Join a channel before sending messages."


@dataclass
class IrcConfig:
    server: str = "testnet.ergo.chat"
    port: int = 6697
    nick: str = "SaltyTaro"
    realname: str = "Salty IRC Client"


def make_message(command: IrcCommandId, params: list[str]) -> IrcMessage:
    return IrcMessage(
        command=IrcCommand(command),
        parameters=IrcParameters(tuple(IrcParameter(param) for param in params)),
    )


def format_message(message: IrcMessage) -> str:
    command = message.command.command
    parts = [param.identifier for param in message.parameters.parameters]

    name = ""
    if message.source is not None and message.source.nick is not None:
        name = message.source.nick
    elif message.source is not None and message.source.server is not None:
        name = message.source.server

    if command == IrcCommandId.PRIVMSG and len(parts) == 2:
        return f"{parts[0]} [{name}] {parts[1]}"

    elif command == IrcCommandId.NOTICE and len(parts) == 2:
        return f"* {parts[0]} [{name}] {parts[1]}"

    elif command == IrcCommandId.JOIN and len(parts) >= 1:
        return f"+ {name} joined {parts[0]}"

    elif command == IrcCommandId.PART and len(parts) >= 1:
        return f"- {name} left {parts[0]}"

    elif command == IrcCommandId.QUIT and len(parts) == 1:
        return f"- {name} quit ({parts[0]})"

    elif command == IrcCommandId.QUIT:
        return f"- {name} quit"

    return message.encode().removesuffix("\r\n")


def input_to_message(line: str, channel: str | None) -> IrcMessage | None:
    words = line.split(" ")

    if words[0] == "/join" and len(words) == 2 and words[1] != "":
        return make_message(IrcCommandId.JOIN, [words[1]])

    elif line == "/quit":
        return make_message(IrcCommandId.QUIT, [QUIT_REASON])

    elif line.startswith("/") or line == "" or channel is None:
        return None

    return make_message(IrcCommandId.PRIVMSG, [channel, line])


async def receive(connection: Connection) -> IrcMessage | None:
    message = await connection.receive_message()
    if message is not None and message.command.command != IrcCommandId.PING:
        print(format_message(message))
    return message


async def answer_ping(connection: Connection, ping: IrcMessage) -> None:
    pong = IrcMessage(command=IrcCommand(IrcCommandId.PONG), parameters=ping.parameters)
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
    await connection.send_message(make_message(IrcCommandId.CAP, ["LS", "302"]))
    await connection.send_message(make_message(IrcCommandId.NICK, [nick]))
    await connection.send_message(
        make_message(IrcCommandId.USER, [nick, "0", "*", config.realname])
    )

    while True:
        message = await receive(connection)
        if message is None:
            raise ConnectionError("server closed the connection during registration")

        command = message.command.command
        parts = [param.identifier for param in message.parameters.parameters]

        if command == IrcCommandId.PING:
            await answer_ping(connection, message)

        elif command == IrcCommandId.CAP and len(parts) == 3 and parts[1] == "LS":
            await connection.send_message(make_message(IrcCommandId.CAP, ["END"]))

        elif command == ERR_NICKNAMEINUSE:
            nick = nick + "_"
            await connection.send_message(make_message(IrcCommandId.NICK, [nick]))

        elif command == RPL_WELCOME:
            return nick


async def stay_connected(connection: Connection) -> None:
    while True:
        message = await receive(connection)
        if message is None:
            return

        if message.command.command == IrcCommandId.PING:
            await answer_ping(connection, message)


async def open_keyboard() -> asyncio.StreamReader:
    keyboard = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(keyboard), sys.stdin
    )
    return keyboard


async def read_keyboard(connection: Connection, nick: str) -> None:
    keyboard = await open_keyboard()
    channel: str | None = None

    while True:
        data = await keyboard.readline()
        if not data:
            await connection.send_message(
                make_message(IrcCommandId.QUIT, [QUIT_REASON])
            )
            return

        line = data.decode("utf-8").strip()
        try:
            message = input_to_message(line, channel)
        except ValueError as exc:
            print(exc)
            continue

        if message is None:
            print(HELP)
            continue

        await connection.send_message(message)

        command = message.command.command
        if command == IrcCommandId.JOIN:
            channel = message.parameters.parameters[0].identifier

        elif command == IrcCommandId.PRIVMSG:
            print(f"{channel} [{nick}] {line}")

        elif command == IrcCommandId.QUIT:
            return


async def chat(connection: Connection, nick: str) -> None:
    keyboard_task = asyncio.create_task(read_keyboard(connection, nick))
    try:
        await stay_connected(connection)
    finally:
        _ = keyboard_task.cancel()


async def disconnect(connection: Connection) -> None:
    await connection.send_message(make_message(IrcCommandId.QUIT, [QUIT_REASON]))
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
    finally:
        if not sys.stdin.closed:
            os.set_blocking(sys.stdin.fileno(), True)
    print("Disconnected")
