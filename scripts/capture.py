"""Record what real IRC servers send, as test data for tests/data/captures/.

Usage:
    uv run python scripts/capture.py NAME SERVER [--caps] [--insecure] [--pace SECONDS]
                                     [--hide TEXT ...]

Connects with TLS on port 6697, registers, sends the probes below one at a
time, then quits. Every line is written to tests/data/captures/NAME.log
exactly as it was sent or received, after `>> ` (sent) or `<< ` (received).

--pace is the wait between probes (default 1.5 seconds); IRCnet disconnects
for "Excess Flood" unless it's about 4.

--insecure skips the TLS certificate check, for older networks whose
certificates don't verify. Only use it here: nothing secret is sent.

Probes only talk in a new channel of our own or to our own nick, so no one
else sees them. Each --hide TEXT (e.g. your public IP address or hostname) is
replaced before anything is written; the file is never written if one is
still in it.
"""

import argparse
import asyncio
import ssl
import time
from pathlib import Path

PORT = 6697
CAPTURES = Path(__file__).parent.parent / "tests" / "data" / "captures"
HIDDEN = b"203.0.113.9"
SECONDS_TO_WAIT_AT_END = 5

WANTED_CAPS = [
    "account-notify",
    "account-tag",
    "away-notify",
    "batch",
    "cap-notify",
    "chghost",
    "echo-message",
    "extended-join",
    "invite-notify",
    "labeled-response",
    "message-tags",
    "multi-prefix",
    "server-time",
    "setname",
    "userhost-in-names",
]

PROBES = [
    "VERSION",
    "TIME",
    "ADMIN",
    "LUSERS",
    "LINKS",
    "HELP",
    "WHOIS {nick}",
    "WHOIS {nick} {nick}",
    "WHOIS NickServ",
    "WHOIS saltytaro-nobody",
    "WHOWAS saltytaro-nobody",
    "WHO {nick}",
    "USERHOST {nick}",
    "ISON {nick} NickServ saltytaro-nobody",
    "MODE {nick}",
    "AWAY :back soon",
    "AWAY",
    "JOIN {channel}",
    "MODE {channel}",
    "MODE {channel} +b",
    "TOPIC {channel} :Testing a home-made IRC client",
    "TOPIC {channel}",
    "NAMES {channel}",
    "WHO {channel}",
    "LIST {channel}",
    "PRIVMSG {channel} :hello from a home-made client ✓ café \U0001f9c2",
    "PRIVMSG {channel} :\x01ACTION waves\x01",
    "NOTICE {channel} :a notice to the channel",
    "PRIVMSG {channel} :" + "long line " * 60,
    "@+typing=active TAGMSG {channel}",
    "PRIVMSG {nick} :talking to myself",
    "NOTICE {nick} :a notice to myself",
    "PRIVMSG {nick} :\x01VERSION\x01",
    "PART {channel} :done testing",
    "JOIN",
    "JOIN saltytaro-test",
    "PART #saltytaro-nowhere",
    "TOPIC #saltytaro-nowhere",
    "PRIVMSG saltytaro-nobody :hi",
    "PRIVMSG",
    "PRIVMSG {nick}",
    "NICK",
    "NICK #bad",
    "NICK NickServ",
    "MODE NickServ",
    "SALTYTARO",
    "USER {nick} 0 * :again",
    "CAP LIST",
    "PING :salty-1234",
]


class Capture:
    def __init__(self, hide: list[str]) -> None:
        self.lines: list[bytes] = []
        self.hide: list[bytes] = [text.encode() for text in hide]
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    async def open(self, server: str, insecure: bool) -> None:
        context = ssl.create_default_context()
        if insecure:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE

        self.reader, self.writer = await asyncio.open_connection(
            server, PORT, ssl=context
        )

    async def send(self, line: str) -> None:
        assert self.writer is not None
        data = line.encode() + b"\r\n"
        self.lines.append(b">> " + data)
        self.writer.write(data)
        await self.writer.drain()

    async def receive(self, timeout: float) -> list[bytes] | None:
        assert self.reader is not None
        try:
            data = await asyncio.wait_for(self.reader.readline(), timeout)
        except TimeoutError:
            return []

        if not data:
            return None

        self.lines.append(b"<< " + data)
        if data.startswith(b"PING "):
            await self.send(
                "PONG " + data.decode("latin-1").removeprefix("PING ").strip()
            )
        words = data.rstrip(b"\r\n").split(b" ")
        if words[0].startswith(b"@"):
            words = words[1:]
        return words

    def save(self, name: str) -> None:
        text = b"".join(self.lines)
        for secret in self.hide:
            text = text.replace(secret, HIDDEN)

        for secret in self.hide:
            assert secret not in text

        CAPTURES.mkdir(parents=True, exist_ok=True)
        _ = (CAPTURES / f"{name}.log").write_bytes(text)


async def register(capture: Capture, nick: str, caps: bool) -> str:
    await capture.send("CAP LS 302")
    await capture.send(f"NICK {nick}")
    await capture.send(f"USER {nick} 0 * :Salty IRC Client")

    offered: list[str] = []
    while True:
        words = await capture.receive(60)
        if words is None:
            raise ConnectionError("server closed the connection during registration")

        if len(words) < 2:
            continue

        command = words[1]
        if command == b"CAP" and len(words) >= 4 and words[3] == b"LS":
            for word in words[4:]:
                name = word.decode().removeprefix(":").split("=", maxsplit=1)[0]
                offered.append(name)

            if words[4] == b"*":
                continue

            wanted = [cap for cap in WANTED_CAPS if cap in offered]
            if caps and len(wanted) > 0:
                await capture.send("CAP REQ :" + " ".join(wanted))
            else:
                await capture.send("CAP END")

        elif command == b"CAP" and len(words) >= 4 and words[3] in (b"ACK", b"NAK"):
            await capture.send("CAP END")

        elif command == b"433":
            nick = nick + "_"
            await capture.send(f"NICK {nick}")

        elif command == b"001":
            return nick


async def wait_quietly(capture: Capture, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if await capture.receive(end - time.monotonic()) is None:
            return False
    return True


async def run(
    name: str, server: str, caps: bool, insecure: bool, pace: float, hide: list[str]
) -> None:
    capture = Capture(hide)
    await capture.open(server, insecure)
    try:
        nick = await register(capture, "SaltyTaro", caps)
        channel = "#saltytaro-test"
        connected = await wait_quietly(capture, SECONDS_TO_WAIT_AT_END)
        for probe in PROBES:
            if not connected:
                break
            await capture.send(probe.format(nick=nick, channel=channel))
            connected = await wait_quietly(capture, pace)

        if connected:
            await capture.send("QUIT :Goodbye")
            _ = await wait_quietly(capture, SECONDS_TO_WAIT_AT_END)
    finally:
        capture.save(name)


class Arguments(argparse.Namespace):
    name: str = ""
    server: str = ""
    caps: bool = False
    insecure: bool = False
    pace: float = 1.5
    hide: list[str] | None = None


def main() -> None:
    parser = argparse.ArgumentParser(description="Record what an IRC server sends.")
    _ = parser.add_argument("name")
    _ = parser.add_argument("server")
    _ = parser.add_argument("--caps", action="store_true")
    _ = parser.add_argument("--insecure", action="store_true")
    _ = parser.add_argument("--pace", type=float, default=1.5)
    _ = parser.add_argument("--hide", action="append", default=[])
    args = parser.parse_args(namespace=Arguments())
    asyncio.run(
        run(
            args.name, args.server, args.caps, args.insecure, args.pace, args.hide or []
        )
    )


if __name__ == "__main__":
    main()
