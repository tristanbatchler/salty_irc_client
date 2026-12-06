# Project Summary

## pyproject.toml
```toml
[project]
name = "salty-irc-client"
version = "0.1.0"
description = "Add your description here"
readme = "README.md"
authors = [
    { name = "Tristan Batchler", email = "info@tbat.me" }
]
requires-python = ">=3.12"
dependencies = []

[project.scripts]
salty-irc-client = "salty_irc_client:main"

[build-system]
requires = ["uv_build>=0.13.12,<0.14.0"]
build-backend = "uv_build"

[dependency-groups]
dev = [
    "basedpyright>=1.40.2",
    "irc-parser-tests>=0.0.4",
    "pytest>=9.2.0",
    "ruff>=0.17.6",
    "types-pyyaml>=6.0.12.20261122",
]

[tool.basedpyright]
typeCheckingMode = "all"

[tool.pytest.ini_options]
# A warning is a failure, as in the other checkers.
filterwarnings = ["error"]
```

## src/salty_irc_client/client.py
```python
import asyncio
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, fields
from typing import get_type_hints

from salty_irc_client.command_ids import IrcCommandName, IrcNumeric
from salty_irc_client.message import (
    IrcCommand,
    IrcMessage,
    IrcParameters,
)
from salty_irc_client.net import Connection

QUIT_REASON = "Goodbye"
HELP = "Commands: /join #channel, /quit. Join a channel before sending messages."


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


def format_message(message: IrcMessage) -> str:
    command = message.command.command
    parts = message.parameters.values

    name = ""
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


async def open_keyboard() -> asyncio.StreamReader:
    keyboard = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(keyboard), sys.stdin
    )
    return keyboard


async def read_keyboard(connection: Connection, state: ChatState) -> None:
    keyboard = await open_keyboard()

    while True:
        data = await keyboard.readline()
        if not data:
            await connection.send_message(
                make_message(IrcCommandName.QUIT, [QUIT_REASON])
            )
            return

        line = data.decode("utf-8").strip()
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
    finally:
        if not sys.stdin.closed:
            os.set_blocking(sys.stdin.fileno(), True)
    print("Disconnected")
```

