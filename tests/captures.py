"""Reading the real server sessions in tests/data/captures/.

Each file is one session recorded by scripts/capture.py: every line exactly
as it went over the wire, after `>> ` (we sent it) or `<< ` (we received it).
"""

from pathlib import Path

from salty_irc_client.message import IrcMessage
from salty_irc_client.net import decode_line

CAPTURES = Path(__file__).parent / "data" / "captures"
CAPTURE_FILES = sorted(CAPTURES.glob("*.log"))
CAPTURE_NAMES = [path.stem for path in CAPTURE_FILES]
RECEIVED = b"<< "
SENT = b">> "
CHANNEL = "#saltytaro-test"


def captured_data(path: Path, prefix: bytes) -> list[bytes]:
    lines: list[bytes] = []
    for data in path.read_bytes().split(b"\r\n"):
        if data.startswith(prefix):
            lines.append(data.removeprefix(prefix))
    return lines


def captured_lines(path: Path, prefix: bytes) -> list[str]:
    return [decode_line(data) for data in captured_data(path, prefix)]


def received_messages(path: Path) -> list[tuple[str, IrcMessage]]:
    messages: list[tuple[str, IrcMessage]] = []
    for line in captured_lines(path, RECEIVED):
        messages.append((line, IrcMessage.decode(line + "\r\n")))
    return messages
