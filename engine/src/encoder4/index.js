'use strict';
// Loads the Phase 4 encoder in Rust: the napi-rs add-on built from encoder/ (python -m vespasian.rsenc.build), which
// runs inside the calling Node process (a game worker), next to the fact calculator (decisions.md, "Phase 4 encoder in
// Rust, inside the game workers"; docs/verification/phase-4.md, "Rust encoder"; check 4.28). The Python encoder
// (vespasian/encoder) is the answer key: the arrays are byte-identical to Encoder4's.
//
//   load({root = ROOT, addonPath = DEFAULT_ADDON, expectBuildHash = <the source tree's>, fresh = false}) -> enc
//     One handle per process for each (root, add-on) (fresh: a new one, not cached). Checks, in this order; the
//     first failure throws EncoderLoadError with .code:
//       'ADDON'   the add-on file is missing or cannot be loaded (the message names the path);
//       'BUILD'   the add-on's embedded build hash is not expectBuildHash (by default the source tree's,
//                 engine/src/encoder4/buildhash.js): a stale add-on is refused;
//       'TABLES'  the add-on refuses the tables under root (vespasian/encoder/schema.json: another schema version or
//                 layout; data/dictionary.json or the description rows failing their checksums or link).
//   enc.info -> {schemaSha256, schemaVersion, wireVersion, dictionarySha256, buildHash}
//   enc.encodeText(obs4Json, optsJson, factsJson | null, hideNames) -> Buffer   the wire block (throws on a position
//       the Python encoder would refuse); factsJson replaces obs4's own facts, as Python's obs4["facts"] = facts
//   enc.encode(obs4, opts, {facts: text | null, hideNames}) -> Buffer          the same from objects
//   enc.encodeTimed(...)  encodeText, also counting the call and its nanoseconds; enc.encodeTake() -> {calls, ns}
//       since the last take (the worker's stats)
//   enc.hidesNames(gameSeed (integer number | bigint | decimal string), purpose) -> bool   vespasian/encoder/names.py
//   EncoderLoadError, DEFAULT_ADDON, ROOT

const fs = require('node:fs');
const path = require('node:path');
const {buildHash: sourceBuildHash} = require('./buildhash');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const DEFAULT_ADDON = path.join(ROOT, 'encoder/target/release/vespasian_encoder.node');

class EncoderLoadError extends Error {
	constructor(code, message) {
		super(`Rust encoder not loaded (${code}): ${message}`);
		this.name = 'EncoderLoadError';
		this.code = code;
	}
}

const handles = new Map();

function seedText(s) {
	if (typeof s === 'bigint') return s.toString();
	if (typeof s === 'number') {
		if (!Number.isSafeInteger(s)) throw new Error(`hidesNames: game seed ${s} is not a safe integer`);
		return String(s);
	}
	if (typeof s === 'string' && /^\s*-?\d+\s*$/.test(s)) return s.trim();
	throw new Error(`hidesNames: game seed ${s} is not an integer`);
}

function makeHandle(addon, inst) {
	const info = Object.freeze(JSON.parse(inst.info()));
	return {
		binding: 'napi-rs',
		info,
		encodeText: (obs4, opts, facts, hideNames) => inst.encode(obs4, opts, facts === undefined ? null : facts, !!hideNames),
		encodeTimed: (obs4, opts, facts, hideNames) => inst.encodeTimed(obs4, opts, facts === undefined ? null : facts,
			!!hideNames),
		encode(obs4, opts, {facts = null, hideNames = false} = {}) {
			return inst.encode(JSON.stringify(obs4), JSON.stringify(opts), facts, !!hideNames);
		},
		encodeTake() {
			const [calls, ns] = inst.encodeTake();
			return {calls, ns};
		},
		hidesNames: (seed, purpose) => addon.hidesNames(seedText(seed), String(purpose)),
	};
}

function load({root = ROOT, addonPath = DEFAULT_ADDON, expectBuildHash = null, fresh = false} = {}) {
	const key = `${path.resolve(root)}\0${path.resolve(addonPath)}\0${expectBuildHash || ''}`;
	if (!fresh && handles.has(key)) return handles.get(key);
	if (!fs.existsSync(addonPath)) {
		throw new EncoderLoadError('ADDON', `the add-on ${addonPath} does not exist (build it with python -m vespasian.rsenc.build)`);
	}
	let addon;
	try {
		// eslint-disable-next-line import/no-dynamic-require
		addon = require(addonPath);
	} catch (e) {
		throw new EncoderLoadError('ADDON', `the add-on ${addonPath} could not be loaded: ${e.message}`);
	}
	const want = expectBuildHash || sourceBuildHash(ROOT);
	if (addon.buildHash() !== want) {
		throw new EncoderLoadError('BUILD', `the add-on ${addonPath} is build ${addon.buildHash()}, but the source tree ` +
			`is build ${want}; rebuild with python -m vespasian.rsenc.build`);
	}
	let inst;
	try {
		inst = new addon.Encoder(path.resolve(root));
	} catch (e) {
		throw new EncoderLoadError('TABLES', `the encoder refused the tables under ${root}: ${e.message}`);
	}
	const h = makeHandle(addon, inst);
	if (!fresh) handles.set(key, h);
	return h;
}

module.exports = {load, EncoderLoadError, DEFAULT_ADDON, ROOT};
