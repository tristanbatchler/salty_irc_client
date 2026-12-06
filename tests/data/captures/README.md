# Real IRC sessions

Each `.log` file is one session recorded by `scripts/capture.py` on 6 December 2026:
every line exactly as it went over the wire, after `>> ` (sent) or `<< ` (received).
`-plain` sessions used no IRCv3 capabilities; `-caps` sessions asked for them.

| Network | Server | Software |
|---|---|---|
| 2600net | irc.2600.net | hybrid-8.2 |
| DALnet | irc.dal.net | bahamut-2.2 |
| EFnet | irc.efnet.org | ircd-ratbox-3 |
| Ergo testnet | testnet.ergo.chat | ergo-2.19 |
| EsperNet | irc.esper.net | charybdis-3.5 |
| GIMPnet | irc.gimp.org | UnrealIRCd-5.2 |
| hackint | irc.hackint.org | solanum |
| InspIRCd testnet | testnet.inspircd.org | InspIRCd-5 |
| IRCnet | open.ircnet.net | ircd 2.12 |
| Libera.Chat | irc.libera.chat | solanum |
| OFTC | irc.oftc.net | hybrid-7.2 + oftc |
| Rizon | irc.rizon.net | plexus-4 |
| tilde.chat | irc.tilde.chat | InspIRCd-3 |
| UnrealIRCd | irc.unrealircd.org | UnrealIRCd-6.2 |

The client's public address was replaced with `203.0.113.9`, an address reserved
for documentation (RFC 5737). The sessions only talk in `#saltytaro-test` and to
our own nick, so no one else's messages are recorded.
