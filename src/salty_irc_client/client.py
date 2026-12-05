import asyncio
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


async def send(connection: Connection, message: IrcMessage) -> None:
    print("<<", message, end="")
    await connection.send_message(message)


async def receive(connection: Connection) -> IrcMessage | None:
    message = await connection.receive_message()
    if message is not None:
        print(">>", message, end="")
    return message


async def answer_ping(connection: Connection, ping: IrcMessage) -> None:
    pong = IrcMessage(command=IrcCommand(IrcCommandId.PONG), parameters=ping.parameters)
    await send(connection, pong)


async def register(connection: Connection, config: IrcConfig) -> str:
    # The recommended order of commands during registration is as follows:
    # CAP LS 302
    # PASS
    # NICK and USER
    # Capability Negotiation
    # SASL (if negotiated)
    # CAP END
    nick = config.nick
    await send(connection, make_message(IrcCommandId.CAP, ["LS", "302"]))
    await send(connection, make_message(IrcCommandId.NICK, [nick]))
    await send(
        connection, make_message(IrcCommandId.USER, [nick, "0", "*", config.realname])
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
            await send(connection, make_message(IrcCommandId.CAP, ["END"]))

        elif command == ERR_NICKNAMEINUSE:
            nick = nick + "_"
            await send(connection, make_message(IrcCommandId.NICK, [nick]))

        elif command == RPL_WELCOME:
            return nick


async def stay_connected(connection: Connection) -> None:
    while True:
        message = await receive(connection)
        if message is None:
            return

        if message.command.command == IrcCommandId.PING:
            await answer_ping(connection, message)


async def disconnect(connection: Connection) -> None:
    await send(connection, make_message(IrcCommandId.QUIT, ["Goodbye"]))
    while await receive(connection) is not None:
        pass


async def run(config: IrcConfig) -> None:
    connection = await Connection.open(config.server, config.port)
    try:
        nick = await register(connection, config)
        print(f"Registered as {nick}")
        await stay_connected(connection)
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
    print("Disconnected")
