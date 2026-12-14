"""
Many rooms on one room manager at the same time (scalability of the server layer).

    uv run python -m scripts.measure_rooms [--rooms 1 10 25 50 100] [--duration 10] [--rate 5]

For each number of rooms R it starts a fresh room manager and R room processes
(scripts/perf_room.py, 3 players each), then:
  1. all rooms are created and joined at the same moment  -> create / join time at the server
  2. in every room one player types `rate` letters per second for `duration` seconds
     -> latency inside the rooms, convergence, and the room manager's CPU use meanwhile
Everything runs on one machine.
"""

import argparse
import asyncio
import json
import os
import statistics
import sys

SERVER = "127.0.0.1:9200"
PY = [sys.executable, "-u"]
TICKS = os.sysconf("SC_CLK_TCK")


def cpu_seconds(pid):
    """User + system CPU time used so far by a process (Linux /proc)."""
    with open(f"/proc/{pid}/stat") as f:
        fields = f.read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICKS


class RoomProc:
    def __init__(self, number):
        self.number = number
        self.queue = asyncio.Queue()

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(
            *PY, "-m", "scripts.perf_room", SERVER, str(self.number),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        asyncio.get_running_loop().create_task(self._read())
        await self.expect("ready")

    async def _read(self):
        while line := await self.proc.stdout.readline():
            await self.queue.put(json.loads(line))

    async def expect(self, ev, timeout=120):
        while True:
            event = await asyncio.wait_for(self.queue.get(), timeout)
            if event["ev"] == ev:
                return event
            if event["ev"] == "error":
                raise RuntimeError(f"room {self.number}: {event}")

    def send(self, **cmd):
        self.proc.stdin.write((json.dumps(cmd) + "\n").encode())


def stats(values):
    values = sorted(values)
    return {"mean": statistics.mean(values), "p95": values[int(0.95 * (len(values) - 1))],
            "max": values[-1]}


async def run(rooms, duration, rate):
    server = await asyncio.create_subprocess_exec(
        *PY, "-m", "src.server.main", SERVER,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    await asyncio.sleep(1.0)
    procs = [RoomProc(i) for i in range(rooms)]
    try:
        await asyncio.gather(*(p.start() for p in procs))

        for p in procs:                                   # everyone at once
            p.send(cmd="setup")
        setups = await asyncio.gather(*(p.expect("setup") for p in procs))

        cpu_before = cpu_seconds(server.pid)
        for p in procs:
            p.send(cmd="type", duration=duration, rate=rate)
        typed = await asyncio.gather(*(p.expect("typed", timeout=duration + 60) for p in procs))
        cpu_after = cpu_seconds(server.pid)

        for p in procs:
            p.send(cmd="stop")
        await asyncio.gather(*(p.expect("stopped") for p in procs))
    finally:
        for p in procs:
            if p.proc.returncode is None:
                p.proc.kill()
        server.kill()
        await asyncio.gather(server.wait(), *(p.proc.wait() for p in procs))

    window = duration + 1.5
    return {
        "rooms": rooms,
        "players": rooms * 3,
        "create_ms": stats([s["create_ms"] for s in setups]),
        "join_ms": stats([j for s in setups for j in s["join_ms"]]),
        "letters_per_s_total": sum(t["sent"] for t in typed) / duration,
        "deliveries": sum(t["delivered"] for t in typed),
        "expected": sum(t["expected"] for t in typed),
        "latency_mean_ms": statistics.mean(t["mean"] for t in typed),
        "latency_p95_ms": max(t["p95"] for t in typed),
        "converged_rooms": sum(t["converged"] for t in typed),
        "server_cpu_percent": 100 * (cpu_after - cpu_before) / window,
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rooms", type=int, nargs="+", default=[1, 10, 25, 50, 100])
    ap.add_argument("--duration", type=float, default=10)
    ap.add_argument("--rate", type=float, default=5)
    ap.add_argument("--out", default="perf_rooms.json")
    args = ap.parse_args()

    results = []
    for rooms in args.rooms:
        result = await run(rooms, args.duration, args.rate)
        results.append(result)
        print(f"{rooms:4d} rooms | create {result['create_ms']['mean']:7.1f} ms"
              f" (p95 {result['create_ms']['p95']:7.1f}) | join {result['join_ms']['mean']:7.1f} ms"
              f" | latency {result['latency_mean_ms']:.2f} ms (worst room p95 {result['latency_p95_ms']:.2f})"
              f" | converged {result['converged_rooms']}/{rooms}"
              f" | delivered {result['deliveries']}/{result['expected']}"
              f" | server CPU {result['server_cpu_percent']:.1f} %", flush=True)
    with open(args.out, "w") as f:
        json.dump({"duration": args.duration, "rate": args.rate, "runs": results}, f, indent=1)


if __name__ == "__main__":
    asyncio.run(main())