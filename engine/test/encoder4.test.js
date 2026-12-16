'use strict';
// The Rust encoder's Node side (check 4.28c; design in docs/verification/phase-4.md, "Rust encoder"). Written before
// the code. Contract:
//   const enc = require('../src/encoder4').load({root?, addonPath?, expectBuildHash?})
//       loads the napi-rs add-on built from encoder/ (python -m vespasian.rsenc.build) once per process, checks its
//       build hash against the source tree (engine/src/encoder4/buildhash.js) and lets the add-on read and check the
//       tables (schema.json, dictionary, description rows); throws EncoderLoadError {code: 'ADDON' | 'BUILD' |
//       'TABLES'} otherwise
//   enc.info -> {schemaSha256, schemaVersion, wireVersion, dictionarySha256, buildHash}
//   enc.encodeText(obs4Json, optsJson, factsJson | null, hideNames) -> Buffer   the wire block
//   enc.encode(obs4, opts, {facts: text | null, hideNames}) -> Buffer          the same from objects
//   enc.hidesNames(gameSeed (number | bigint | decimal string), purpose) -> bool
//   protocol.encodeWithBlock(head, block) -> Buffer      a 'VESB' frame: u32 BE head length | JSON head | block;
//       FrameDecoder.push gives the head object with `enc` = the block (CRC over the whole body)

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const sha256 = b => crypto.createHash('sha256').update(b).digest('hex');

/** A few decisions of a real game (facts from the worker's fact path), both sheets' rules. */
function positions({n = 12, seed = 42809, rules = 'open'} = {}) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {Observer4, options4} = require('../src/obs4');
	const {FactSession} = require('../src/calc/session');
	const mode = fs.existsSync(path.join(ROOT, 'calc/manifest.json')) ? 'production' : 'verify';
	const facts = new FactSession({calc: require('../src/calc/binding').load({mode}), costCounters: false});
	const src = new TeamSource({seed});
	const g = new Game({gameId: 'enc4', seed, teams: {p1: src.next(), p2: src.next()}});
	facts.startGame(g);
	const bots = {p1: new RandomBot({seed: 1}), p2: new RandomBot({seed: 2})};
	const ob = new Observer4('p1', {rules});
	let from = 0;
	const out = [];
	let guard = 0;
	while (!g.ended && out.length < n && guard++ < 5000) {
		for (const side of g.waiting()) {
			if (side === 'p1') {
				const lines = g.viewLines('p1', from);
				from += lines.length;
				ob.update(lines);
				const {request, legal} = g.requestAndLegal('p1');
				out.push({obs4: ob.observe(request, {facts: null}), opts: options4(legal),
					facts: facts.decide(g, 'p1').text});
			}
			decide(g, side, bots[side]);
		}
	}
	facts.endGame(g);
	return out;
}

test('the encoder loads once and reports the schema Python uses', () => {
	const enc = require('../src/encoder4').load();
	const schema = fs.readFileSync(path.join(ROOT, 'vespasian/encoder/schema.json'));
	assert.equal(enc.info.schemaSha256, sha256(schema));
	assert.equal(enc.info.schemaVersion, JSON.parse(schema).schema_version);
	assert.equal(enc.info.wireVersion, 1);
	assert.equal(enc.info.dictionarySha256, sha256(fs.readFileSync(path.join(ROOT, 'data/dictionary.json'))));
	assert.equal(enc.info.buildHash, require('../src/encoder4/buildhash').buildHash());
	assert.equal(require('../src/encoder4').load(), enc, 'one handle per process');
});

test('a stale add-on is refused', () => {
	const {load, EncoderLoadError} = require('../src/encoder4');
	assert.throws(() => load({expectBuildHash: '0'.repeat(64), fresh: true}), e => e instanceof EncoderLoadError &&
		e.code === 'BUILD');
});

test('the encoder lives outside calc/: Phase 3\'s calculator build hash covers none of it', () => {
	const {hashedFiles} = require('../src/calc/buildhash');
	const files = hashedFiles(ROOT);
	assert.ok(files.length > 0);
	assert.deepEqual(files.filter(f => !f.startsWith('calc/')), []);
	assert.ok(fs.existsSync(path.join(ROOT, 'encoder/Cargo.toml')));
});

test('the wire block header names the schema and its counts match the position', () => {
	const enc = require('../src/encoder4').load();
	const schemaId = Buffer.from(enc.info.schemaSha256.slice(0, 16), 'hex');
	for (const rules of ['open', 'closed']) {
		for (const p of positions({rules})) {
			for (const hide of [false, true]) {
				const b = enc.encodeText(JSON.stringify(p.obs4), JSON.stringify(p.opts), p.facts, hide);
				assert.equal(b.subarray(0, 4).toString('latin1'), 'V4EN');
				assert.equal(b.readUInt16LE(4), 1);
				assert.equal(b.readUInt16LE(6), enc.info.schemaVersion);
				assert.deepEqual(b.subarray(8, 16), schemaId);
				assert.equal(b[16] & 1, hide ? 1 : 0);
				if (p.obs4.preview) assert.equal(b[19], p.opts.length);
				else assert.equal(b.readUInt16LE(22), p.opts.length);
				for (let k = 0; k < 12; k++) assert.ok(b[26 + k] <= 4);
			}
		}
	}
});

test('encode() from objects equals encodeText() of their JSON', () => {
	const enc = require('../src/encoder4').load();
	const p = positions({n: 3})[2];
	const a = enc.encode(p.obs4, p.opts, {facts: p.facts, hideNames: false});
	const b = enc.encodeText(JSON.stringify(p.obs4), JSON.stringify(p.opts), p.facts, false);
	assert.deepEqual(a, b);
});

test('an unfaithful position is refused, never encoded', () => {
	const enc = require('../src/encoder4').load();
	const p = positions({n: 2})[1];
	for (const edit of [o => { o.v = 2; }, o => { o.side = 'p3'; }, o => { o.rules = 'half'; }]) {
		const o = JSON.parse(JSON.stringify(p.obs4));
		edit(o);
		assert.throws(() => enc.encodeText(JSON.stringify(o), JSON.stringify(p.opts), p.facts, false));
	}
});

test('name hiding: training draws, evaluation never hides', () => {
	const enc = require('../src/encoder4').load();
	let hidden = 0;
	for (let s = 0; s < 4000; s++) {
		if (enc.hidesNames(s, 'training')) hidden++;
		assert.equal(enc.hidesNames(s, 'evaluation'), false);
		assert.equal(enc.hidesNames(BigInt(s), 'training'), enc.hidesNames(String(s), 'training'));
	}
	assert.ok(hidden > 800 && hidden < 1200, `${hidden} of 4000`);
	assert.throws(() => enc.hidesNames(1, 'other'));
});

test('a VESB frame carries the JSON head and the block, checked by CRC', () => {
	const {encodeWithBlock, FrameDecoder} = require('../src/protocol');
	const block = crypto.randomBytes(5000);
	const head = {t: 'decide', w: 0, g: '0.1.1', s: 'p1', q: 7, kind: 'move', n: 12, hidden: false};
	const frame = encodeWithBlock(head, block);
	const got = new FrameDecoder().push(frame);
	assert.equal(got.length, 1);
	assert.deepEqual(got[0].enc, block);
	const {enc, ...rest} = got[0];
	assert.deepEqual(rest, head);
	const bad = Buffer.from(frame);
	bad[bad.length - 1] ^= 1;
	assert.throws(() => new FrameDecoder().push(bad), /CRC/);
});