## src/salty_irc_client/command_ids.py
```python
from enum import StrEnum


class IrcCommandName(StrEnum):
    CAP = "CAP"
    """The CAP command is used for capability negotiation between a server and a client."""

    AUTHENTICATE = "AUTHENTICATE"
    """The AUTHENTICATE command is used for SASL authentication between a server and a client. The client must support and successfully negotiate the "sasl" client capability (as listed below in the SASL specifications) before using this command."""

    PASS = "PASS"
    """The PASS command is used to set a ‘connection password’. If set, the password must be set before any attempt to register the connection is made. This requires that clients send a PASS command before sending the NICK / USER combination."""

    NICK = "NICK"
    """The NICK command is used to give the client a nickname or change the previous one."""

    USER = "USER"
    """The USER command is used at the beginning of a connection to specify the username and realname of a new user."""

    PING = "PING"
    """The PING command is sent by either clients or servers to check the other side of the connection is still connected and/or to check for connection latency, at the application layer."""

    PONG = "PONG"
    """The PONG command is used as a reply to PING commands, by both clients and servers. The <token> should be the same as the one in the PING message that triggered this PONG."""

    OPER = "OPER"
    """The OPER command is used by a normal user to obtain IRC operator privileges. Both parameters are required for the command to be successful."""

    QUIT = "QUIT"
    """The QUIT command is used to terminate a client’s connection to the server. The server acknowledges this by replying with an ERROR message and closing the connection to the client."""

    ERROR = "ERROR"
    """This message is sent from a server to a client to report a fatal error, before terminating the client’s connection."""

    JOIN = "JOIN"
    """The JOIN command indicates that the client wants to join the given channel(s), each channel using the given key for it. The server receiving the command checks whether or not the client can join the given channel, and processes the request. Servers MUST process the parameters of this command as lists on incoming commands from clients, with the first <key> being used for the first <channel>, the second <key> being used for the second <channel>, etc."""

    PART = "PART"
    """The PART command removes the client from the given channel(s). On sending a successful PART command, the user will receive a PART message from the server for each channel they have been removed from. <reason> is the reason that the client has left the channel(s)."""

    TOPIC = "TOPIC"
    """The TOPIC command is used to change or view the topic of the given channel. If <topic> is not given, either RPL_TOPIC or RPL_NOTOPIC is returned specifying the current channel topic or lack of one. If <topic> is an empty string, the topic for the channel will be cleared."""

    NAMES = "NAMES"
    """The NAMES command is used to view the nicknames joined to a channel and their channel membership prefixes. The param of this command is a list of channel names, delimited by a comma (",", 0x2C) character."""

    LIST = "LIST"
    """The LIST command is used to get a list of channels along with some information about each channel. Both parameters to this command are optional as they have different syntaxes."""

    INVITE = "INVITE"
    """The INVITE command is used to invite a user to a channel. The parameter <nickname> is the nickname of the person to be invited to the target channel <channel>."""

    KICK = "KICK"
    """The KICK command can be used to request the forced removal of a user from a channel. It causes the <user> to be removed from the <channel> by force."""

    MOTD = "MOTD"
    """The MOTD command is used to get the “Message of the Day” of the given server. If <target> is not given, the MOTD of the server the client is connected to should be returned."""

    VERSION = "VERSION"
    """The VERSION command is used to query the version of the software and the RPL_ISUPPORT parameters of the given server. If <target> is not given, the information for the server the client is connected to should be returned."""

    ADMIN = "ADMIN"
    """The ADMIN command is used to find the name of the administrator of the given server. If <target> is not given, the information for the server the client is connected to should be returned."""

    CONNECT = "CONNECT"
    """The CONNECT command forces a server to try to establish a new connection to another server. CONNECT is a privileged command and is available only to IRC Operators. If a remote server is given, the connection is attempted by that remote server to <target server> using <port>."""

    LUSERS = "LUSERS"
    """Returns statistics about local and global users, as numeric replies."""

    TIME = "TIME"
    """The TIME command is used to query local time from the specified server. If the server parameter is not given, the server handling the command must reply to the query."""

    STATS = "STATS"
    """The STATS command is used to query statistics of a certain server. The specific queries supported by this command depend on the server that replies, although the server must be able to supply information as described by the queries below (or similar)."""

    HELP = "HELP"
    """The HELP command is used to return documentation about the IRC server and the IRC commands it implements."""

    INFO = "INFO"
    """The INFO command is used to return information which describes the server. This information usually includes the software name/version and its authors. Some other info that may be returned includes the patch level and compile date of the server, the copyright on the server software, and whatever miscellaneous information the server authors consider relevant."""

    MODE = "MODE"
    """The MODE command is used to set or remove options (or modes) from a given target."""

    PRIVMSG = "PRIVMSG"
    """The PRIVMSG command is used to send private messages between users, as well as to send messages to channels. <target> is the nickname of a client or the name of a channel."""

    NOTICE = "NOTICE"
    """The NOTICE command is used to send notices between users, as well as to send notices to channels. <target> is interpreted the same way as it is for the PRIVMSG command."""

    WHO = "WHO"
    """This command is used to query a list of users who match the provided mask. The server will answer this command with zero, one or more RPL_WHOREPLY, and end the list with RPL_ENDOFWHO."""

    WHOIS = "WHOIS"
    """This command is used to query information about a particular user. The server SHOULD answer this command with numeric messages with information about the nick."""

    WHOWAS = "WHOWAS"
    """Whowas asks for information about a nickname which no longer exists. This may either be due to a nickname change or the user leaving IRC. In response to this query, the server searches through its nickname history, looking for any nicks which are lexically the same (no wild card matching here). The history is searched backward, returning the most recent entry first. If there are multiple entries, up to <count> replies will be returned (or all of them if no <count> parameter is given)."""

    KILL = "KILL"
    """The KILL command is used to close the connection between a given client and the server they are connected to. KILL is a privileged command and is available only to IRC Operators. <nickname> represents the user to be ‘killed’, and <comment> is shown to all users and to the user themselves upon being killed."""

    REHASH = "REHASH"
    """The REHASH command is an administrative command which can be used by an operator to force the local server to re-read and process its configuration file. This may include other data, such as modules or TLS certificates."""

    RESTART = "RESTART"
    """An operator can use the restart command to force the server to restart itself. This message is optional since it may be viewed as a risk to allow arbitrary people to connect to a server as an operator and execute this command, causing (at least) a disruption to service."""

    SQUIT = "SQUIT"
    """The SQUIT command disconnects a server from the network. SQUIT is a privileged command and is only available to IRC Operators. <comment> is the reason why the server link is being disconnected."""

    AWAY = "AWAY"
    """The AWAY command lets clients indicate that their user is away. If this command is sent with a nonempty parameter (the ‘away message’) then the user is set to be away. If this command is sent with no parameters, or with the empty string as the parameter, the user is no longer away."""

    LINKS = "LINKS"
    """With LINKS, a user can list all servers which are known by the server answering the query, usually including the server itself."""

    USERHOST = "USERHOST"
    """The USERHOST command is used to return information about users with the given nicknames. The USERHOST command takes up to five nicknames, each a separate parameters. The nicknames are returned in RPL_USERHOST (302) numerics."""

    WALLOPS = "WALLOPS"
    """The WALLOPS command is used to send a message to all currently connected users who have set the ‘w’ user mode for themselves. The <text> SHOULD be non-empty."""


class IrcNumeric(StrEnum):
    RPL_WELCOME = "001"
    """`"<client> :Welcome to the <networkname> Network, <nick>[!<user>@<host>]"`

    The first message sent after client registration, this message introduces the client to the network. The text used in the last param of this message varies wildly."""

    RPL_YOURHOST = "002"
    """`"<client> :Your host is <servername>, running version <version>"`

    Part of the post-registration greeting, this numeric returns the name and software/version of the server the client is currently connected to. The text used in the last param of this message varies wildly."""

    RPL_CREATED = "003"
    """`"<client> :This server was created <datetime>"`

    Part of the post-registration greeting, this numeric returns a human-readable date/time that the server was started or created. The text used in the last param of this message varies wildly."""

    RPL_MYINFO = "004"
    """`"<client> <servername> <version> <available user modes>
  <available channel modes> [<channel modes with a parameter>]"`

    Part of the post-registration greeting. Clients SHOULD discover available features using RPL_ISUPPORT tokens rather than the mode letters listed in this reply."""

    RPL_ISUPPORT = "005"
    """`"<client> <1-13 tokens> :are supported by this server"`

    The ABNF representation for an RPL_ISUPPORT token is:"""

    RPL_BOUNCE = "010"
    """`"<client> <hostname> <port> :<info>"`

    Sent to the client to redirect it to another server. The <info> text varies between server software and reasons for the redirection."""

    RPL_STATSCOMMANDS = "212"
    """`"<client> <command> <count> [<byte count> <remote count>]"`

    Sent as a reply to the STATS command, when a client requests statistics on command usage."""

    RPL_ENDOFSTATS = "219"
    """`"<client> <stats letter> :End of /STATS report"`

    Indicates the end of a STATS response."""

    RPL_UMODEIS = "221"
    """`"<client> <user modes>"`

    Sent to a client to inform that client of their currently-set user modes."""

    RPL_STATSUPTIME = "242"
    """`"<client> :Server Up <days> days <hours>:<minutes>:<seconds>"`

    Sent as a reply to the STATS command, when a client requests the server uptime. The text used in the last param of this message may vary."""

    RPL_LUSERCLIENT = "251"
    """`"<client> :There are <u> users and <i> invisible on <s> servers"`

    Sent as a reply to the LUSERS command. <u>, <i>, and <s> are non-negative integers, and represent the number of total users, invisible users, and other servers connected to this server."""

    RPL_LUSEROP = "252"
    """`"<client> <ops> :operator(s) online"`

    Sent as a reply to the LUSERS command. <ops> is a positive integer and represents the number of IRC operators connected to this server. The text used in the last param of this message may vary."""

    RPL_LUSERUNKNOWN = "253"
    """`"<client> <connections> :unknown connection(s)"`

    Sent as a reply to the LUSERS command. <connections> is a positive integer and represents the number of connections to this server that are currently in an unknown state. The text used in the last param of this message may vary."""

    RPL_LUSERCHANNELS = "254"
    """`"<client> <channels> :channels formed"`

    Sent as a reply to the LUSERS command. <channels> is a positive integer and represents the number of channels that currently exist on this server. The text used in the last param of this message may vary."""

    RPL_LUSERME = "255"
    """`"<client> :I have <c> clients and <s> servers"`

    Sent as a reply to the LUSERS command. <c> and <s> are non-negative integers and represent the number of clients and other servers connected to this server, respectively."""

    RPL_ADMINME = "256"
    """`"<client> [<server>] :Administrative info"`

    Sent as a reply to an ADMIN command, this numeric establishes the name of the server whose administrative info is being provided. The text used in the last param of this message may vary."""

    RPL_ADMINLOC1 = "257"
    """`"<client> :<info>"`

    Sent as a reply to an ADMIN command, <info> is a string intended to provide information about the location of the server (i.e. city, state and country). The text used in the last param of this message varies wildly."""

    RPL_ADMINLOC2 = "258"
    """`"<client> :<info>"`

    Sent as a reply to an ADMIN command, <info> is a string intended to provide information about whoever runs the server (i.e. details of the institution hosting it). The text used in the last param of this message varies wildly."""

    RPL_ADMINEMAIL = "259"
    """`"<client> :<info>"`

    Sent as a reply to an ADMIN command, <info> MUST contain the email address to contact the administrator(s) of the server. The text used in the last param of this message varies wildly."""

    RPL_TRYAGAIN = "263"
    """`"<client> <command> :Please wait a while and try again."`

    When a server drops a command without processing it, this numeric MUST be sent to inform the client. The text used in the last param of this message varies wildly, and commonly provides the client with more information about why the command could not be processed (i.e., due to rate-limiting)."""

    RPL_LOCALUSERS = "265"
    """`"<client> [<u> <m>] :Current local users <u>, max <m>"`

    Sent as a reply to the LUSERS command. <u> and <m> are non-negative integers and represent the number of clients currently and the maximum number of clients that have been connected directly to this server at one time, respectively."""

    RPL_GLOBALUSERS = "266"
    """`"<client> [<u> <m>] :Current global users <u>, max <m>"`

    Sent as a reply to the LUSERS command. <u> and <m> are non-negative integers. <u> represents the number of clients currently connected to this server, globally (directly and through other server links). <m> represents the maximum number of clients that have been connected to this server at one time, globally."""

    RPL_WHOISCERTFP = "276"
    """`"<client> <nick> :has client certificate fingerprint <fingerprint>"`

    Sent as a reply to the WHOIS command, this numeric shows the SSL/TLS certificate fingerprint used by the client with the nickname <nick>. Clients MUST only be sent this numeric if they are either using the WHOIS command on themselves or they are an operator."""

    RPL_NONE = "300"
    """`Undefined format`

    RPL_NONE is a dummy numeric. It does not have a defined use nor format."""

    RPL_AWAY = "301"
    """`"<client> <nick> :<message>"`

    Indicates that the user with the nickname <nick> is currently away and sends the away message that they set."""

    RPL_USERHOST = "302"
    """`"<client> :[<reply>{ <reply>}]"`

    Sent as a reply to the USERHOST command, this numeric lists nicknames and the information associated with them. The last parameter of this numeric (if there are any results) is a list of <reply> values, delimited by a SPACE character (' ', 0x20)."""

    RPL_UNAWAY = "305"
    """`"<client> :You are no longer marked as being away"`

    Sent as a reply to the AWAY command, this lets the client know that they are no longer set as being away. The text used in the last param of this message may vary."""

    RPL_NOWAWAY = "306"
    """`"<client> :You have been marked as being away"`

    Sent as a reply to the AWAY command, this lets the client know that they are set as being away. The text used in the last param of this message may vary."""

    RPL_WHOISREGNICK = "307"
    """`"<client> <nick> :has identified for this nick"`

    Sent as a reply to the WHOIS command, this numeric indicates that the client with the nickname <nick> was authenticated as the owner of this nick on the network."""

    RPL_WHOISUSER = "311"
    """`"<client> <nick> <username> <host> * :<realname>"`

    Sent as a reply to the WHOIS command, this numeric shows details about the client with the nickname <nick>. <username> and <realname> represent the names set by the USER command (though <username> may be set by the server in other ways). <host> represents the host used for the client in nickmasks (which may or may not be a real hostname or IP address). <host> CANNOT start with a colon (':', 0x3A) as this would get parsed as a trailing parameter – IPv6 addresses such as "::1" are prefixed with a zero ('0', 0x30) to ensure this. The second-last parameter is a literal asterisk character ('*', 0x2A) and does not mean anything."""

    RPL_WHOISSERVER = "312"
    """`"<client> <nick> <server> :<server info>"`

    Sent as a reply to the WHOIS (or WHOWAS) command, this numeric shows which server the client with the nickname <nick> is (or was) connected to. <server> is the name of the server (as used in message prefixes). <server info> is a string containing a description of that server."""

    RPL_WHOISOPERATOR = "313"
    """`"<client> <nick> :is an IRC operator"`

    Sent as a reply to the WHOIS command, this numeric indicates that the client with the nickname <nick> is an operator. This command MAY also indicate what type or level of operator the client is by changing the text in the last parameter of this numeric. The text used in the last param of this message varies wildly, and SHOULD be displayed as-is by IRC clients to their users."""

    RPL_WHOWASUSER = "314"
    """`"<client> <nick> <username> <host> * :<realname>"`

    Sent as a reply to the WHOWAS command, this numeric shows details about one of the last clients that used the nickname <nick>. The purpose of each argument is the same as with the RPL_WHOISUSER (311) numeric."""

    RPL_ENDOFWHO = "315"
    """`"<client> <mask> :End of WHO list"`

    Sent as a reply to the WHO command, this numeric indicates the end of a WHO response for the mask <mask>."""

    RPL_WHOISIDLE = "317"
    """`"<client> <nick> <secs> <signon> :seconds idle, signon time"`

    Sent as a reply to the WHOIS command, this numeric indicates how long the client with the nickname <nick> has been idle. <secs> is the number of seconds since the client has been active. Servers generally denote specific commands (for instance, perhaps JOIN, PRIVMSG, NOTICE, etc) as updating the ‘idle time’, and calculate this off when the idle time was last updated. <signon> is a unix timestamp representing when the user joined the network. The text used in the last param of this message may vary."""

    RPL_ENDOFWHOIS = "318"
    """`"<client> <nick> :End of /WHOIS list"`

    Sent as a reply to the WHOIS command, this numeric indicates the end of a WHOIS response for the client with the nickname <nick>."""

    RPL_WHOISCHANNELS = "319"
    """`"<client> <nick> :[prefix]<channel>{ [prefix]<channel>}`

    Sent as a reply to the WHOIS command, this numeric lists the channels that the client with the nickname <nick> is joined to and their status in these channels. <prefix> is the highest channel membership prefix that the client has in that channel, if the client has one. <channel> is the name of a channel that the client is joined to. The last parameter of this numeric is a list of [prefix]<channel> pairs, delimited by a SPACE character (' ', 0x20). Clients MUST ignore the trailing SPACE character, if any."""

    RPL_WHOISSPECIAL = "320"
    """`"<client> <nick> :blah blah blah"`

    Sent as a reply to the WHOIS command, this numeric is used for extra human-readable information on the client with nickname <nick>. This should only be used for non-essential information that does not need to be machine-readable or understood by client software."""

    RPL_LISTSTART = "321"
    """`"<client> Channel :Users  Name"`

    Sent as a reply to the LIST command, this numeric marks the start of a channel list. As noted in the command description, this numeric MAY be skipped by the server so clients MUST NOT depend on receiving it."""

    RPL_LIST = "322"
    """`"<client> <channel> <client count> :<topic>"`

    Sent as a reply to the LIST command, this numeric sends information about a channel to the client. <channel> is the name of the channel. <client count> is an integer indicating how many clients are joined to that channel. <topic> is the channel’s topic (as set by the TOPIC command)."""

    RPL_LISTEND = "323"
    """`"<client> :End of /LIST"`

    Sent as a reply to the LIST command, this numeric indicates the end of a LIST response."""

    RPL_CHANNELMODEIS = "324"
    """`"<client> <channel> <modestring> <mode arguments>..."`

    Sent to a client to inform them of the currently-set modes of a channel. <channel> is the name of the channel. <modestring> and <mode arguments> are a mode string and the mode arguments (delimited as separate parameters) as defined in the MODE message description."""

    RPL_CREATIONTIME = "329"
    """`"<client> <channel> <creationtime>"`

    Sent to a client to inform them of the creation time of a channel. <channel> is the name of the channel. <creationtime> is a unix timestamp representing when the channel was created on the network."""

    RPL_WHOISACCOUNT = "330"
    """`"<client> <nick> <account> :is logged in as"`

    Sent as a reply to the WHOIS command, this numeric indicates that the client with the nickname <nick> was authenticated as the owner of <account>."""

    RPL_NOTOPIC = "331"
    """`"<client> <channel> :No topic is set"`

    Sent as a reply to the TOPIC command to inform the client that the channel with the name <channel> does not have any topic set."""

    RPL_TOPIC = "332"
    """`"<client> <channel> :<topic>"`

    Sent to a client when joining the <channel> to inform them of the current topic of the channel."""

    RPL_TOPICWHOTIME = "333"
    """`"<client> <channel> <nick> <setat>"`

    Sent to a client to let them know who set the topic (<nick>) and when they set it (<setat> is a unix timestamp). Sent after RPL_TOPIC (332)."""

    RPL_INVITELIST = "336"
    """`"<client> <channel>"`

    Sent to a client as a reply to the INVITE command when used with no parameter, to indicate a channel the client was invited to."""

    RPL_ENDOFINVITELIST = "337"
    """`"<client> :End of /INVITE list"`

    Sent as a reply to the INVITE command when used with no parameter, this numeric indicates the end of invitations a client received."""

    RPL_WHOISACTUALLY = "338"
    """`"<client> <nick> :is actually ..."
  "<client> <nick> <host|ip> :Is actually using host"
  "<client> <nick> <username>@<hostname> <ip> :Is actually using host"`

    Sent as a reply to the WHOIS and WHOWAS commands, this numeric shows details about the client with the nickname <nick>."""

    RPL_INVITING = "341"
    """`"<client> <nick> <channel>"`

    Sent as a reply to the INVITE command to indicate that the attempt was successful and the client with the nickname <nick> has been invited to <channel>."""

    RPL_INVEXLIST = "346"
    """`"<client> <channel> <mask> [<who> <set-ts>]"`

    Sent as a reply to the MODE command, when clients are viewing the current entries on a channel’s invite-exception list. <mask> is the given mask on the invite-exception list."""

    RPL_ENDOFINVEXLIST = "347"
    """`"<client> <channel> :End of Channel Invite Exception List"`

    Sent as a reply to the MODE command, this numeric indicates the end of a channel’s invite-exception list."""

    RPL_EXCEPTLIST = "348"
    """`"<client> <channel> <mask>"`

    Sent as a reply to the MODE command, when clients are viewing the current entries on a channel’s exception list. <mask> is the given mask on the exception list."""

    RPL_ENDOFEXCEPTLIST = "349"
    """`"<client> <channel> :End of channel exception list"`

    Sent as a reply to the MODE command, this numeric indicates the end of a channel’s exception list."""

    RPL_VERSION = "351"
    """`"<client> <version> <server> :<comments>"`

    Sent as a reply to the VERSION command, this numeric indicates information about the desired server. <version> is the name and version of the software being used (including any revision information). <server> is the name of the server. <comments> may contain any further comments or details about the specific version of the server."""

    RPL_WHOREPLY = "352"
    """`"<client> <channel> <username> <host> <server> <nick> <flags> :<hopcount> <realname>"`

    Sent as a reply to the WHO command, this numeric gives information about the client with the nickname <nick>. Refer to RPL_WHOISUSER (311) for the meaning of the fields <username>, <host> and <realname>. <server> is the name of the server the client is connected to. If the WHO command was given a channel as the <mask> parameter, then the same channel MUST be returned in <channel>. Otherwise <channel> is an arbitrary channel the client is joined to or a literal asterisk character ('*', 0x2A) if no channel is returned. <hopcount> is the number of intermediate servers between the client issuing the WHO command and the client <nick>, it might be unreliable so clients SHOULD ignore it."""

    RPL_NAMREPLY = "353"
    """`"<client> <symbol> <channel> :[prefix]<nick>{ [prefix]<nick>}"`

    Sent as a reply to the NAMES command, this numeric lists the clients that are joined to <channel> and their status in that channel."""

    RPL_LINKS = "364"
    """`"<client> <server1> <server2> :<hopcount> <server info>"`

    Sent as a reply to the LINKS command, this numeric specifies servers <server1> and <server2> are linked together. For servers which follow a spanning tree topology, <server2> is the closest to the client."""

    RPL_ENDOFLINKS = "365"
    """`"<client> * :End of /LINKS list"`

    Sent as a reply to the LINKS command, this numeric specifies the end of a list of channel member names."""

    RPL_ENDOFNAMES = "366"
    """`"<client> <channel> :End of /NAMES list"`

    Sent as a reply to the NAMES command, this numeric specifies the end of a list of channel member names."""

    RPL_BANLIST = "367"
    """`"<client> <channel> <mask> [<who> <set-ts>]"`

    Sent as a reply to the MODE command, when clients are viewing the current entries on a channel’s ban list. <mask> is the given mask on the ban list."""

    RPL_ENDOFBANLIST = "368"
    """`"<client> <channel> :End of channel ban list"`

    Sent as a reply to the MODE command, this numeric indicates the end of a channel’s ban list."""

    RPL_ENDOFWHOWAS = "369"
    """`"<client> <nick> :End of WHOWAS"`

    Sent as a reply to the WHOWAS command, this numeric indicates the end of a WHOWAS reponse for the nickname <nick>. This numeric is sent after all other WHOWAS response numerics have been sent to the client."""

    RPL_INFO = "371"
    """`"<client> :<string>"`

    Sent as a reply to the INFO command, this numeric returns human-readable information describing the server: e.g. its version, list of authors and contributors, and any other miscellaneous information which may be considered to be relevant."""

    RPL_MOTD = "372"
    """`"<client> :<line of the motd>"`

    When sending the Message of the Day to the client, servers reply with each line of the MOTD as this numeric. MOTD lines MAY be wrapped to 80 characters by the server."""

    RPL_ENDOFINFO = "374"
    """`"<client> :End of INFO list"`

    Indicates the end of an INFO response."""

    RPL_MOTDSTART = "375"
    """`"<client> :- <server> Message of the day - "`

    Indicates the start of the Message of the Day to the client. The text used in the last param of this message may vary, and SHOULD be displayed as-is by IRC clients to their users."""

    RPL_ENDOFMOTD = "376"
    """`"<client> :End of /MOTD command."`

    Indicates the end of the Message of the Day to the client. The text used in the last param of this message may vary."""

    RPL_WHOISHOST = "378"
    """`"<client> <nick> :is connecting from *@localhost 127.0.0.1"`

    Sent as a reply to the WHOIS command, this numeric shows details about where the client with nickname <nick> is connecting from."""

    RPL_WHOISMODES = "379"
    """`"<client> <nick> :is using modes +ailosw"`

    Sent as a reply to the WHOIS command, this numeric shows the client what user modes the target users has."""

    RPL_YOUREOPER = "381"
    """`"<client> :You are now an IRC operator"`

    Sent to a client which has just successfully issued an OPER command and gained operator status. The text used in the last param of this message varies wildly."""

    RPL_REHASHING = "382"
    """`"<client> <config file> :Rehashing"`

    Sent to an operator which has just successfully issued a REHASH command. The text used in the last param of this message may vary."""

    RPL_TIME = "391"
    """`"<client> <server> [<timestamp> [<TS offset>]] :<human-readable time>"`

    Reply to the TIME command. Typically only contains the human-readable time, but it may include a UNIX timestamp."""

    ERR_UNKNOWNERROR = "400"
    """`"<client> <command>{ <subcommand>} :<info>"`

    Indicates that the given command/subcommand could not be processed. <subcommand> may repeat for more specific subcommands."""

    ERR_NOSUCHNICK = "401"
    """`"<client> <nickname> :No such nick/channel"`

    Indicates that no client can be found for the supplied nickname. The text used in the last param of this message may vary."""

    ERR_NOSUCHSERVER = "402"
    """`"<client> <server name> :No such server"`

    Indicates that the given server name does not exist. The text used in the last param of this message may vary."""

    ERR_NOSUCHCHANNEL = "403"
    """`"<client> <channel> :No such channel"`

    Indicates that no channel can be found for the supplied channel name. The text used in the last param of this message may vary."""

    ERR_CANNOTSENDTOCHAN = "404"
    """`"<client> <channel> :Cannot send to channel"`

    Indicates that the PRIVMSG / NOTICE could not be delivered to <channel>. The text used in the last param of this message may vary."""

    ERR_TOOMANYCHANNELS = "405"
    """`"<client> <channel> :You have joined too many channels"`

    Indicates that the JOIN command failed because the client has joined their maximum number of channels. The text used in the last param of this message may vary."""

    ERR_WASNOSUCHNICK = "406"
    """`"<client> <nickname> :There was no such nickname"`

    Returned as a reply to WHOWAS to indicate there is no history information for that nickname."""

    ERR_NOORIGIN = "409"
    """`"<client> :No origin specified"`

    Indicates a PING or PONG message missing the originator parameter which is required by old IRC servers. Nowadays, this may be used by some servers when the PING <token> is empty."""

    ERR_NORECIPIENT = "411"
    """`"<client> :No recipient given (<command>)"`

    Returned by the PRIVMSG command to indicate the message wasn’t delivered because there was no recipient given."""

    ERR_NOTEXTTOSEND = "412"
    """`"<client> :No text to send"`

    Returned by the PRIVMSG command to indicate the message wasn’t delivered because there was no text to send."""

    ERR_INPUTTOOLONG = "417"
    """`"<client> :Input line was too long"`

    Indicates a given line does not follow the specified size limits (512 bytes for the main section, 4094 or 8191 bytes for the tag section)."""

    ERR_UNKNOWNCOMMAND = "421"
    """`"<client> <command> :Unknown command"`

    Sent to a registered client to indicate that the command they sent isn’t known by the server. The text used in the last param of this message may vary."""

    ERR_NOMOTD = "422"
    """`"<client> :MOTD File is missing"`

    Indicates that the Message of the Day file does not exist or could not be found. The text used in the last param of this message may vary."""

    ERR_NONICKNAMEGIVEN = "431"
    """`"<client> :No nickname given"`

    Returned when a nickname parameter is expected for a command but isn’t given."""

    ERR_ERRONEUSNICKNAME = "432"
    """`"<client> <nick> :Erroneus nickname"`

    Returned when a NICK command cannot be successfully completed as the desired nickname contains characters that are disallowed by the server. See the NICK command for more information on characters which are allowed in various IRC servers. The text used in the last param of this message may vary."""

    ERR_NICKNAMEINUSE = "433"
    """`"<client> <nick> :Nickname is already in use"`

    Returned when a NICK command cannot be successfully completed as the desired nickname is already in use on the network. The text used in the last param of this message may vary."""

    ERR_NICKCOLLISION = "436"
    """`"<client> <nick> :Nickname collision KILL from <user>@<host>"`

    Returned by a server to a client when it detects a nickname collision (registered of a NICK that already exists by another server). The text used in the last param of this message may vary."""

    ERR_USERNOTINCHANNEL = "441"
    """`"<client> <nick> <channel> :They aren't on that channel"`

    Returned when a client tries to perform a channel+nick affecting command, when the nick isn’t joined to the channel (for example, MODE #channel +o nick)."""

    ERR_NOTONCHANNEL = "442"
    """`"<client> <channel> :You're not on that channel"`

    Returned when a client tries to perform a channel-affecting command on a channel which the client isn’t a part of."""

    ERR_USERONCHANNEL = "443"
    """`"<client> <nick> <channel> :is already on channel"`

    Returned when a client tries to invite <nick> to a channel they’re already joined to."""

    ERR_NOTREGISTERED = "451"
    """`"<client> :You have not registered"`

    Returned when a client command cannot be parsed as they are not yet registered. Servers offer only a limited subset of commands until clients are properly registered to the server. The text used in the last param of this message may vary."""

    ERR_NEEDMOREPARAMS = "461"
    """`"<client> <command> :Not enough parameters"`

    Returned when a client command cannot be parsed because not enough parameters were supplied. The text used in the last param of this message may vary."""

    ERR_ALREADYREGISTERED = "462"
    """`"<client> :You may not reregister"`

    Returned when a client tries to change a detail that can only be set during registration (such as resending the PASS or USER after registration). The text used in the last param of this message varies."""

    ERR_PASSWDMISMATCH = "464"
    """`"<client> :Password incorrect"`

    Returned to indicate that the connection could not be registered as the password was either incorrect or not supplied. The text used in the last param of this message may vary."""

    ERR_YOUREBANNEDCREEP = "465"
    """`"<client> :You are banned from this server."`

    Returned to indicate that the server has been configured to explicitly deny connections from this client. The text used in the last param of this message varies wildly and typically also contains the reason for the ban and/or ban details, and SHOULD be displayed as-is by IRC clients to their users."""

    ERR_CHANNELISFULL = "471"
    """`"<client> <channel> :Cannot join channel (+l)"`

    Returned to indicate that a JOIN command failed because the client limit mode has been set and the maximum number of users are already joined to the channel. The text used in the last param of this message may vary."""

    ERR_UNKNOWNMODE = "472"
    """`"<client> <modechar> :is unknown mode char to me"`

    Indicates that a mode character used by a client is not recognized by the server. The text used in the last param of this message may vary."""

    ERR_INVITEONLYCHAN = "473"
    """`"<client> <channel> :Cannot join channel (+i)"`

    Returned to indicate that a JOIN command failed because the channel is set to [invite-only] mode and the client has not been invited to the channel or had an invite exception set for them. The text used in the last param of this message may vary."""

    ERR_BANNEDFROMCHAN = "474"
    """`"<client> <channel> :Cannot join channel (+b)"`

    Returned to indicate that a JOIN command failed because the client has been banned from the channel and has not had a ban exception set for them. The text used in the last param of this message may vary."""

    ERR_BADCHANNELKEY = "475"
    """`"<client> <channel> :Cannot join channel (+k)"`

    Returned to indicate that a JOIN command failed because the channel requires a key and the key was either incorrect or not supplied. The text used in the last param of this message may vary."""

    ERR_BADCHANMASK = "476"
    """`"<client> <channel> :Bad Channel Mask"`

    Indicates the supplied channel name is not valid."""

    ERR_NOPRIVILEGES = "481"
    """`"<client> :Permission Denied- You're not an IRC operator"`

    Indicates that the command failed because the user is not an IRC operator. The text used in the last param of this message may vary."""

    ERR_CHANOPRIVSNEEDED = "482"
    """`"<client> <channel> :You're not channel operator"`

    Indicates that a command failed because the client does not have the appropriate channel privileges. This numeric can apply for different prefixes such as halfop, operator, etc. The text used in the last param of this message may vary."""

    ERR_CANTKILLSERVER = "483"
    """`"<client> :You cant kill a server!"`

    Indicates that a KILL command failed because the user tried to kill a server. The text used in the last param of this message may vary."""

    ERR_NOOPERHOST = "491"
    """`"<client> :No O-lines for your host"`

    Indicates that an OPER command failed because the server has not been configured to allow connections from this client’s host to become an operator. The text used in the last param of this message may vary."""

    ERR_UMODEUNKNOWNFLAG = "501"
    """`"<client> :Unknown MODE flag"`

    Indicates that a MODE command affecting a user contained a MODE letter that was not recognized. The text used in the last param of this message may vary."""

    ERR_USERSDONTMATCH = "502"
    """`"<client> :Cant change mode for other users"`

    Indicates that a MODE command affecting a user failed because they were trying to set or view modes for other users. The text used in the last param of this message varies, for instance when trying to view modes for another user, a server may send: "Can't view modes for other users"."""

    ERR_HELPNOTFOUND = "524"
    """`"<client> <subject> :No help available on this topic"`

    Indicates that a HELP command requested help on a subject the server does not know about."""

    ERR_INVALIDKEY = "525"
    """`"<client> <target chan> :Key is not well-formed"`

    Indicates the value of a key channel mode change (+k) was rejected."""

    RPL_STARTTLS = "670"
    """`"<client> :STARTTLS successful, proceed with TLS handshake"`

    This numeric is used by the IRCv3 tls extension and indicates that the client may begin a TLS handshake. For more information on this numeric, see the linked IRCv3 specification."""

    RPL_WHOISSECURE = "671"
    """`"<client> <nick> :is using a secure connection"`

    Sent as a reply to the WHOIS command, this numeric shows the client is connecting to the server in a way the server considers reasonably safe from eavesdropping (e.g. connecting from localhost, using TLS, using Tor)."""

    ERR_STARTTLS = "691"
    """`"<client> :STARTTLS failed (Wrong moon phase)"`

    This numeric is used by the IRCv3 tls extension and indicates that a server-side error occured and the STARTTLS command failed. For more information on this numeric, see the linked IRCv3 specification."""

    ERR_INVALIDMODEPARAM = "696"
    """`"<client> <target chan/user> <mode char> <parameter> :<description>"`

    Indicates that there was a problem with a mode parameter. Replaces various implementation-specific mode-specific numerics."""

    RPL_HELPSTART = "704"
    """`"<client> <subject> :<first line of help section>"`

    Indicates the start of a reply to a HELP command. The text used in the last parameter of this message may vary, and SHOULD be displayed as-is by IRC clients to their users; possibly emphasized as the title of the help section."""

    RPL_HELPTXT = "705"
    """`"<client> <subject> :<line of help text>"`

    Returns a line of HELP text to the client. Lines MAY be wrapped to a certain line length by the server. Note that the final line MUST be a RPL_ENDOFHELP (706) numeric."""

    RPL_ENDOFHELP = "706"
    """`"<client> <subject> :<last line of help text>"`

    Returns the final HELP line to the client."""

    ERR_NOPRIVS = "723"
    """`"<client> <priv> :Insufficient oper privileges."`

    Sent by a server to alert an IRC operator that they they do not have the specific operator privilege required by this server/network to perform the command or action they requested. The text used in the last param of this message may vary."""

    RPL_LOGGEDIN = "900"
    """`"<client> <nick>!<user>@<host> <account> :You are now logged in as <username>"`

    This numeric indicates that the client was logged into the specified account (whether by SASL authentication or otherwise). For more information on this numeric, see the IRCv3 sasl-3.1 extension."""

    RPL_LOGGEDOUT = "901"
    """`"<client> <nick>!<user>@<host> :You are now logged out"`

    This numeric indicates that the client was logged out of their account. For more information on this numeric, see the IRCv3 sasl-3.1 extension."""

    ERR_NICKLOCKED = "902"
    """`"<client> :You must use a nick assigned to you"`

    This numeric indicates that SASL authentication failed because the account is currently locked out, held, or otherwise administratively made unavailable. For more information on this numeric, see the IRCv3 sasl-3.1 extension."""

    RPL_SASLSUCCESS = "903"
    """`"<client> :SASL authentication successful"`

    This numeric indicates that SASL authentication was completed successfully, and is normally sent along with RPL_LOGGEDIN (900). For more information on this numeric, see the IRCv3 sasl-3.1 extension."""

    ERR_SASLFAIL = "904"
    """`"<client> :SASL authentication failed"`

    This numeric indicates that SASL authentication failed because of invalid credentials or other errors not explicitly mentioned by other numerics. For more information on this numeric, see the IRCv3 sasl-3.1 extension."""

    ERR_SASLTOOLONG = "905"
    """`"<client> :SASL message too long"`

    This numeric indicates that SASL authentication failed because the AUTHENTICATE command sent by the client was too long (i.e. the parameter was longer than 400 bytes). For more information on this numeric, see the IRCv3 sasl-3.1 extension."""

    ERR_SASLABORTED = "906"
    """`"<client> :SASL authentication aborted"`

    This numeric indicates that SASL authentication failed because the client sent an AUTHENTICATE command with the parameter ('*', 0x2A). For more information on this numeric, see the IRCv3 sasl-3.1 extension."""

    ERR_SASLALREADY = "907"
    """`"<client> :You have already authenticated using SASL"`

    This numeric indicates that SASL authentication failed because the client has already authenticated using SASL and reauthentication is not available or has been administratively disabled. For more information on this numeric, see the IRCv3 sasl-3.1 and sasl-3.2 extensions."""

    RPL_SASLMECHS = "908"
    """`"<client> <mechanisms> :are available SASL mechanisms"`

    This numeric specifies the mechanisms supported for SASL authentication. <mechanisms> is a list of SASL mechanisms, delimited by a comma (',', 0x2C). For more information on this numeric, see the IRCv3 sasl-3.1 extension."""
```

## src/salty_irc_client/__init__.py
```python
from salty_irc_client.client import main

__all__ = ["main"]
```

## src/salty_irc_client/__main__.py
```python
from salty_irc_client.client import main

if __name__ == "__main__":
    main()
```

## src/salty_irc_client/message.py
```python
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from re import Pattern
from typing import ClassVar, Literal, Self, override


class TextCodec(ABC):
    @abstractmethod
    def encode(self) -> str: ...

    @classmethod
    @abstractmethod
    def decode(cls, text: str) -> Self: ...

    @override
    def __str__(self) -> str:
        return self.encode()


@dataclass(frozen=True)
class IrcTagKey(TextCodec):
    """```
    <key>           ::= [ <client_prefix> ] [ <vendor> '/' ] <sequence of letters, digits, hyphens (`-`)>
    <client_prefix> ::= '+'
    <vendor>        ::= <host>
    ```"""

    identifier: str
    include_prefix: bool = False
    vendor: str | None = None

    _PREFIX: ClassVar[str] = "+"

    def __post_init__(self):
        if not re.fullmatch(r"[a-z0-9-]+", self.identifier, re.IGNORECASE | re.ASCII):
            raise ValueError(
                "tag key name must be one or more ASCII letters, digits or hyphens"
            )

    @override
    def encode(self) -> str:
        return f"{self._PREFIX * self.include_prefix}{self.vendor + '/' if self.vendor else ''}{self.identifier}"

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        include_prefix = False
        if text.startswith(cls._PREFIX):
            include_prefix = True
            text = text[1:]

        vendor: str | None = None
        if "/" in text:
            vendor, text = text.rsplit("/", 1)

        return cls(identifier=text, include_prefix=include_prefix, vendor=vendor)


@dataclass(frozen=True)
class IrcTag(TextCodec):
    """```
    <tag>           ::= <key> ['=' <escaped value>]
    <escaped value> ::= <sequence of any characters except NUL, CR, LF, semicolon (`;`) and SPACE>
    ```"""

    key: IrcTagKey
    value: str | None = None
    _FORBIDDEN_VALUE_CHARS: ClassVar[set[str]] = {"\0", "\r", "\n", ";", " "}
    _ESCAPE_TABLE: ClassVar[dict[str, str]] = {
        "\\": r"\\",
        ";": r"\:",
        " ": r"\s",
        "\r": r"\r",
        "\n": r"\n",
    }
    _ESCAPE_REGEX: ClassVar[Pattern[str]] = re.compile(
        "|".join(re.escape(k) for k in _ESCAPE_TABLE)
    )
    _UNESCAPE_TABLE: ClassVar[dict[str, str]] = {v: k for k, v in _ESCAPE_TABLE.items()}
    _UNESCAPE_REGEX: ClassVar[Pattern[str]] = re.compile(
        "|".join(re.escape(k) for k in _UNESCAPE_TABLE)
    )

    @classmethod
    def _apply_table_rules(
        cls, direction: Literal["escape", "unescape"], text: str
    ) -> str:
        is_escape = direction == "escape"
        regex = cls._ESCAPE_REGEX if is_escape else cls._UNESCAPE_REGEX
        table = cls._ESCAPE_TABLE if is_escape else cls._UNESCAPE_TABLE
        return regex.sub(repl=lambda match: table[match[0]], string=text)

    @cached_property
    def _escaped_value(self) -> str:
        assert self.value is not None, "attempted to escape value before value was set"
        return self._apply_table_rules("escape", self.value)

    def __post_init__(self):
        if not self.value:
            return

        if "\0" in self.value:
            raise ValueError("tag value must not contain NUL")

    @override
    def encode(self) -> str:
        if not self.value:
            return f"{self.key}"

        return f"{self.key}={self._escaped_value}"

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        escaped_value: str | None = None
        value: str | None = None
        if "=" in text:
            text, escaped_value = text.split("=", maxsplit=1)
            value = cls._apply_table_rules("unescape", escaped_value)

        key = IrcTagKey.decode(text)
        return cls(key, value=value)


@dataclass(frozen=True)
class IrcTags(TextCodec):
    """```
    <tags>          ::= <tag> [';' <tag>]*
    ```"""

    tags: tuple[IrcTag, ...]

    def __post_init__(self):
        if len(self.tags) < 1:
            raise ValueError("tags must contain at least one tag")

    @override
    def encode(self) -> str:
        return ";".join(f"{tag}" for tag in self.tags)

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        parts = text.split(";")
        return cls(tags=tuple(IrcTag.decode(part) for part in parts))


@dataclass(frozen=True)
class IrcCommand(TextCodec):
    """```
    command         ::=  letter* / 3digit
    ```"""

    command: str
    _COMMAND_REGEX: ClassVar[Pattern[str]] = re.compile(
        r"(?:[A-Za-z]*|[0-9]{3})", re.ASCII
    )

    def __post_init__(self):
        if not re.fullmatch(self._COMMAND_REGEX, self.command):
            raise ValueError(
                "command must be a sequence of letters, or a 3-digit numeric code"
            )

    @override
    def encode(self) -> str:
        return f"{self.command}"

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        return cls(command=text)


@dataclass(frozen=True)
class IrcParameter(TextCodec):
    identifier: str

    _FORBIDDEN_CHARS: ClassVar[set[str]] = {"\0", "\r", "\n"}

    def __post_init__(self):
        if any(char in self.identifier for char in self._FORBIDDEN_CHARS):
            raise ValueError("parameter must not contain NUL, CR or LF")

    @override
    def encode(self) -> str:
        return self.identifier

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        return cls(identifier=text)


@dataclass(frozen=True)
class IrcParameters(TextCodec):
    """```
    parameters      ::=  *( SPACE middle ) [ SPACE ":" trailing ]
    nospcrlfcl      ::=  <sequence of any characters except NUL, CR, LF, colon (`:`) and SPACE>
    middle          ::=  nospcrlfcl *( ":" / nospcrlfcl )
    trailing        ::=  *( ":" / " " / nospcrlfcl )
    ```"""

    parameters: tuple[IrcParameter, ...]

    @classmethod
    def from_values(cls, values: Sequence[str]) -> Self:
        return cls(parameters=tuple(IrcParameter(value) for value in values))

    @property
    def values(self) -> list[str]:
        return [param.identifier for param in self.parameters]

    def __post_init__(self):
        if len(self.parameters) < 1:
            return

        middles = self.parameters[:-1]
        if any(
            param.identifier.startswith(":") or " " in param.identifier
            for param in middles
        ):
            raise ValueError(
                "middle parameter must not start with ':' or contain a space"
            )

        if any(len(param.identifier) == 0 for param in middles):
            raise ValueError("middle parameter must not be empty")

    @override
    def encode(self) -> str:
        if len(self.parameters) < 1:
            return ""

        middles = self.parameters[:-1]
        trailing = self.parameters[-1]
        return (
            (" " if middles else "")
            + (" ".join(f"{param}" for param in middles))
            + (f" :{trailing}")
        )

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        middle: str = text
        trailing: str | None = None
        if " :" in text:
            middle, trailing = text.split(" :", maxsplit=1)

        all_parts: list[str] = []
        for word in middle.split(" "):
            if word != "":
                all_parts.append(word)

        if trailing is not None:
            all_parts.append(trailing)

        return cls.from_values(all_parts)


@dataclass(frozen=True)
class IrcSource(TextCodec):
    """```
    source          ::=  <servername> / ( <nickname> [ "!" <user> ] [ "@" <host> ] )
    nick            ::=  <any characters except NUL, CR, LF, chantype character, and SPACE> <possibly empty sequence of any characters except NUL, CR, LF, and SPACE>
    user            ::=  <sequence of any characters except NUL, CR, LF, and SPACE>
    ```"""

    server: str | None = None
    nick: str | None = None
    user: str | None = None
    host: str | None = None

    _FORBIDDEN_USER_CHARS: ClassVar[set[str]] = {"\0", "\r", "\n", " "}
    _FORBIDDEN_NICK_CHARS: ClassVar[set[str]] = {
        " ",
        ",",
        "*",
        "?",
        "!",
        "@",
    } | _FORBIDDEN_USER_CHARS
    _CHANTYPE_OR_MEMBERSHIP_PREFIXES: ClassVar[set[str]] = {
        "#",
        "&",
        "~",
        "@",
        "%",
        "+",
    }

    def __post_init__(self):
        has_server = self.server not in (None, "")
        has_nick = self.nick not in (None, "")
        if not (has_server ^ has_nick):
            raise ValueError("source must have either a server or a nick, not both")

        has_user_and_or_host_info = self.user not in (None, "") or self.host not in (
            None,
            "",
        )
        if not has_nick and has_user_and_or_host_info:
            raise ValueError("source can only have a user or host if it has a nick")

        if self.nick:
            if any(char in self._FORBIDDEN_USER_CHARS for char in self.nick):
                raise ValueError("nick must not contain NUL, CR, LF or space")

            if any(char in self._FORBIDDEN_NICK_CHARS for char in self.nick):
                raise ValueError(
                    "nick must not contain space, ',', '*', '?', '!' or '@'"
                )

            if self.nick.startswith("$") or self.nick.startswith(":"):
                raise ValueError("nick must not start with '$' or ':'")

            if any(
                self.nick.startswith(char)
                for char in self._CHANTYPE_OR_MEMBERSHIP_PREFIXES
            ):
                raise ValueError(
                    "nick must not start with a channel type or membership prefix"
                )

        if self.user and any(char in self._FORBIDDEN_USER_CHARS for char in self.user):
            raise ValueError("user must not contain NUL, CR, LF or space")

    @override
    def encode(self) -> str:
        if self.server:
            return self.server

        assert self.nick is not None, "source does not contain either server or nick"
        return (
            (f"{self.nick}")
            + (f"!{self.user}" if self.user else "")
            + (f"@{self.host}" if self.host else "")
        )

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        if "!" in text or "@" in text:
            nick_and_user: str = text
            host: str | None = None
            if "@" in text:
                nick_and_user, host = text.split("@", maxsplit=1)

            nick: str = nick_and_user
            user: str | None = None
            if "!" in nick_and_user:
                nick, user = nick_and_user.split("!", maxsplit=1)

            return cls(nick=nick, user=user, host=host)

        elif "." in text:
            return cls(server=text)

        else:
            return cls(nick=text)


@dataclass(frozen=True)
class IrcMessage(TextCodec):
    """```
    message         ::= ['@' <tags> SPACE] [':' <source> SPACE] <command> <parameters> <crlf>
    SPACE           ::=  %x20 *( %x20 )   ; space character(s)
    crlf            ::=  %x0D %x0A        ; "carriage return" "linefeed"
    ```"""

    command: IrcCommand
    parameters: IrcParameters
    tags: IrcTags | None = None
    source: IrcSource | None = None

    @override
    def encode(self) -> str:
        return (
            (f"@{self.tags} " if self.tags else "")
            + (f":{self.source} " if self.source else "")
            + (f"{self.command}{self.parameters}\r\n")
        )

    @override
    @classmethod
    def decode(cls, text: str) -> Self:
        text = text.removesuffix("\r\n")

        encoded_tags: str | None = None
        if text.startswith("@"):
            first_word = text.split(" ", maxsplit=1)[0]
            encoded_tags = first_word.removeprefix("@")
            text = text.removeprefix(first_word).lstrip(" ")

        encoded_source: str | None = None
        if text.startswith(":"):
            first_word = text.split(" ", maxsplit=1)[0]
            encoded_source = first_word.removeprefix(":")
            text = text.removeprefix(first_word).lstrip(" ")

        encoded_command = text.split(" ", maxsplit=1)[0]
        encoded_params = text.removeprefix(encoded_command)

        return cls(
            command=IrcCommand.decode(encoded_command),
            parameters=IrcParameters.decode(encoded_params),
            source=IrcSource.decode(encoded_source) if encoded_source else None,
            tags=IrcTags.decode(encoded_tags) if encoded_tags else None,
        )
```

## src/salty_irc_client/net.py
```python
import asyncio
import logging
from dataclasses import dataclass
from typing import Self

from salty_irc_client.message import IrcMessage

log = logging.getLogger("salty_irc_client.net")

CONNECT_TIMEOUT_SECONDS = 10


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

            try:
                line = data.decode("utf-8")
            except UnicodeDecodeError:
                line = data.decode("latin-1")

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
```
