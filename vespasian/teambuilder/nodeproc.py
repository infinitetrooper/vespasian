"""A pool of long-lived engine/src/teambuilder/service.js processes (docs/team-builder-plan.md 3.5).

    with NodePool(processes=None) as pool:        # default: one per CPU core
        pool.validate(teams) -> [{"ok", "packed", "problems", "outside_judge_pool"}]
        pool.export(packed) -> [Showdown export text]
        pool.preview(pairs, seed=0, inputs=None) -> yields lists of (A's block, B's block), in order: the wire blocks both sides see
            at team preview; pairs are (packed A, packed B, shuffle seed or None). A generator, so the reader can work
            while the processes do and the blocks of a million pairs are never in memory together. inputs: the judge's own
            (judge.inputs_of); None: V1's, open sheets
        pool.first_views(pairs) -> yields lists of A's blocks only, for pairs of (packed A, packed B);
            here a team may be any four to six sets, also with the same Pokemon twice
        pool.import_texts(texts) -> [{"ok", "packed", "problems", "team"}]

Work is cut into chunks and shared out; results come back in the order asked. A failed request, or a process that
died, raises NodeError with what the process said. close() stops only the pool's own processes.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import tempfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "engine" / "src" / "teambuilder" / "service.js"
CHUNK = 64
AHEAD = 3                   # preview chunks asked for per process before the first is read


class NodeError(RuntimeError):
    pass


class NodePool:
    def __init__(self, processes: int | None = None):
        n = processes or os.cpu_count() or 1
        self._stderr = [tempfile.TemporaryFile() for _ in range(n)]
        self.processes = [subprocess.Popen(["node", str(SERVICE)], cwd=ROOT, stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=err) for err in self._stderr]
        self._free: queue.Queue = queue.Queue()
        for i in range(n):
            self._free.put(i)
        self._threads = ThreadPoolExecutor(n)
        self._next_id = 0

    def __enter__(self) -> NodePool:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._threads.shutdown()
        for p in self.processes:
            try:
                p.stdin.close()
            except BrokenPipeError:
                pass
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            p.stdout.close()
        for f in self._stderr:
            f.close()

    def _ask(self, request: dict) -> tuple[dict, bytes]:
        """One request to a free process: its reply header and the raw bytes that follow it."""
        i = self._free.get()
        p = self.processes[i]
        try:
            try:
                p.stdin.write(json.dumps(request, separators=(",", ":")).encode() + b"\n")
                p.stdin.flush()
                line = p.stdout.readline()
            except BrokenPipeError:
                line = b""
            if not line:
                code = p.wait()
                self._stderr[i].seek(0)
                said = self._stderr[i].read().decode(errors="replace").strip()[-2000:]
                raise NodeError(f"the team builder's Node service exited with code {code}: {said}")
            reply = json.loads(line)
            if "error" in reply:
                raise NodeError(f"{request['op']}: {reply['error']}")
            if reply["id"] != request["id"]:
                raise NodeError(f"reply {reply['id']} to request {request['id']}")
            return reply, p.stdout.read(sum(reply.get("blocks", ())))
        finally:
            self._free.put(i)

    def _map(self, op: str, field: str, items: list) -> list[tuple[dict, bytes]]:
        """The items cut into chunks, one request each, replies in order."""
        return list(self._threads.map(self._ask, self._requests(op, field, items)))

    def _requests(self, op: str, field: str, items: list, **more):
        for i in range(0, len(items), CHUNK):
            self._next_id += 1
            yield {"op": op, "id": self._next_id, field: items[i:i + CHUNK], **more}

    def _results(self, op: str, field: str, items: list) -> list:
        return [r for reply, _ in self._map(op, field, items) for r in reply["results"]]

    def validate(self, teams: list[dict]) -> list[dict]:
        return self._results("validate", "teams", teams)

    def preview(self, pairs: list[tuple[str, str, int | None]], seed: int = 0, inputs: dict | None = None):
        for blocks in self._previews([{"a": a, "b": b, "shuffle": s} for a, b, s in pairs], seed=seed,
                                     **({"inputs": inputs} if inputs else {})):
            yield list(zip(blocks[0::2], blocks[1::2], strict=True))

    def first_views(self, pairs: list[tuple[str, str]]):
        return self._previews([{"a": a, "b": b, "shuffle": None} for a, b in pairs], sides=["p1"], repeats=True)

    def _previews(self, pairs: list[dict], **more):
        waiting: deque = deque()
        for request in self._requests("preview", "pairs", pairs, **more):
            waiting.append(self._threads.submit(self._ask, request))
            if len(waiting) >= AHEAD * len(self.processes):
                yield self._blocks(*waiting.popleft().result())
        while waiting:
            yield self._blocks(*waiting.popleft().result())

    def not_computed(self, pairs: list[tuple[str, str]]) -> list[int]:
        """Per pair, how many values the calculator leaves out at team preview, both sides' views together."""
        out: list[int] = []
        asked = [{"a": a, "b": b, "shuffle": None} for a, b in pairs]
        for header, _ in self._threads.map(self._ask, self._requests("preview", "pairs", asked, repeats=True, causes=True)):
            n = header["not_computed"]
            out += [x + y for x, y in zip(n[0::2], n[1::2], strict=True)]
        return out

    @staticmethod
    def _blocks(header: dict, raw: bytes) -> list[bytes]:
        blocks, at = [], 0
        for size in header["blocks"]:
            blocks.append(raw[at:at + size])
            at += size
        return blocks

    def export(self, packed: list[str]) -> list[str]:
        return self._results("export", "teams", packed)

    def import_texts(self, texts: list[str]) -> list[dict]:
        return self._results("import", "texts", texts)
