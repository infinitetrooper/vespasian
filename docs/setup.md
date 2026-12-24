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
| git | any | |

Setup never installs or updates any of these. It tells you which one is missing. Python 3.15 is the exception: uv
downloads it if you don't have it.

You also need the network for the first setup, and about 6 GB of disk on Linux (most of it is PyTorch; not measured on a Mac).

## Set up

```sh
uv sync
uv run python -m vespasian.ops.bootstrap
```

The second command does these steps in order and skips whatever is already in place, so it is safe to run again:

1. Installs the Node packages, Showdown among them, at the versions in `pnpm-lock.yaml`.
2. Downloads the Rust packages in both `Cargo.lock` files into `.cache/cargo`.
3. Builds the damage calculator.
4. Builds the encoder.
5. Fetches Showdown's web client at one fixed commit into `.cache/showdown-client`.

It took about 3 minutes in the Linux container. Add `--with-page` to also build the page you play on. Without it, the
first `play` builds the page. That took under 2 minutes in the container while other work was running. Use `--with-page`
before you run the tests: one of them gives `play` 60 seconds to start, which is not enough for a first page build.

Showdown's web client is licensed under the AGPLv3. It is downloaded to your computer from its own repository, and
is not part of this one.

A training run that is pinned to its own copy of the code is not changed by running setup here, only slowed down while it builds. If
a run without a pin is using this checkout, use a second clone.

## Check

```sh
uv run python -m vespasian.ops.bootstrap --check
```

This changes nothing. It prints what is in place as JSON, lists what is not under `missing`, says why under
`problems`, and exits with 0 only when everything is there. The page counts only if you add `--with-page`.

## If something goes wrong

- **A step fails.** Fix what the message names and run the same command again. It continues from that step.
- **The web client is at another commit, or has changed files.** Setup does not touch a folder it finds there. Move
  `.cache/showdown-client` away and run setup again.
- **The calculator or encoder is another build than the source.** Its source changed after it was built. Run setup
  again. If the problem names `calc/manifest.json`, the calculator's own source was changed, and it has to pass its
  checks again before the bot will use it (`docs/verification/phase-3.md`).
- **`tests/phase3/test_hygiene.py` reports `encoder/target/.rustc_info.json`.** This happens when Rust came from
  rustup: cargo writes the toolchain's name into its own build folder. It is not a fault in your setup.

## Playing a model file

Put a downloaded model file (`.safetensors`) in `.cache/models/`, then:

```sh
uv run python -m vespasian.bot play --model-file .cache/models/<name>.safetensors
```

Don't keep it in `runs/`: clean-up deletes everything there. No training folder is needed. The file is checked before
it is used, and is refused if it was made for other inputs or another Showdown version, or if it is damaged.

To make a model file from your own training run's best version:

```sh
uv run python -m vespasian.league.export --league <run folder>
```

It goes to `.cache/models/vespasian-V<n>.safetensors`. A file that is already there is not overwritten.
