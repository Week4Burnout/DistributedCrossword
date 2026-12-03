# Architecture

This document describes the architecture of **DistributedCrossword**, a multiplayer live crossword game built for the Distributed Systems course project (University of Helsinki, 2026).

## Contents

1. [Overview](#1-overview)
2. [Terminology](#2-terminology)
3. [Server layer](#3-server-layer)
4. [Room layer](#4-room-layer)
5. [Main flows](#5-main-flows)
6. [Prototype scope](#6-prototype-scope)
7. [Open questions](#7-open-questions)

## 1. Overview

The system has two layers:

- **Server layer**: a set of **independent room managers**. Room codes are mapped onto a **consistent-hashing ring**, and the ring decides which manager owns a room. Managers do not replicate state or run a consensus protocol: each one keeps only the rooms it owns. If a manager fails, the hosts of its rooms re-register with the next manager on the ring. The server layer never stores game state.
- **Room layer**: the players in a room form a **peer-to-peer mesh**. The game state lives only on the clients and is kept conflict-free with a **CRDT**. Each room has one **host**, elected with the **Bully** algorithm, which reports the room's status to its room manager.

![Architecture overview](architecture_overview.svg)

## 2. Terminology

| Term | Meaning |
|---|---|
| Room | A place where a group of players solves one crossword together. |
| Node | A player (room layer) or a server (server layer). |
| Server node | A server in the server layer. Every server node is a room manager. |
| Room manager | A server node that manages a set of rooms: it creates them, talks to their hosts and keeps their entries in its own room table. |
| Hash ring | The consistent-hashing ring. Each room manager is placed on it at several positions (virtual nodes); a room code is hashed onto the same ring. |
| Owner | The room manager responsible for a room: the first manager clockwise from `hash(room code)` on the ring. |
| Successor | The next manager clockwise on the ring. It takes over a room when the room's owner fails. |
| Ring view | The list of live room managers that a node uses to compute owners. |
| Host | The player in a room that communicates with the room manager. Initially the room's creator; afterwards elected with Bully. |
| Room code | Public code that players share to join a room. |
| Room key | Private secret issued when a room is created; proves that a message belongs to the room. Only its hash is stored on the servers. |
| Epoch | Counter incremented every time a room is registered with a new manager, so messages from an outdated manager can be ignored. |

## 3. Server layer

### 3.1 Components

- **Load balancer** (design only, not in the prototype): forwards client requests to server nodes. *Create room* requests go to the room manager with the fewest rooms.
- **Room managers**: independent server nodes with identical roles; there is no leader. Each manager:
  - owns the rooms whose codes hash to its part of the ring, and keeps them in its local **room table**;
  - communicates with the hosts of those rooms over host-initiated connections;
  - can tell any client which manager owns a room code, by looking it up on its ring view.
- **Load balancing** comes from the hash ring itself: virtual nodes spread room codes evenly over the managers, and adding a manager moves only the rooms in its new part of the ring.
- How managers learn which other managers are alive (the ring view) is an open question, see [section 7](#7-open-questions).

### 3.2 Room table

The room table is **partitioned, not replicated**: each room manager stores only the entries of the rooms it owns, in memory. The entries are soft state: the room's host is the source of truth and re-sends what the manager needs when it registers (see 3.3).

| Field | Purpose |
|---|---|
| Room code | Public code players share with friends. |
| Room key (hashed) | Verifies that a host belongs to the room. |
| Room manager + epoch | Which server node currently manages the room. Messages with an older epoch are ignored. |
| Host address | Where joining players are sent. |
| Status | Waiting, ongoing, completed or idle. A room is *waiting* until the host starts the game. |
| Start and end time | For leaderboards and statistics. |
| Capacity | Maximum number of players, and whether the room is full. |
| Public flag | Whether the room is listed in the server finder. |

High-frequency data, such as the live player count, is **not** written to the log. The room manager keeps it in memory from host heartbeats and writes to the log only when the room becomes full or stops being full.

### 3.3 Failure handling

- **Room manager failure:** the failed manager's rooms move to its successor on the ring. No other manager has to act: the hosts drive the failover.
- **Host loses its room manager:** the host's heartbeats fail, so it asks another room manager which manager now owns its room (the successor), opens a connection to it and sends `REGISTER_HOST` with the room key, status and player count. The new owner accepts the registration and increments the epoch. The server never connects to the host.
- **Manager joins the ring:** the rooms in its new part of the ring change owner. How they move to it is an open question (section 7).
- **Host stops sending heartbeats:** the room manager marks the room *idle*. After a fixed period, the idle room is removed from the room table.

## 4. Room layer

- **Peer-to-peer mesh:** players connect directly to each other. The host decides which peers a new player connects to, so that not every peer has to send every update to every other peer.
- **Game state:** stored only on the clients and kept consistent with a CRDT, so concurrent edits to the grid converge on every peer.
- **Host election:** the Bully algorithm. If the host leaves, a new host is elected and takes over the heartbeats to the room manager.
- **Failure detection:** peers exchange heartbeats and keep a table of active players.
- **Backups:** each player periodically saves the game state locally, so a room can be restored if all players disconnect at the same time.
- **NAT and firewalls** (design only): in a global deployment most players are behind NAT, so P2P connections would need STUN-based hole punching, with a relay (e.g. TURN) as a fallback. In the prototype all clients are on the same network and connect directly.
- **Large rooms:** above a size cap, additional players form separate groups that exchange updates through group leaders, also elected with Bully.

## 5. Main flows

Connections between hosts and room managers are **host-initiated**: the host always opens the connection to its room manager, and the server only sends messages back over that connection. This avoids NAT problems, because the server never has to reach into a player's network. Highlighted steps use this connection.

### 5.1 Create room

```mermaid
sequenceDiagram
    participant C as Creator
    participant LB as Load balancer
    participant RM as Room manager (owner)

    C->>LB: CreateRoom(capacity, public)
    LB->>RM: Forward
    RM->>RM: Make room code (owned by this manager) + key, hash key
    RM->>RM: Add entry to local room table
    RM-->>LB: Reply
    LB-->>C: Room code, room key, manager address
    rect rgba(216, 90, 48, 0.15)
        C->>RM: Open connection
        loop every few seconds
            C->>RM: Heartbeat (room key, player count, status)
        end
    end
```

### 5.2 Join room

```mermaid
sequenceDiagram
    participant NP as New player
    participant SN as Server node (any)
    participant RM as Room manager
    participant H as Host

    NP->>SN: JoinRoom(room code) via load balancer
    SN->>SN: Look up room in local room table
    SN->>RM: Forward join
    RM->>RM: Soft capacity check
    rect rgba(216, 90, 48, 0.15)
        RM->>H: New player's address (over host's open connection)
    end
    RM-->>NP: Host address
    NP->>H: P2P connect (direct in prototype, hole punching / relay globally)
    H->>H: Hard capacity check
    H-->>NP: Peer list + CRDT game state
    rect rgba(216, 90, 48, 0.15)
        H->>RM: Heartbeat with new player count
    end
```

### 5.3 Room manager failover

```mermaid
sequenceDiagram
    participant OM as Old owner (node 1)
    participant SN as Any room manager
    participant NM as Successor (node 2)
    participant H as Host

    Note over OM: Crashes
    H-xOM: Heartbeat fails
    rect rgba(216, 90, 48, 0.15)
        H->>SN: Who owns my room? (hash of room code on the ring)
        SN-->>H: Node 2
        H->>NM: Connect + REGISTER_HOST (room key, status, players)
    end
    NM->>NM: Verify room key, add entry, epoch + 1
    NM-->>H: REGISTER_HOST_OK (epoch)
```


## 6. Prototype scope

| Component | Prototype |
|---|---|
| Single room manager (one server), room table, host heartbeats | Implemented |
| Several independent room managers on a consistent-hashing ring | Design only |
| Room manager failover (host re-registers with the successor) | Design only |
| P2P room with CRDT and Bully host election | Implemented |
| Load balancer and multiple load balancers | Design only |
| Groups for very large rooms | Design only |
| NAT traversal | Design only |

## 7. Open questions

- **Load balancer redundancy:** how to run several load balancers without a single point of failure: DNS round robin, geo DNS, or active/passive failover?
- **Ring membership:** how do the room managers (and clients) learn which managers are alive? Options: a static list of managers with heartbeats between them; gossip; or health checks by the load balancer, which hands out the ring view.
- **Unique room codes:** without a shared log, how is a new code guaranteed unique? Options: the manager keeps generating random codes until one hashes into its own part of the ring (checked locally); or the manager id is encoded in the code (simpler, but ties the room to that manager).
- **Replication to successors:** do managers copy their room entries to the next k managers on the ring? Without it, failover relies only on the host re-registering, and a room is lost if its host and manager fail together. With it, failover is faster but replication logic comes back.
- **Moving rooms when a manager joins:** do the affected hosts re-register with the new owner (the old owner redirects them), or does the old owner hand the entries over directly?
- **Disagreeing ring views:** if two managers both believe they own a room, which one wins? E.g. a ring version number and the room epoch, with the lower one rejected.
- **Public room list (`LIST_ROOMS`):** the list is now spread over all managers. Ask every manager and merge the answers, or keep a separate directory?
- **Consensus requirement:** with Raft removed, where does the system reach agreement? Explain in the report why strong consensus is not needed (the host is the source of truth, the CRDT converges without it), or how Bully election plays that role.
