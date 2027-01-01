# Third-party notices

Vespasian's own code is under the [MIT licence](LICENSE). It builds on the work below, which keeps its own licences.

## Material that is part of this repository

| What | Where | Terms |
| --- | --- | --- |
| [Pokémon Showdown](https://github.com/smogon/pokemon-showdown), the simulator | The Rust damage calculator (`calc/`) is a port of its code. The battle engine (`sim/`) is a port of its simulator, made by pikapro-engine (next row). The tables in `calc/data/`, `inputs/data/`, `sim/data/` and `data/dictionary.json` are made from its data. Its random team generator is copied in `engine/src/teamgen/random-sets-2026-12-10/`. | MIT, copyright (c) 2011-2026 Guangcong Luo and other contributors. The full notice is in [LICENSE](LICENSE). |
| [pikapro-engine](https://github.com/spedr/pikapro-engine), a Rust port of Pokémon Showdown's simulator | The battle engine in `sim/` is a copy of its core (commit `bd86e07`), changed and maintained here. Its game data and recorded games come from Pokémon Showdown. | MIT, copyright (c) 2026 The pikapro contributors. The full notice is in [sim/LICENSE-pikapro](sim/LICENSE-pikapro). |
| [sr-randbats9](https://github.com/samhippie/sr-randbats9), a random battles bot | Starting a battle in the middle (`sim/engine/src/setup.rs` and its test) comes from its copy of pikapro-engine (commit `b8c94e8`). | MIT, copyright (c) 2026 Sam. The full notice is in [sim/LICENSE-sr-randbats9](sim/LICENSE-sr-randbats9). |
| [corsix/amx](https://github.com/corsix/amx), a description of Apple's matrix unit | The instruction macros at the top of `chooser/src/half.c` (`OP`, `SET`, `CLR`) follow its `aarch64.h`. | MIT, copyright (c) 2022 Peter Cawley. The full notice is in [chooser/LICENSE-amx](chooser/LICENSE-amx). |
| [Smogon usage statistics](https://www.smogon.com/stats/), September to November 2026 | `data/stats-table.json.gz`, `data/bucket-table.json.gz` | Compiled by Smogon from games on Pokémon Showdown. We found no licence statement for them, and use them with credit. |
| Public replays on [Pokémon Showdown](https://replay.pokemonshowdown.com/), tournament standings on [Limitless](https://play.limitlesstcg.com/) and Smogon usage statistics, read by `vespasian/realteams` | The downloads are not in this repository. The teams made from them (which Pokémon, items, moves and spreads are played together) are in `data/packs/md-v2/`, and MD V2 and MD V3 train on them: [docs/realistic-teams.md](docs/realistic-teams.md). | Players' public games and team lists, and Smogon's statistics; no licence statement found. Used as facts about what is played, with credit. |
| [Qwen3-Embedding-8B](https://huggingface.co/Qwen/Qwen3-Embedding-8B) | `data/desc-vectors.npy` is this model's output for Showdown's text descriptions. The model itself is not included. | Apache 2.0 |

Pokémon and all related names are trademarks of Nintendo, Creatures Inc. and GAME FREAK inc. This is an unofficial fan
project. It is not affiliated with or endorsed by them, Smogon or Pokémon Showdown.

## Python packages (direct)

| Package | Version | Licence |
| --- | --- | --- |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| pytest | 9.2.0 | MIT |
| torch | 2.15.0 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND ISC AND MIT AND Zlib |

## Rust packages

| Package | Version | Licence |
| --- | --- | --- |
| bitflags | 2.13.2 | MIT OR Apache-2.0 |
| block-buffer | 0.10.4 | MIT OR Apache-2.0 |
| cfg-if | 1.0.5 | MIT OR Apache-2.0 |
| convert_case | 0.12.0 | MIT |
| cpufeatures | 0.2.17 | MIT OR Apache-2.0 |
| crypto-common | 0.1.7 | MIT OR Apache-2.0 |
| ctor | 1.0.14 | Apache-2.0 OR MIT |
| digest | 0.10.7 | MIT OR Apache-2.0 |
| futures | 0.3.34 | MIT OR Apache-2.0 |
| futures-channel | 0.3.34 | MIT OR Apache-2.0 |
| futures-core | 0.3.34 | MIT OR Apache-2.0 |
| futures-executor | 0.3.34 | MIT OR Apache-2.0 |
| futures-io | 0.3.34 | MIT OR Apache-2.0 |
| futures-macro | 0.3.34 | MIT OR Apache-2.0 |
| futures-sink | 0.3.34 | MIT OR Apache-2.0 |
| futures-task | 0.3.34 | MIT OR Apache-2.0 |
| futures-util | 0.3.34 | MIT OR Apache-2.0 |
| generic-array | 0.14.7 | MIT |
| itoa | 1.0.19 | MIT OR Apache-2.0 |
| libc | 0.2.191 | MIT OR Apache-2.0 |
| libloading | 0.9.1 | ISC |
| link-section | 0.19.4 | Apache-2.0 OR MIT |
| memchr | 2.8.4 | Unlicense OR MIT |
| napi | 3.17.0 | MIT |
| napi-build | 2.7.0 | MIT |
| napi-derive | 3.8.0 | MIT |
| napi-derive-backend | 9.0.0 | MIT |
| napi-sys | 3.4.1 | MIT |
| nohash-hasher | 0.2.0 | Apache-2.0 OR MIT |
| pin-project-lite | 0.2.19 | Apache-2.0 OR MIT |
| proc-macro2 | 1.0.107 | MIT OR Apache-2.0 |
| quote | 1.0.47 | MIT OR Apache-2.0 |
| rustc-hash | 2.1.4 | Apache-2.0 OR MIT |
| semver | 1.0.28 | MIT OR Apache-2.0 |
| serde | 1.0.230 | MIT OR Apache-2.0 |
| serde_core | 1.0.230 | MIT OR Apache-2.0 |
| serde_derive | 1.0.230 | MIT OR Apache-2.0 |
| serde_json | 1.0.157 | MIT OR Apache-2.0 |
| sha2 | 0.10.9 | MIT OR Apache-2.0 |
| slab | 0.4.12 | MIT |
| syn | 3.0.10 | MIT OR Apache-2.0 |
| typenum | 1.20.1 | MIT OR Apache-2.0 |
| unicode-ident | 1.0.27 | (MIT OR Apache-2.0) AND Unicode-3.0 |
| unicode-segmentation | 1.14.0 | MIT OR Apache-2.0 |
| version_check | 0.9.5 | MIT/Apache-2.0 |
| windows-link | 0.2.1 | MIT OR Apache-2.0 |
| zmij | 1.0.23 | MIT |

## Node packages

| Package | Version | Licence |
| --- | --- | --- |
| @esbuild/aix-ppc64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/android-arm | 0.25.12 | not installed here (another system's build) |
| @esbuild/android-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/android-x64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/darwin-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/darwin-x64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/freebsd-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/freebsd-x64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-arm | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-ia32 | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-loong64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-mips64el | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-ppc64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-riscv64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-s390x | 0.25.12 | not installed here (another system's build) |
| @esbuild/linux-x64 | 0.25.12 | MIT |
| @esbuild/netbsd-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/netbsd-x64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/openbsd-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/openbsd-x64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/openharmony-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/sunos-x64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/win32-arm64 | 0.25.12 | not installed here (another system's build) |
| @esbuild/win32-ia32 | 0.25.12 | not installed here (another system's build) |
| @esbuild/win32-x64 | 0.25.12 | not installed here (another system's build) |
| @types/node | 18.19.130 | MIT |
| aws-ssl-profiles | 1.1.2 | MIT |
| base64-js | 1.5.1 | MIT |
| better-sqlite3 | 11.10.0 | MIT |
| bindings | 1.5.0 | MIT |
| bl | 4.1.0 | MIT |
| buffer | 5.7.1 | MIT |
| buffer-from | 1.1.2 | MIT |
| chownr | 1.1.4 | ISC |
| cloud-env | 0.2.3 | MIT |
| debug | 3.2.7 | MIT |
| decompress-response | 6.0.0 | MIT |
| deep-extend | 0.6.0 | MIT |
| detect-libc | 2.1.2 | Apache-2.0 |
| docopt | 0.6.2 | MIT |
| end-of-stream | 1.4.5 | MIT |
| esbuild | 0.25.12 | MIT |
| expand-template | 2.0.3 | (MIT OR WTFPL) |
| faye-websocket | 0.11.4 | Apache-2.0 |
| file-uri-to-path | 1.0.0 | MIT |
| fs-constants | 1.0.0 | MIT |
| generate-function | 2.3.1 | MIT |
| get-stdin | 4.0.1 | MIT |
| github-from-package | 0.0.0 | MIT |
| githubhook | 1.9.3 | not stated |
| http-parser-js | 0.5.10 | MIT |
| iconv-lite | 0.4.24 | MIT |
| iconv-lite | 0.7.3 | MIT |
| ieee754 | 1.2.1 | BSD-3-Clause |
| inherits | 2.0.4 | ISC |
| ini | 1.3.8 | ISC |
| is-property | 1.0.2 | MIT |
| lodash.merge | 4.6.2 | MIT |
| long | 5.3.2 | Apache-2.0 |
| lru.min | 1.1.5 | MIT |
| mimic-response | 3.1.0 | MIT |
| minimist | 1.2.8 | MIT |
| mkdirp-classic | 0.5.3 | MIT |
| ms | 2.1.3 | MIT |
| multiline | 1.0.2 | MIT |
| mysql2 | 3.26.6 | MIT |
| napi-build-utils | 2.0.0 | MIT |
| needle | 2.9.1 | MIT |
| node-abi | 3.104.0 | MIT |
| once | 1.4.0 | ISC |
| permessage-deflate | 0.1.7 | Apache-2.0 |
| pg | 8.23.1 | MIT |
| pg-cloudflare | 1.4.1 | MIT |
| pg-connection-string | 2.14.1 | MIT |
| pg-int8 | 1.0.1 | ISC |
| pg-pool | 3.14.0 | MIT |
| pg-protocol | 1.16.1 | MIT |
| pg-types | 2.2.0 | MIT |
| pgpass | 1.0.5 | MIT |
| pokemon-showdown | pinned commit | MIT |
| postgres-array | 2.0.0 | MIT |
| postgres-bytea | 1.0.1 | MIT |
| postgres-date | 1.0.7 | MIT |
| postgres-interval | 1.2.0 | MIT |
| preact | 10.29.8 | MIT |
| preact-render-to-string | 6.8.4 | MIT |
| prebuild-install | 7.1.3 | MIT |
| probe-image-size | 7.5.0 | MIT |
| pump | 3.0.4 | MIT |
| rc | 1.2.8 | (BSD-2-Clause OR MIT OR Apache-2.0) |
| readable-stream | 3.6.2 | MIT |
| safe-buffer | 5.2.1 | MIT |
| safer-buffer | 2.1.2 | MIT |
| sax | 1.6.1 | BlueOak-1.0.0 |
| semver | 7.8.6 | ISC |
| simple-concat | 1.0.1 | MIT |
| simple-get | 4.0.1 | MIT |
| sockjs | 0.3.24 | MIT |
| source-map | 0.6.1 | BSD-3-Clause |
| source-map-support | 0.5.21 | MIT |
| split2 | 4.2.0 | ISC |
| sql-escaper | 1.10.4 | MIT |
| sql-template-strings | 2.2.2 | ISC |
| sqlite | 5.1.1 | MIT |
| string_decoder | 1.4.0 | MIT |
| strip-indent | 1.0.1 | MIT |
| strip-json-comments | 2.0.1 | MIT |
| tar-fs | 2.1.6 | MIT |
| tar-stream | 2.2.0 | MIT |
| ts-chacha20 | 1.2.0 | MIT |
| tunnel-agent | 0.6.0 | Apache-2.0 |
| undici-types | 5.26.5 | MIT |
| util-deprecate | 1.0.2 | MIT |
| uuid | 11.1.1 | MIT |
| websocket-driver | 0.8.3 | Apache-2.0 |
| websocket-extensions | 0.3.0 | Apache-2.0 |
| wrappy | 1.0.2 | ISC |
| xtend | 4.0.2 | MIT |
