# Setting up

From a fresh clone to a checkout that can play and run its tests.

## What has been tried

Only two machines: a Mac with an M1 chip (where the model is trained) and a Linux x86_64 container (setup, tests and
local games on the CPU, no training). Windows, Intel Macs and Linux on ARM have not been tried.

## What you need first

| Tool | Version | Notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | a recent one | The project needs Python 3.15. uv 0.11.32 does not know the final 3.15 release; 0.14.0 does. If `uv sync` cannot find Python 3.15, update uv. |
| Node | 22.18 or newer | |
| [pnpm](https://pnpm.io/installation) | 10.28 or newer | Tried with 10.28.0 and 11.29.1. Older ones may refuse the lock file. |
| Rust | a recent stable release | `cargo` and `rustc` on your PATH. On a Mac: `brew install rust`. Anywhere else, or if you prefer it: [rustup](https://rustup.rs). |
| clang | any recent one | For the move chooser (`chooser/`). On a Mac it comes with Apple's command line tools: `xcode-select --install`. |
| git | any | |

Setup never installs or updates any of these. It tells you which one is missing (clang apart: without it the
move chooser's build fails). Python 3.15 is the exception: uv downloads it if you don't have it.

You also need the network for the first setup, and about 6 GB of disk on Linux (most of it is PyTorch; not measured on a Mac).

## Set up

```sh
uv sync
uv run python -m vespasian.ops.bootstrap
```

The second command does these steps in order and skips whatever is already in place, so it is safe to run again:

1. Installs the Node packages, Showdown among them, at the versions in `pnpm-lock.yaml`.
2. Downloads the Rust packages of `calc/`, `encoder/` and `battles/` into `.cache/cargo`.
3. Builds the damage calculator.
4. Builds the encoder.
5. Builds the move chooser (`chooser/`, needs `clang`).
6. Builds MD V3's games (`battles/`, with `sim/` and `inputs/` in it).

It took about 3 minutes in the Linux container.

A training run that is pinned to its own copy of the code is not changed by running setup here, only slowed down while it builds. If
a run without a pin is using this checkout, use a second clone.

## Check

```sh
uv run python -m vespasian.ops.bootstrap --check
```

This changes nothing. It prints what is in place as JSON, lists what is not under `missing`, says why under
`problems`, and exits with 0 only when everything is there.

## If something goes wrong

- **A step fails.** Fix what the message names and run the same command again. It continues from that step.
- **The calculator or encoder is another build than the source.** Its source changed after it was built. Run setup
  again. If the problem names `calc/manifest.json`, the calculator's own source was changed, and it has to pass its
  checks again before the bot will use it (`docs/verification/phase-3.md`).
- **`tests/phase3/test_hygiene.py` reports `encoder/target/.rustc_info.json`.** This happens when Rust came from
  rustup: cargo writes the toolchain's name into its own build folder. It is not a fault in your setup.

## Playing a model file

`./play.sh` downloads the published model and plays it on this computer: see [play.md](play.md).

To put a downloaded model file (`.safetensors`) online, move it to `.cache/models/`, then:

```sh
uv run python showdown-live start --model-file .cache/models/<name>.safetensors
```

This puts the bot on Pokémon Showdown. It needs an account and a team first: see [play.md](play.md).

Don't keep it in `runs/`: clean-up deletes everything there. No training folder is needed. The file is checked before
it is used, and is refused if it was made for other inputs or another Showdown version, or if it is damaged.

To make a model file from your own training run's best version:

```sh
uv run python -m vespasian.league.export --league <run folder>
```

It goes to `.cache/models/vespasian-V<n>.safetensors`. A file that is already there is not overwritten.

## Updating Showdown

Showdown is pinned to one commit. A newer commit counts as the same game when everything Regulation M-D uses is the same:
Pokémon, moves, items, abilities, types, natures, conditions, learnsets, and the rules. `engine/tools/showdown_rules.js` boils
that down to one fingerprint, and `data/showdown-rules.json` lists the commits that have been checked. Models made on any
commit with the pin's fingerprint still load.

1. Change the commit in `package.json`, `engine/src/config.js`, `vespasian/config.py`, `models/*.json`, and
   `config/final-run-config.json`, and `showdown-live/showdown_live/local_session.py`, then run `pnpm install`.
2. Run `node engine/tools/showdown_rules.js`, and compare the fingerprint with the old pin's. **If it differs, stop.** The rules
   changed, so older models can't simply be carried over, and the calculator needs a full check.
3. If it is the same, run it again with `--record`.
4. Run `node engine/tools/dict_build.js`, `node engine/tools/calc_gen.js` and `node engine/tools/inputs_gen.js`. Only `calc/data/sources.json` should change.
5. Play the same games on both versions: `node engine/src/harness/showdown_same.js --old <checkout with the old Showdown>`.
6. Check the calculator again and write its manifest: `python -m vespasian.verify.phase3_focused --basis showdown`.
7. Move the Rust engine: [sim/README.md](../sim/README.md#moving-to-another-showdown). Then run setup again, which builds what changed.
