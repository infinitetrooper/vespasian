"""A pool of long-lived engine/src/teambuilder/service.js processes (docs/team-builder-plan.md 3.5).

    with NodePool(processes=None) as pool:        # default: one per CPU core
        pool.validate(teams) -> [{"ok", "packed", "problems", "outside_judge_pool"}]
        pool.export(packed) -> [Showdown export text]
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "engine" / "src" / "teambuilder" / "service.js"
CHUNK = 64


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

    def _map(self, op: str, field: str, items: list, chunk: int = CHUNK) -> list[tuple[dict, bytes]]:
        """The items cut into chunks, one request each, replies in order."""
        requests = []
        for i in range(0, len(items), chunk):
            self._next_id += 1
            requests.append({"op": op, "id": self._next_id, field: items[i:i + chunk]})
        return list(self._threads.map(self._ask, requests))

    def _results(self, op: str, field: str, items: list) -> list:
        return [r for reply, _ in self._map(op, field, items) for r in reply["results"]]

    def validate(self, teams: list[dict]) -> list[dict]:
        return self._results("validate", "teams", teams)

    def export(self, packed: list[str]) -> list[str]:
        return self._results("export", "teams", packed)

    def import_texts(self, texts: list[str]) -> list[dict]:
        return self._results("import", "texts", texts)
