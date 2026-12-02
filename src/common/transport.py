"""
Websocket connections between nodes: player to player, and host to server.

There is one lasting connection per address. The node that opens a connection puts
the address it listens on in the URL, so the other side knows who it is and can send
back over the same connection. Websocket pings on every connection are the heartbeat:
when the last connection to an address closes, crashes or stops answering pings, the
disconnect listeners are told.

    transport = Transport(("127.0.0.2", 8765))
    transport.register_handler(M.HELLO, on_hello)       # async def on_hello(msg, reply)
    transport.add_disconnect_listener(on_lost)          # async def on_lost(address)
    await transport.start()
    await transport.send(("127.0.0.3", 8765), msg)

A client that isn't listening anywhere yet (a player browsing the server's rooms) uses
`await request(address, msg)` instead: one message, one reply, then the connection closes.
"""

import asyncio
import logging
from urllib.parse import parse_qs, urlsplit

from websockets.asyncio.client import connect
from websockets.asyncio.connection import Connection
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed, WebSocketException

from src.common import messages as M

PLAYER_PORT = 8765
SERVER_PORT = 9000

PING_INTERVAL = 2       # seconds between pings on every connection
PING_TIMEOUT = 8        # seconds without an answer before the connection is closed
CLOSE_TIMEOUT = 1       # seconds to wait for the other side to confirm a close
OPEN_TIMEOUT = 3        # seconds to wait for a new connection to open

Address = tuple[str, int]

log = logging.getLogger("common.transport")


def parse_address(text: str, default_port: int) -> Address:
    """'127.0.0.2' or '127.0.0.2:8765' -> ('127.0.0.2', 8765)."""
    ip, _, port = text.strip().partition(":")
    if not ip:
        raise ValueError(f"not an address: {text!r}")
    return ip, int(port) if port else default_port


def show(address: Address) -> str:
    return f"{address[0]}:{address[1]}"


async def request(address: Address, msg: dict, timeout: float = OPEN_TIMEOUT) -> dict:
    """Send `msg` over a new connection, return the first reply, and close the connection.

    The URL has no `from`, so the other side answers over this connection but doesn't
    keep it as a connection to a node. Raises OSError, TimeoutError or WebSocketException
    if there is no reply, and ValueError if the reply is not a valid message.
    """
    async with asyncio.timeout(timeout):
        async with connect(f"ws://{show(address)}/", proxy=None, ping_interval=None,
                           close_timeout=CLOSE_TIMEOUT) as connection:
            await connection.send(M.encode(msg))
            return M.decode(await connection.recv())


class Transport:
    def __init__(self, address: Address) -> None:
        self.address = (address[0], int(address[1]))
        self._handlers = {}
        self._disconnect_listeners = []
        # Usually one connection per address, but two nodes may open one to each other
        # at the same moment. Both are used until they close.
        self._connections: dict[Address, list[Connection]] = {}
        self._opening: dict[Address, asyncio.Lock] = {}
        self._server: Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self._stopping = False

    def register_handler(self, msg_type, handler) -> None:
        """Register `async def handler(msg, reply)` for a message type. `await reply(answer)`
        sends back over the connection the message came in on."""
        self._handlers[msg_type] = handler

    def add_disconnect_listener(self, listener) -> None:
        """Register `async def listener(address)`, called when the last connection to
        `address` is gone."""
        self._disconnect_listeners.append(listener)

    async def start(self) -> None:
        ip, port = self.address
        self._server = await serve(
            self._accept, ip, port,
            ping_interval=PING_INTERVAL, ping_timeout=PING_TIMEOUT, close_timeout=CLOSE_TIMEOUT,
        )
        log.info("listening on %s", show(self.address))

    async def stop(self) -> None:
        """Close every connection and stop listening."""
        self._stopping = True
        connections = [c for group in self._connections.values() for c in group]
        await asyncio.gather(*(c.close() for c in connections), return_exceptions=True)
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            log.info("stopped listening on %s", show(self.address))

    async def send(self, address: Address, msg: dict) -> bool:
        """Send to the node listening at `address`, opening a connection if there is none.
        Returns False (and logs) if it can't be reached."""
        address = (address[0], int(address[1]))
        try:
            connection = await self._connection_to(address)
            await connection.send(M.encode(msg))
            return True
        except (OSError, TimeoutError, WebSocketException) as error:
            log.warning("could not send %s to %s: %s", msg["type"], show(address), error)
            return False

    async def _connection_to(self, address: Address) -> Connection:
        if self._connections.get(address):
            return self._connections[address][-1]
        async with self._opening.setdefault(address, asyncio.Lock()):
            if self._connections.get(address):  # opened while we waited for the lock
                return self._connections[address][-1]
            connection = await connect(
                f"ws://{show(address)}/?from={show(self.address)}",
                proxy=None, open_timeout=OPEN_TIMEOUT,
                ping_interval=PING_INTERVAL, ping_timeout=PING_TIMEOUT, close_timeout=CLOSE_TIMEOUT,
            )
            self._add(address, connection)
            self._spawn(self._receive(address, connection))
            return connection

    async def _accept(self, connection: ServerConnection) -> None:
        """Runs for every connection another node opens to us, for as long as it stays open."""
        sender = parse_qs(urlsplit(connection.request.path).query).get("from")
        if not sender:
            await self._answer(connection)
            return
        address = parse_address(sender[0], 0)
        self._add(address, connection)
        await self._receive(address, connection)

    async def _answer(self, connection: ServerConnection) -> None:
        """A request() from a client that isn't listening anywhere: answer its messages.
        Nothing can be sent to it later, so the connection isn't kept with the others
        and the disconnect listeners aren't told when it closes."""
        remote = connection.remote_address[:2]
        try:
            async for text in connection:
                await self._dispatch(remote, text, connection)
        except ConnectionClosed:
            pass

    def _add(self, address: Address, connection: Connection) -> None:
        self._connections.setdefault(address, []).append(connection)
        log.info("connected to %s", show(address))

    async def _receive(self, address: Address, connection: Connection) -> None:
        reason = "closed normally"
        try:
            async for text in connection:
                # One message at a time, in arrival order. A handler must not wait for
                # another message on this connection: it would never be read.
                await self._dispatch(address, text, connection)
        except ConnectionClosed as closed:
            reason = str(closed)  # e.g. "sent 1011 (internal error) keepalive ping timeout"
        finally:
            group = self._connections.get(address, [])
            if connection in group:
                group.remove(connection)
            if not group:
                self._connections.pop(address, None)
                log.info("disconnected from %s: %s", show(address), reason)
                if not self._stopping:
                    for listener in self._disconnect_listeners:
                        self._spawn(listener(address))

    async def _dispatch(self, address: Address, text, connection: Connection) -> None:
        try:
            msg = M.decode(text)
        except ValueError as error:
            log.warning("bad message from %s: %s", show(address), error)
            return
        handler = self._handlers.get(msg["type"])
        if handler is None:
            log.warning("no handler for %s from %s", msg["type"], show(address))
            return

        async def reply(answer):
            await connection.send(M.encode(answer))

        try:
            await handler(msg, reply)
        except Exception:
            log.exception("handling %s from %s failed", msg["type"], show(address))

    def _spawn(self, coroutine) -> None:
        """Run `coroutine` in the background. The task is kept in `_tasks` until it finishes."""
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
