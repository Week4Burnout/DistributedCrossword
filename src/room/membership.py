"""
Room membership: create / join / leave, peer list, host, game start and end.

Wiring (done in room/main.py):
    room      = Room(node, player_id, grid, server_address)
    bully     = BullyElection(node, room)
    heartbeat = HeartbeatMonitor(node, room)
    room.on_host_lost = bully.start_election

Handles: JOIN_REQUEST, JOIN_ACCEPT, JOIN_REJECT, PEER_JOINED, HELLO,
         LEAVE_ROOM, START_GAME, PUZZLE_COMPLETED, CELL_UPDATE (passes to grid),
         and the server replies CREATE_ROOM_OK, JOIN_REDIRECT, REGISTER_HOST_OK.
"""


class Room:
    def __init__(self, node, player_id, grid, server_address):
        self.node = node
        self.player_id = player_id
        self.grid = grid
        self.server_address = server_address
        self.on_host_lost = None   # set by main.py: called when the host leaves or times out

    def register_handlers(self):
        """Register this module's message handlers on the node."""
        raise NotImplementedError

    # --- actions (called by ui / main) ------------------------------------------
    async def create(self):
        """Ask the server for a new room; this player becomes host. Returns room_code."""
        raise NotImplementedError

    async def join(self, room_code):
        """JOIN_ROOM to server -> JOIN_REQUEST to host -> HELLO to every peer."""
        raise NotImplementedError

    async def start_game(self, puzzle_id):
        """Host only: broadcast START_GAME and send ROOM_UPDATE to the server."""
        raise NotImplementedError

    async def edit(self, row, col, letter):
        """Local edit: grid.local_edit() then broadcast CELL_UPDATE."""
        raise NotImplementedError

    async def leave(self):
        """Broadcast LEAVE_ROOM (and update the server if host)."""
        raise NotImplementedError

    # --- state (used by bully, heartbeat, ui) ------------------------------------
    def peers(self):
        """{player_id: address} of the other players in the room."""
        raise NotImplementedError

    def host_id(self):
        raise NotImplementedError

    def is_host(self):
        raise NotImplementedError

    def status(self):
        """One of the STATUS_* values in common/messages.py."""
        raise NotImplementedError

    async def set_host(self, new_host_id):
        """
        Called by bully on COORDINATOR. If new_host_id is this player,
        send REGISTER_HOST to the server.
        """
        raise NotImplementedError

    async def on_peer_left(self, peer_id):
        """
        Called on LEAVE_ROOM or by heartbeat timeout. Removes the peer;
        if it was the host, calls self.on_host_lost().
        """
        raise NotImplementedError
