import asyncio
import logging
from dataclasses import dataclass
from typing import Self

from salty_irc_client.message import IrcMessage

log = logging.getLogger("salty_irc_client.net")

CONNECT_TIMEOUT_SECONDS = 10


def decode_line(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


@dataclass(frozen=True)
class Connection:
    server: str
    port: int
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter

    @classmethod
    async def open(cls, server: str, port: int) -> Self:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(server, port, ssl=True), CONNECT_TIMEOUT_SECONDS
        )
        return cls(server=server, port=port, reader=reader, writer=writer)

    async def send_message(self, message: IrcMessage) -> None:
        self.writer.write(message.encode().encode("utf-8"))
        await self.writer.drain()

    async def receive_message(self) -> IrcMessage | None:
        while True:
            data = await self.reader.readline()
            if not data:
                return None

            line = decode_line(data)
            if line == "\r\n":
                continue

            try:
                return IrcMessage.decode(line)
            except ValueError as exc:
                log.warning(
                    "skipping malformed line %s: %s", line.removesuffix("\r\n"), exc
                )

    async def close(self) -> None:
        self.writer.close()
        await self.writer.wait_closed()
