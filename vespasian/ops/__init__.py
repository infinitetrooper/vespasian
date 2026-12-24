"""Phase 7: around-the-clock robustness (docs/verification/phase-7.md; plan checks 7.1-7.11).

The pieces that keep a multi-week training run alive and visible, built around Phase 6's league loop
(vespasian/league/loop.py) and behind interfaces, so Phase 5's real trainer can be swapped in later:

    ckpt.py        7.1   crash-safe rolling checkpoints: one file + a checksum sidecar, the 3 newest valid kept
    resume.py      7.2   every field a resume must restore, read from live objects, and their comparison
    runcfg.py      7.9   the one run configuration file, its hash (lock files included) and the run history
    pin.py         -     a run's own copy of the code at the commit it was launched from
    supervisor.py  7.4   restarts the run with back-off; stops with an alert after 5 crashes in 10 minutes
    procs.py       7.3   heartbeat file, process roles, "is this process one we started?" before any kill
    killmatrix.py  7.3   the kill matrix: kill -9 each role in turn, measure the recovery, check the gate games
    disk.py        7.7   the 50 GB cap and 10 GB free-disk guard, retention [A13], sampled full game logs
    throughput.py  7.6   the throughput-drop alert (monitoring only)
    audit.py       7.11  the cached-fact audit: caching is off (Phase 3, 3.18), so it proves no cache code loads
    alerts.py      7.5   alert files (the only way a stop or an alert is reported [C26]) and their reader
    codesearch.py  7.5   the code search: no keep-awake command, no notification, no backup outside the project
    status.py      7.5, 7.8  the one-screen `status` command
    monitor.py     7.8   the metrics series and the per-minute sampler (memory, heat)
    launchd.py     7.10  the reboot helper file and its one-line install command (never installed)
    switch.py            moves a stopped, pinned run to a commit with another calculator build, and back
    ctl.py               ./start.sh, ./stop.sh and ./status.sh: resume or launch a run, stop it, show how it is doing
    run.py         (after the parts) the production run command that wires everything together

File formats shared between the parts (each part reads the others' files only in these formats; no part imports
another part's module; docs/verification/phase-7.md, "Contracts between the parts"):

  run_dir/rolling/ckpt-<seq:08d>.pt + ckpt-<seq:08d>.json   (ckpt.py)  sidecar {"format": "vespasian-rolling/1",
      "seq", "sha256", "bytes", "time", "run_time_s", "config_hash"}; valid only if size and sha256 match the file
  run_dir/league.json        (Phase 6's loop; Phase 7 adds "session" to check records and games.jsonl lines)
  run_dir/run-config.json    (runcfg.py)  the run's configuration; "caching": "off" | "on"
  run_dir/code/, run_dir/pin.json   (pin.py)  the launched commit's code and which commit it is;
      while ops/switch.py moves the run, pin.json is its journal instead, and nothing starts
  run_dir/run-history.json   (runcfg.py)  {"segments": [{"n", "config_hash", "started", "reason", ...}]}
  run_dir/heartbeat.json     (procs.py)   {"pid", "session", "time", "phase", "updates", "eval_done", ...}
  run_dir/roles.json         (procs.py)   {"node_worker": [pid...], "inference": [pid], "trainer": [pid],
                                           "gate_runner": [pid], "time"}
  run_dir/supervisor.jsonl   (supervisor.py)  one event per line {"event", "time", "pid", "code", "delay_s", ...}
  run_dir/alerts/*.json      (alerts.py)  {"format": "vespasian-alert/1", "kind", "stop", "time", "utc",
                                           "message", "data"}; also Phase 6's nan-guard-*.json and Phase 1's
                                           draw-rate-alert-*.json
  run_dir/metrics/<series>.jsonl  (monitor.py)  {"series", "step", "session", "t", "value"}

Exit codes of the run command (procs.py): 0 finished, 3 stopped on purpose (plateau, disk pause, a cached-fact
difference, a refused configuration: the supervisor never restarts it), anything else a crash.
"""
