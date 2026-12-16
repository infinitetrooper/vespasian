'use strict';
// Test machinery for the Rust encoder (docs/verification/phase-4.md, "Rust encoder"; check 4.28b): runs positions
// through the Rust path (engine/src/encoder4, the napi-rs add-on built from encoder/) so the Python tests can compare
// the arrays Python would receive with the Python answer key (vespasian.encoder.Encoder4). Never part of the
// decision path.
//
//   node engine/tools/encoder_rs.js info [--root DIR]
//       one JSON line: the encoder's info ({schemaSha256, schemaVersion, wireVersion, dictionarySha256, buildHash});
//       exit 2 with the reason on stderr if the encoder refuses to load (missing add-on, stale build, bad tables)
//   node engine/tools/encoder_rs.js filter [--hide]
//       reads JSON lines on stdin; every object in a line that has obs4 and opts (the line itself, or its a, b, p1,
//       p2) gains `rs` (the wire block, base64) or `rs_error` (the encoder's refusal); writes the lines to stdout.
//       Facts: obs4's own `facts` (as positions4.js writes them). --hide: names hidden in every position.
//   node engine/tools/encoder_rs.js scenarios <dir> [<dir> ...]
//       plays every scripted scenario (*.json, sorted) of each folder (positions4.js's scenarioPosition) and writes
//       one line per file {file, obs4, opts, meta, rs | rs_error}
//   node engine/tools/encoder_rs.js hides < seeds
//       one decimal game seed per stdin line; writes one line per seed: <seed> TAB <training: 1|0> TAB
//       <evaluation: 1|0>
//   node engine/tools/encoder_rs.js teams --count N --seed S
//       N packed teams from the Phase 4 generator (engine/src/teamgen, seed S), one per line (check 4.28d's games)
//   node engine/tools/encoder_rs.js shuffled < lines
//       one JSON line {teams: {p1, p2} (packed), seed} per stdin line; writes one line per input: {p1, p2}, each side's
//       team after the worker's per-game shuffle (engine/src/shuffle.js gameShuffle) as [[move id, ...] per Pokémon]
//       in team order (check 4.28d: the shuffle ran before the encoder saw the game)
// The encoder is given exactly what the worker gives it: obs4 and opts as JSON text (JSON.stringify), the facts as
// the calculator's JSON text.

const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');

function encoder(root) {
	let mod;
	try {
		mod = require('../src/encoder4');
	} catch (e) {
		if (e.code === 'MODULE_NOT_FOUND') {
			throw Object.assign(new Error(`the Rust encoder is not built: ${e.message.split('\n')[0]}`), {exit: 2});
		}
		throw e;
	}
	try {
		return mod.load(root ? {root} : {});
	} catch (e) {
		throw Object.assign(new Error(`the Rust encoder refused to load: ${e.message}`), {exit: 2});
	}
}

function encodeRow(enc, obj, hide) {
	const obs4 = obj.obs4;
	const facts = obs4.facts === undefined ? null : JSON.stringify(obs4.facts);
	const bare = {...obs4, facts: null};
	try {
		obj.rs = enc.encodeText(JSON.stringify(bare), JSON.stringify(obj.opts), facts, hide).toString('base64');
	} catch (e) {
		obj.rs_error = String(e.message || e);
	}
}

function filter(enc, hide) {
	const lines = fs.readFileSync(0, 'utf8').split('\n');
	for (const raw of lines) {
		if (!raw.trim()) continue;
		const row = JSON.parse(raw);
		const targets = [row, row.a, row.b, row.p1, row.p2].filter(x => x && x.obs4 && x.opts);
		if (!targets.length) throw new Error('filter: a line without obs4 and opts');
		for (const t of targets) encodeRow(enc, t, hide);
		process.stdout.write(`${JSON.stringify(row)}\n`);
	}
}

function scenarios(enc, dirs) {
	const {scenarioPosition} = require('./positions4');
	for (const d of dirs) {
		const files = fs.readdirSync(d).filter(f => f.endsWith('.json')).sort();
		for (const f of files) {
			const file = path.join(d, f);
			const row = {file: path.relative(ROOT, path.resolve(file)), ...scenarioPosition(file)};
			encodeRow(enc, row, false);
			process.stdout.write(`${JSON.stringify(row)}\n`);
		}
	}
}

function hides(enc) {
	for (const raw of fs.readFileSync(0, 'utf8').split('\n')) {
		const s = raw.trim();
		if (!s) continue;
		const t = enc.hidesNames(s, 'training') ? 1 : 0;
		const e = enc.hidesNames(s, 'evaluation') ? 1 : 0;
		process.stdout.write(`${s}\t${t}\t${e}\n`);
	}
}

function teams(count, seed) {
	const {Teams} = require('pokemon-showdown');
	const {TeamGenerator} = require('../src/teamgen');
	const gen = new TeamGenerator({seed});
	for (let i = 0; i < count; i++) {
		const t = gen.next();
		const team = t && t.team ? t.team : t;
		process.stdout.write(`${typeof team === 'string' ? team : Teams.pack(team)}\n`);
	}
}

function shuffled() {
	const {Teams, Dex} = require('pokemon-showdown');
	const {gameShuffle} = require('../src/shuffle');
	const moves = packed => Teams.unpack(packed).map(set => set.moves.map(m => Dex.moves.get(m).id));
	for (const raw of fs.readFileSync(0, 'utf8').split('\n')) {
		if (!raw.trim()) continue;
		const {teams: t, seed} = JSON.parse(raw);
		const sh = gameShuffle(t, seed);
		process.stdout.write(`${JSON.stringify({p1: moves(sh.p1), p2: moves(sh.p2)})}\n`);
	}
}

function main(argv) {
	const [cmd, ...rest] = argv;
	const flag = k => rest.includes(`--${k}`);
	const opt = k => {
		const i = rest.indexOf(`--${k}`);
		return i >= 0 ? rest[i + 1] : undefined;
	};
	if (cmd === 'teams') return teams(Number(opt('count')), Number(opt('seed')) >>> 0);
	if (cmd === 'shuffled') return shuffled();
	const enc = encoder(opt('root'));
	if (cmd === 'info') return process.stdout.write(`${JSON.stringify(enc.info)}\n`);
	if (cmd === 'filter') return filter(enc, flag('hide'));
	if (cmd === 'scenarios') return scenarios(enc, rest.filter(x => !x.startsWith('--')));
	if (cmd === 'hides') return hides(enc);
	throw new Error('usage: encoder_rs.js info [--root DIR] | filter [--hide] | scenarios <dir>... | hides | teams --count N ' +
		'--seed S | shuffled');
}

if (require.main === module) {
	try {
		main(process.argv.slice(2));
	} catch (e) {
		process.stderr.write(`${e.stack || e.message}\n`);
		process.exit(e.exit || 1);
	}
}

module.exports = {encodeRow};
