from dataclasses import dataclass, fields
from typing import get_type_hints

from salty_irc_client.command_ids import IrcCommandId
from salty_irc_client.message import (
    IrcCommand,
    IrcMessage,
    IrcParameter,
    IrcParameters,
    IrcTag,
    IrcTagKey,
    IrcTags,
)


@dataclass
class IrcConfig:
    server: str = "testnet.ergo.chat"
    port: int = 6697
    nick: str = "SaltyTaro"


# def register(config: IrcConfig):
#     # The recommended order of commands during registration is as follows:
#     # CAP LS 302
#     # PASS
#     # NICK and USER
#     # Capability Negotiation
#     # SASL (if negotiated)
#     # CAP END
#     raise NotImplementedError()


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

    msg = IrcMessage(
        command=IrcCommand(IrcCommandId.CAP),
        parameters=IrcParameters(
            (
                IrcParameter("*"),
                IrcParameter("LS"),
                IrcParameter("multi-prefix sasl"),
            )
        ),
        tags=IrcTags(
            (IrcTag(IrcTagKey("id"), "123AB; poop; hehe"), IrcTag(IrcTagKey("url"), ""))
        ),
    )

    print(msg)
