"""Teams for the league's training games, made ahead in the background so that the training loop never waits for them.

    TeamSupply(seed_of, fetch, batch=512)
        seed_of(game_no, "team_a" | "team_b") -> the team's seed; fetch(seeds, first_game) -> {seed: packed
        team}, for the batch of games that starts at first_game
    .get(game_no, what) -> packed team
    .waits  how often get() had to wait (once at the start and after a restart; more means the batches are too small)
    .wait_s for how many seconds in all

A team is a pure function of its seed (check 4.6) and of the packs its batch of games draws from (teampool.py keeps
those), and the seeds come from the game's number, so when a team is made changes no game. Batches are [k * batch, (k + 1) * batch) games; the next one is started in one background thread (which
runs one helper process) as soon as a game of the current one is asked for. A failure there is raised at the next get().
"""
from __future__ import annotations

import concurrent.futures
import time

WHAT = ("team_a", "team_b")


class TeamSupply:
    def __init__(self, seed_of, fetch, batch: int = 512) -> None:
        if int(batch) < 1:
            raise ValueError(f"batch must be at least 1, got {batch}")
        self.seed_of, self.fetch, self.batch = seed_of, fetch, int(batch)
        self.teams: dict = {}                # batch number -> {(game_no, what): packed team}
        self._ahead: dict = {}               # batch number -> Future
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="teams")
        self.waits, self.wait_s = 0, 0.0

    def _make(self, k: int) -> dict:
        keys = [(i, w) for i in range(k * self.batch, (k + 1) * self.batch) for w in WHAT]
        seeds = {key: int(self.seed_of(*key)) for key in keys}
        made = self.fetch(sorted(set(seeds.values())), k * self.batch)
        return {key: made[s] for key, s in seeds.items()}

    def get(self, game_no: int, what: str) -> str:
        k = int(game_no) // self.batch
        if k not in self.teams:
            fut, t0 = self._ahead.pop(k, None), time.perf_counter()
            self.waits += fut is None or not fut.done()
            self.teams[k] = self._make(k) if fut is None else fut.result()
            self.wait_s += time.perf_counter() - t0
            for old in [x for x in self.teams if x not in (k - 1, k)]:
                del self.teams[old]
            for old in [x for x in self._ahead if x != k + 1]:       # a restart moved the game number
                self._ahead.pop(old).cancel()
        if k + 1 not in self._ahead and k + 1 not in self.teams:
            self._ahead[k + 1] = self._pool.submit(self._make, k + 1)
        return self.teams[k][(int(game_no), what)]

    def seeds(self) -> list:
        """The seeds of the teams held now."""
        return [int(self.seed_of(*key)) for batch in self.teams.values() for key in batch]

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._ahead.clear()


__all__ = ["TeamSupply", "WHAT"]
