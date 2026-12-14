"""
Performance measurements of the prototype on ONE machine (all nodes on 127.0.0.x).

    uv run python -m scripts.measure_performance [--players 3] [--repeat 5] [--out results.json]

Starts one room-manager process and one headless player process per player
(scripts/perf_player.py), runs the scenarios below and prints a summary table.
All processes share the machine's monotonic clock, so one-way latencies are exact.

Scenarios
  latency      one player types 200 letters, 20 ms apart: time until each other player has it
  throughput   one player writes 2000 letters as fast as it can / all players at once
  conflict     all players write the same square at the same moment, 100 times: convergence
  join         a new player joins a room whose board is full: time until it is in the room
  failover     the host crashes (kill -9), freezes (kill -STOP) or leaves: time until a
               new host is elected and registered with the room manager
"""

import argparse
import asyncio
import json
import os
import signal
import statistics
import sys
import time

SERVER = "127.0.0.1:9100"
PY = [sys.executable, "-u"]


class Player:
    def __init__(self, index):
        self.address = f"127.0.0.{10 + index}:8765"
        self.events = []
        self.proc = None
        self._waiters = []

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(
            *PY, "-m", "scripts.perf_player", self.address, SERVER, f"p{self.address}",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        asyncio.get_running_loop().create_task(self._read())
        await self.wait(lambda e: e["ev"] == "ready")

    async def _read(self):
        while line := await self.proc.stdout.readline():
            event = json.loads(line)
            self.events.append(event)
            for predicate, future in list(self._waiters):
                if not future.done() and predicate(event):
                    future.set_result(event)

    async def wait(self, predicate, timeout=40, since=0):
        for event in self.events[since:]:
            if predicate(event):
                return event
        future = asyncio.get_running_loop().create_future()
        self._waiters.append((predicate, future))
        return await asyncio.wait_for(future, timeout)

    def send(self, **cmd):
        self.proc.stdin.write((json.dumps(cmd) + "\n").encode())

    def kill(self, sig=signal.SIGKILL):
        if self.proc.returncode is None:
            os.kill(self.proc.pid, sig)


async def start_server():
    proc = await asyncio.create_subprocess_exec(
        *PY, "-m", "src.server.main", SERVER,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    await asyncio.sleep(1.0)
    return proc


async def make_room(n, first_index=0):
    """n players in one room; players[0] created it and is the host (player id 0)."""
    players = [Player(first_index + i) for i in range(n)]
    await asyncio.gather(*(p.start() for p in players))
    players[0].send(cmd="create", capacity=max(n + 1, 3))
    code = (await players[0].wait(lambda e: e["ev"] == "created"))["code"]
    for p in players[1:]:
        p.send(cmd="join", code=code)
        await p.wait(lambda e: e["ev"] in ("joined", "error"))
    await asyncio.sleep(0.5)                     # let HELLO / GRID_SNAPSHOT settle
    return players, code


async def close(players):
    for p in players:
        p.kill()
    await asyncio.gather(*(p.proc.wait() for p in players))


async def dumps(players):
    marks = [len(p.events) for p in players]
    for p in players:
        p.send(cmd="dump")
    return [await p.wait(lambda e: e["ev"] == "dump", since=m) for p, m in zip(players, marks)]


def summary(values_ms):
    values_ms = sorted(values_ms)
    p95 = values_ms[min(len(values_ms) - 1, int(0.95 * len(values_ms)))]
    return {"n": len(values_ms), "mean": statistics.mean(values_ms),
            "median": statistics.median(values_ms), "p95": p95, "max": values_ms[-1]}


def deliveries(writers, receivers):
    """One-way latencies (ms) of every letter from a writer to each other player."""
    sent = {(e["pid"], e["lamport"]): e["t"] for w in writers for e in w.events if e["ev"] == "sent"}
    lat, last = [], 0
    for r in receivers:
        for e in r.events:
            if e["ev"] == "recv" and (e["pid"], e["lamport"]) in sent and e["by"] != e["pid"]:
                lat.append((e["t"] - sent[(e["pid"], e["lamport"])]) / 1e6)
                last = max(last, e["t"])
    return lat, sent, last


async def scenario_latency(n):
    players, _ = await make_room(n)
    writer = players[1]
    writer.send(cmd="burst", n=200, interval=0.02)
    await writer.wait(lambda e: e["ev"] == "burst_done")
    await asyncio.sleep(1)
    lat, _, _ = deliveries([writer], players)
    converged = len({d["digest"] for d in await dumps(players)}) == 1
    await close(players)
    return {"latency_ms": summary(lat), "converged": converged}


async def scenario_throughput(n, all_write):
    players, _ = await make_room(n)
    writers = players if all_write else [players[1]]
    count = 2000
    for w in writers:
        w.send(cmd="burst", n=count, interval=0)
    for w in writers:
        await w.wait(lambda e: e["ev"] == "burst_done", timeout=120)
    await asyncio.sleep(2)
    lat, sent, last = deliveries(writers, players)
    first = min(sent.values())
    expected = len(sent) * (n - 1)
    seconds = (last - first) / 1e9
    converged = len({d["digest"] for d in await dumps(players)}) == 1
    await close(players)
    return {"updates_written": len(sent), "deliveries": len(lat), "expected": expected,
            "seconds": seconds, "deliveries_per_s": len(lat) / seconds,
            "updates_per_s": len(sent) / seconds,
            "latency_ms": summary(lat), "converged": converged}


async def scenario_conflict(n, rounds=100):
    players, _ = await make_room(n)
    for i in range(rounds):
        for j, p in enumerate(players):
            p.send(cmd="write", cell=[0, 0], letter=chr(ord("A") + (i * n + j) % 26))
        await asyncio.sleep(0.01)
    await asyncio.sleep(1.5)
    digests = [d["digest"] for d in await dumps(players)]
    await close(players)
    return {"rounds": rounds, "converged": len(set(digests)) == 1}


async def scenario_join(n):
    players, code = await make_room(n)
    players[1].send(cmd="burst", n=19, interval=0)            # fill every white square
    await players[1].wait(lambda e: e["ev"] == "burst_done")
    await asyncio.sleep(0.5)
    joiner = Player(50)
    await joiner.start()
    joiner.send(cmd="join", code=code)
    ev = await joiner.wait(lambda e: e["ev"] in ("joined", "error"))
    await asyncio.sleep(0.5)
    converged = len({d["digest"] for d in await dumps(players + [joiner])}) == 1
    await close(players + [joiner])
    return {"join_ms": (ev["t"] - ev["start"]) / 1e6, "snapshot_cells": ev.get("snapshot"),
            "converged": converged}


async def scenario_failover(n, how):
    players, _ = await make_room(n)
    host, rest = players[0], players[1:]
    marks = [len(p.events) for p in rest]
    t0 = time.monotonic_ns()
    if how == "crash":
        host.kill(signal.SIGKILL)
    elif how == "freeze":
        host.kill(signal.SIGSTOP)
    else:
        host.send(cmd="leave")
    try:
        # A player may hear COORDINATOR from the new host before it notices the old
        # host itself, so the old host is matched by id (0), not by "was_host".
        detect = [await p.wait(lambda e: e["ev"] == "peer_left" and e["peer"] == 0, since=m)
                  for p, m in zip(rest, marks)]
        elected = [await p.wait(lambda e: e["ev"] == "host" and e["host"] != 0, since=m)
                   for p, m in zip(rest, marks)]
        new_host = rest[0]
        registered = await new_host.wait(lambda e: e["ev"] == "registered", since=marks[0])
    finally:
        if how == "freeze":
            host.kill(signal.SIGCONT)
        await close(players)
    ms = lambda t: (t - t0) / 1e6
    return {"detect_ms": [ms(e["t"]) for e in detect],
            "elected_ms": [ms(e["t"]) for e in elected],
            "registered_ms": ms(registered["t"]),
            "election_only_ms": ms(registered["t"]) - min(ms(e["t"]) for e in detect)}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--players", type=int, default=3)
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--out", default="perf_results.json")
    args = ap.parse_args()
    n, reps = args.players, args.repeat

    server = await start_server()
    results = {"players": n, "repeat": reps}
    try:
        results["latency"] = [await scenario_latency(n) for _ in range(reps)]
        results["throughput_one"] = [await scenario_throughput(n, False) for _ in range(reps)]
        results["throughput_all"] = [await scenario_throughput(n, True) for _ in range(reps)]
        results["conflict"] = [await scenario_conflict(n) for _ in range(reps)]
        results["join"] = [await scenario_join(n) for _ in range(reps)]
        for how in ("leave", "crash", "freeze"):
            results[f"failover_{how}"] = [await scenario_failover(n, how) for _ in range(reps)]
    finally:
        server.kill()
        await server.wait()
    with open(args.out, "w") as f:
        json.dump(results, f, indent=1)
    print(json.dumps(results, indent=1)[:4000])


if __name__ == "__main__":
    asyncio.run(main())