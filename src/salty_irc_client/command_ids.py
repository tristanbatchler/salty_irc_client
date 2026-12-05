from enum import StrEnum


class IrcCommandId(StrEnum):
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
