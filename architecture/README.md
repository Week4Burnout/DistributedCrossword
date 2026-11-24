# Architecture

This document describes the architecture of **DistributedCrossword**, a multiplayer live crossword game built for the Distributed Systems course project (University of Helsinki, 2026).

> **Status:** design phase. Points that are not decided yet are listed in [section 7](#8-open-questions).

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

- **Server layer**: a cluster of server nodes that creates rooms, assigns them to room managers and keeps a replicated record of every room. The nodes keep this record consistent with the **Raft** consensus algorithm. The server layer never stores game state.
- **Room layer**: the players in a room form a **peer-to-peer mesh**. The game state lives only on the clients and is kept conflict-free with a **CRDT**. Each room has one **host**, elected with the **Bully** algorithm, which reports the room's status to its room manager.

![Architecture overview](architecture_overview.svg)

## 2. Terminology

| Term | Meaning |
|---|---|
| Room | A place where a group of players solves one crossword together. |
| Node | A player (room layer) or a server (server layer). |
| Server node | A server in the Raft cluster. Every server node is also a room manager. |
| Room manager | The server node responsible for a room: it talks to the room's host and proposes changes to the room's entry in the Raft log. |
| Host | The player in a room that communicates with the room manager. Initially the room's creator; afterwards elected with Bully. |
| Room code | Public code that players share to join a room. |
| Room key | Private secret issued when a room is created; proves that a message belongs to the room. Only its hash is stored on the servers. |
| Epoch | Counter incremented every time a room's manager changes, so messages from an outdated manager can be ignored. |

## 3. Server layer

### 3.1 Components

- **Load balancer** (design only, not in the prototype): forwards client requests to server nodes. *Create room* requests go to the room manager with the fewest rooms.
- **Server nodes**: each node has two roles.
  - **Raft role** (leader or follower): the leader maintains a single replicated log for the whole cluster; every node stores a copy.
  - **Room manager role**: every node, leader or follower, manages its own set of rooms. It communicates with the hosts of those rooms and proposes changes to the log when a room's state changes. Proposals go through the Raft leader; once an entry is committed, every node applies it to its local **room table**.

### 3.2 Room table

The room table is the replicated state of the server layer. It changes only through committed Raft log entries.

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

- **Server node failure:** the Raft leader detects a missing follower through heartbeat timeouts, assigns the node's rooms to other room managers (incrementing each room's epoch), and commits the change to the log.
- **Raft leader failure:** the followers elect a new leader, which then reassigns the dead node's rooms. Room managers keep working during the election, because heartbeats and joins do not require a leader.
- **Host loses its room manager:** the host's heartbeats fail, so it connects to another server node, asks for the address of its new room manager, and opens a connection to it. The server never connects to the host.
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
    participant RM as Room manager
    participant RL as Raft leader

    C->>LB: CreateRoom(capacity, public)
    LB->>RM: Forward (manager with fewest rooms)
    RM->>RM: Make room code + key, hash key
    RM->>RL: Propose entry
    RL->>RL: Room code unique? Commit
    RL-->>RM: Committed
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
    participant OM as Old manager (node 1)
    participant RL as Raft leader
    participant NM as New manager (node 3)
    participant H as Host

    Note over OM: Crashes
    H-xOM: Heartbeat fails
    RL->>RL: Detects heartbeat timeout
    RL->>NM: Reassign room, epoch + 1 (committed via Raft log)
    rect rgba(216, 90, 48, 0.15)
        H->>RL: Who manages my room? (any server node can answer)
        RL-->>H: Node 3, epoch 2
        H->>NM: Connect + heartbeat (room key)
    end
    NM->>NM: Verify room key hash
```


## 6. Prototype scope

| Component | Prototype |
|---|---|
| Single room manager (one server, no Raft), room table, host heartbeats | Implemented |
| Raft cluster (3 server nodes on separate machines) | Design only |
| Room manager failover | Design only |
| P2P room with CRDT and Bully host election | Implemented |
| Load balancer and multiple load balancers | Design only |
| Groups for very large rooms | Design only |
| NAT traversal | Design only |

## 7. Open questions

- **Load balancer redundancy:** how to run several load balancers without a single point of failure: DNS round robin, geo DNS, or active/passive failover?
