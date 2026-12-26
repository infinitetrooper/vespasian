#!/bin/sh
# Play against Vespasian MD V1 on this computer:
#
#   curl -fsSL https://raw.githubusercontent.com/infinitetrooper/vespasian/main/get/md-v1.sh | sh
#
# The first time it gets what is missing, sets the project up and downloads the model; the same line starts it again later.
# Everything goes into one folder, ~/.vespasian (or $VESPASIAN_HOME). It never uses sudo and changes no settings of yours.
# To remove it all, delete that folder. A tool you already have (uv, Node, pnpm, Rust) is used, not replaced.
set -eu

MODEL=MD-V1
REF=main                  # the code this model is played with; a commit once the model is released

REPO=${VESPASIAN_REPO:-https://github.com/infinitetrooper/vespasian.git}
BASE=${VESPASIAN_HOME:-$HOME/.vespasian}
NODE_LINE=22              # newest release of this line
PNPM=11.29.1
UV_MIN=0.14.0

say() { printf '%s\n' "$*"; }
stop() { say "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }
at_least() {  # at_least WANTED HAVE: both like 22.18.0
	[ "$(printf '%s\n%s\n' "$1" "$2" | sort -t. -k1,1n -k2,2n -k3,3n | head -n 1)" = "$1" ]
}
get() { curl -fsSL --retry 3 "$1" -o "$2" || stop "Could not download $1"; }
sha256() { if has sha256sum; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1; }

check_computer() {
	case "$(uname -s) $(uname -m)" in
		"Darwin arm64")
			NODE_OS=darwin-arm64
			if ! xcode-select -p >/dev/null 2>&1; then
				xcode-select --install >/dev/null 2>&1 || true
				stop "Your Mac needs Apple's command line tools first. A window should have opened: click Install, wait for it to finish, and run this again."
			fi ;;
		"Linux x86_64") NODE_OS=linux-x64 ;;
		*) stop "This runs on a Mac with an M chip and on 64-bit Intel or AMD Linux. This computer is $(uname -s) $(uname -m)." ;;
	esac
	for t in curl git cc tar; do
		has "$t" || stop "$t is missing. On Ubuntu or Debian: sudo apt install curl git build-essential"
	done
}

get_tools() {
	TOOLS=$BASE/tools
	mkdir -p "$TOOLS"
	export UV_CACHE_DIR="$BASE/cache/uv" UV_PYTHON_INSTALL_DIR="$BASE/tools/python"
	export npm_config_cache="$BASE/cache/npm" npm_config_store_dir="$BASE/cache/pnpm"
	export NODE_COMPILE_CACHE="$BASE/cache/node"
	export XDG_STATE_HOME="$BASE/cache/state"            # where pnpm notes its last look for an update
	PATH=$TOOLS/uv:$TOOLS/node/bin:$TOOLS/pnpm/bin:$PATH
	if [ -x "$TOOLS/cargo/bin/cargo" ] || ! has cargo || ! has rustc; then
		export RUSTUP_HOME="$TOOLS/rustup" CARGO_HOME="$TOOLS/cargo"
		PATH=$CARGO_HOME/bin:$PATH
	fi
	export PATH
	TMP=$(mktemp -d "$BASE/tmp.XXXXXX")
	trap 'rm -rf "$TMP"' EXIT
	if ! has uv || ! at_least "$UV_MIN" "$(uv --version | cut -d ' ' -f 2)"; then
		say "Getting uv, which brings Python"
		get https://astral.sh/uv/install.sh "$TMP/uv.sh"
		UV_UNMANAGED_INSTALL="$TOOLS/uv" sh "$TMP/uv.sh" >/dev/null 2>"$TMP/log" || { cat "$TMP/log" >&2; stop "uv could not be installed"; }
	fi
	if ! has node || ! at_least 22.18.0 "$(node --version | tr -d v)"; then
		say "Getting Node"
		get "https://nodejs.org/dist/latest-v$NODE_LINE.x/SHASUMS256.txt" "$TMP/sums"
		line=$(grep -- "-$NODE_OS.tar.gz\$" "$TMP/sums") || stop "nodejs.org has no Node for $NODE_OS"
		get "https://nodejs.org/dist/latest-v$NODE_LINE.x/${line##* }" "$TMP/node.tar.gz"
		[ "$(sha256 "$TMP/node.tar.gz")" = "${line%% *}" ] || stop "Node came down damaged: run this again"
		mkdir -p "$TOOLS/node"
		tar -xzf "$TMP/node.tar.gz" -C "$TOOLS/node" --strip-components 1
	fi
	if ! has pnpm || ! at_least 10.28.0 "$(pnpm --version)"; then
		say "Getting pnpm"
		npm install --global --prefix "$TOOLS/pnpm" "pnpm@$PNPM" >"$TMP/log" 2>&1 || { cat "$TMP/log" >&2; stop "pnpm could not be installed"; }
	fi
	if ! has cargo || ! has rustc; then
		say "Getting Rust"
		get https://sh.rustup.rs "$TMP/rust.sh"
		sh "$TMP/rust.sh" -y --no-modify-path --profile minimal >"$TMP/log" 2>&1 || { cat "$TMP/log" >&2; stop "Rust could not be installed"; }
	fi
	rm -rf "$TMP"
	trap - EXIT
}

get_code() {
	CODE=$BASE/$(printf %s "$MODEL" | tr '[:upper:]' '[:lower:]')
	if [ ! -d "$CODE/.git" ]; then
		git init -q "$CODE"
		git -C "$CODE" remote add origin "$REPO"
	fi
	if [ "$(git -C "$CODE" rev-parse -q --verify HEAD 2>/dev/null)" != "$REF" ]; then
		say "Getting the project's code"
		if git -C "$CODE" fetch -q --depth 1 origin "$REF"; then
			git -C "$CODE" -c advice.detachedHead=false checkout -q FETCH_HEAD
		elif [ -x "$CODE/play.sh" ]; then
			say "GitHub cannot be reached: using the code that is already here."
		else
			stop "Could not download the code from $REPO"
		fi
	fi
}

main() {
	check_computer
	[ -d "$BASE/tools" ] || say "Vespasian $MODEL goes into $BASE. The first time takes several minutes."
	get_tools
	get_code
	exec "$CODE/play.sh" "$MODEL" "$@"
}

main "$@"             # last, so a download that broke off runs nothing
