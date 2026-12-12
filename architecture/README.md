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

- **Server layer**: several **independent room managers** behind a **load balancer**. The load balancer sends each new room to the least-loaded manager and gives it a room code from which the owning manager can be computed, so it needs no table of room-to-manager mappings. Managers do not replicate state or run a consensus protocol: each one keeps only its own rooms. If a manager fails, the hosts of its rooms notice and ask the load balancer for a new manager. A small **room list service** collects the public rooms of all managers. The server layer never stores game state.
- **Room layer**: the players in a room form a **peer-to-peer mesh**. The game state lives only on the clients and is kept conflict-free with a **CRDT**. Each room has one **host**, elected with the **Bully** algorithm, which reports the room's status to its room manager.

![Architecture overview](architecture_overview.svg)

## 2. Terminology

| Term | Meaning |
|---|---|
| Room | A place where a group of players solves one crossword together. |
| Node | A player (room layer) or a server (server layer). |
| Server node | A server in the server layer. Every server node is a room manager. |
| Room manager | A server node that manages a set of rooms: it creates them, talks to their hosts and keeps their entries in its own room table. |
| Load balancer | The entry point for clients. Picks the manager for a new room, makes its room code and routes later requests for the room to its manager. |
| Slot | A fixed part of the room code space. Every room code belongs to one slot, and every slot is assigned to one room manager by a deterministic rule. |
| Owner | The room manager responsible for a room: the manager that the room's slot is assigned to. |
| Room list service | A small service to which the managers periodically send their public rooms; it answers requests for the list of public rooms. |
| Host | The player in a room that communicates with the room manager. Initially the room's creator; afterwards elected with Bully. |
| Room code | Public code that players share to join a room. It also identifies the room's slot. |
| Room key | Private secret issued when a room is created; proves that a message belongs to the room. Only its hash is stored on the servers. |
| Epoch | Counter incremented every time a room gets a new host or a new manager, so messages from an outdated host or manager can be ignored. |

## 3. Server layer

### 3.1 Components

- **Load balancer** (design only, not in the prototype): the only server address clients need to know.
  - *Create room*: picks the room manager with the least load and generates a room code in one of that manager's slots.
  - *Join room*: computes the room's slot from the room code, and from the slot its owner. It holds no list of rooms.
  - *Manager failure*: when a host reports that its manager is gone, the load balancer gives the room back to the same manager if it is up again, or moves the failed manager's slots to other managers by the deterministic rule.
  - It is accepted as a single point of failure: it holds little state (the slot assignment and the managers' load), and gameplay never passes through it. A backup load balancer keeps a copy of this state, so it can take over quickly if the primary fails.
- **Room managers**: independent server nodes with identical roles; there is no leader. Each manager:
  - owns the rooms in the slots assigned to it, and keeps them in its local **room table**;
  - communicates with the hosts of those rooms over host-initiated connections;
  - periodically sends its public rooms to the room list service.
- **Room list service**: keeps the latest list of public rooms from every manager and answers `LIST_ROOMS`. Keeping one shared list this way is much lighter than having every manager talk to every other manager.

### 3.2 Room table

The room table is **partitioned, not replicated**: each room manager stores only the entries of the rooms it owns, in memory. The entries are soft state: the room's host is the source of truth and re-sends what the manager needs when it registers (see 3.3).

| Field | Purpose |
|---|---|
| Room code | Public code players share with friends. |
| Room key (hashed) | Verifies that a host belongs to the room. |
| Epoch | Incremented when the room gets a new host or manager. Messages with an older epoch are ignored. |
| Host address | Where joining players are sent. |
| Status | Waiting, ongoing or completed. A room is *waiting* until the host starts the game. |
| Start and end time | For leaderboards and statistics. |
| Capacity | Maximum number of players, and whether the room is full. |
| Public flag | Whether the room is listed by the room list service. |

High-frequency data, such as the live player count, comes from the host's heartbeats and is kept only in the manager's memory. The room list service receives it only with the manager's periodic update, so the public list may be slightly out of date.

### 3.3 Failure handling

Failures are detected through lost connections, between players and between a host and its manager: in the prototype, websocket pings every 2 s act as heartbeats, and a connection that does not answer within 8 s is closed.

- **Host failure** (implemented): the other players lose their connections to the host, elect a new host with Bully, and the new host sends `REGISTER_HOST` with the room key. The manager switches the room to the new host and increments the epoch, so a `ROOM_UPDATE` from the old host (for example one that was wrongly suspected dead) is rejected.
- **All players of a room fail** (implemented): when the manager's connection to a room's host is lost, it marks the room and waits a grace period (30 s), which leaves time for the other players to elect a new host. If neither a `REGISTER_HOST` nor a `ROOM_UPDATE` arrives by then, everyone in the room is gone and the room is deleted. When the last player leaves normally, the host's `ROOM_UPDATE` with an empty player list deletes the room at once.
- **Room manager failure** (design only): the hosts drive the failover. A host whose heartbeats fail tells the load balancer that its manager is gone. The load balancer answers with the room's manager: the same one if it is back up, otherwise the manager that the failed manager's slot was moved to. The host opens a connection to that manager and sends `REGISTER_HOST` with the room key, status and player count. The manager accepts the registration and increments the epoch. The server never connects to the host. The prototype has a single manager and does not handle its restart: the room table is kept only in memory and hosts do not re-register, so running games continue peer to peer but can no longer be listed or joined.
- **Room list after a manager failure** (design only): the failed manager's public rooms disappear from the list until their hosts have re-registered and the new manager sends its next update.
- **Load balancer failure** (design only): the backup load balancer takes over with its copy of the slot assignment. Running games are not affected.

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
    LB->>LB: Pick least-loaded manager, make a room code in one of its slots
    LB->>RM: Forward (room code)
    RM->>RM: Make room key, hash it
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
    participant LB as Load balancer
    participant RM as Room manager (owner)
    participant H as Host

    NP->>LB: JoinRoom(room code)
    LB->>LB: Room code -> slot -> owner
    LB->>RM: Forward join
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
    participant OM as Old manager
    participant LB as Load balancer
    participant NM as New manager
    participant H as Host

    Note over OM: Crashes
    H-xOM: Heartbeat fails
    H->>LB: My manager is gone (room code)
    LB->>LB: Old manager back up? Otherwise move its slots by the rule
    LB-->>H: New manager's address
    rect rgba(216, 90, 48, 0.15)
        H->>NM: Connect + REGISTER_HOST (room key, status, players)
    end
    NM->>NM: Verify room key, add entry, epoch + 1
    NM-->>H: REGISTER_HOST_OK (epoch)
```

### 5.4 Public room list

```mermaid
sequenceDiagram
    participant RM as Room managers
    participant RL as Room list service
    participant C as Client
    participant LB as Load balancer

    loop every few seconds
        RM->>RL: My public rooms (code, players, capacity, status)
    end
    C->>LB: LIST_ROOMS
    LB->>RL: Forward
    RL-->>C: Public rooms of all managers
```


## 6. Prototype scope

| Component | Prototype |
|---|---|
| Single room manager (one server), room table, host-initiated connection | Implemented |
| Several room managers, slot-based room codes | Design only |
| Room manager failover (host asks the load balancer, re-registers to a new manager) | Design only |
| Room list service (the single server answers `LIST_ROOMS` itself) | Design only |
| P2P room with CRDT and Bully host election | Implemented |
| Host failover (new host re-registers with the room manager) | Implemented |
| Deleting rooms whose players have all failed (30 s grace period) | Implemented |
| Load balancer and its backup | Design only |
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
