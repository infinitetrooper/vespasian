'use strict';
// Packs the state reader's input (engine/src/calc/state.js) into one Int32Array for the calculator's binding,
// and back (unpack is for tests and the Rust scenario files). Lossless: unpackState(packState(x)) deep-equals x
// for every input that fits state.js's SCHEMA (checked in engine/test/calc_state.test.js and by the 3.15 harness).
//
//   packState(input) -> {ints: Int32Array, strings: string[], dictSha256}
//   unpackState({ints, strings}) -> input
//   DICT           the string dictionary (sorted, from the pinned Showdown's Champions data); DICT_SHA256
//   LAYOUT         {version, schema, dict sha256, codes} for the Rust side (U3 writes it to calc/data/layout.json)
//   packRequest({attacker, target, move, hit = 1}, packed) -> Int32Array(6) for the calculator's damage call:
//                  [attacker side (0 = p1, 1 = p2), attacker position, target side, target position, move code,
//                  hit]; slots are 'p1a', 'p2b', ...; a move id not in DICT is appended to packed.strings
//   REQUEST_FIELDS the request's six fields, in order (written to layout.json)
//
// Encoding, walking SCHEMA in order:
//   'int'   the integer (int32; anything else is refused)
//   'int?'  the integer, or NULL_INT (-2^31) for null
//   'bool'  0 or 1
//   'str'   0 for '', 1 + its index in DICT, or -(1 + k) for strings[k] (a string not in the dictionary)
//   {list}  the count, then each item;  {nullable}  0 for null, else 1 then the value;  {obj}  each field in order

const crypto = require('node:crypto');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {SCHEMA} = require('./state');

const NULL_INT = -2147483648;
const LAYOUT_VERSION = 1;

function buildDict() {
	const dex = Dex.mod('champions');
	const set = new Set();
	const add = s => { if (s) set.add(String(s)); };
	for (const s of dex.species.all()) { add(s.id); add(s.name); add(s.baseSpecies); }
	for (const x of dex.items.all()) add(x.id);
	for (const x of dex.abilities.all()) add(x.id);
	for (const x of dex.moves.all()) add(x.id);
	for (const id of Object.keys(dex.data.Conditions || {})) add(id);
	for (const t of dex.types.all()) add(t.name);
	for (const n of dex.natures.all()) add(n.name);
	for (const s of ['M', 'F', 'N', 'y', 'r', 'g', 'p1', 'p2', 'hp', 'atk', 'def', 'spa', 'spd', 'spe',
		'accuracy', 'evasion', 'brn', 'par', 'slp', 'frz', 'psn', 'tox', 'fnt']) add(s);
	return [...set].sort();
}

const DICT = buildDict();
const DICT_INDEX = new Map(DICT.map((s, i) => [s, i]));
const DICT_SHA256 = crypto.createHash('sha256').update(DICT.join('\n')).digest('hex');

// The walker below is the packer as first written (U2); it is kept as the reference the fast packer is tested
// against (engine/test/calc_bench.test.js) and gives the error message when an input does not fit SCHEMA.
function packStateChecked(input) {
	const out = [];
	const strings = [];
	const extra = new Map();
	function str(s, path) {
		if (typeof s !== 'string') throw new Error(`packState: ${path} is not a string`);
		if (s === '') return 0;
		const i = DICT_INDEX.get(s);
		if (i !== undefined) return i + 1;
		let k = extra.get(s);
		if (k === undefined) {
			k = strings.length;
			strings.push(s);
			extra.set(s, k);
		}
		return -(1 + k);
	}
	function int(v, path) {
		if (!Number.isInteger(v) || v <= NULL_INT || v > 2147483647) throw new Error(`packState: ${path} = ${v} is not an int32`);
		return v;
	}
	function walk(v, type, path) {
		if (type === 'int') out.push(int(v, path));
		else if (type === 'int?') out.push(v === null ? NULL_INT : int(v, path));
		else if (type === 'bool') {
			if (typeof v !== 'boolean') throw new Error(`packState: ${path} is not a boolean`);
			out.push(v ? 1 : 0);
		} else if (type === 'str') out.push(str(v, path));
		else if (type.nullable) {
			if (v === null) out.push(0);
			else { out.push(1); walk(v, type.nullable, path); }
		} else if (type.list) {
			if (!Array.isArray(v)) throw new Error(`packState: ${path} is not a list`);
			out.push(v.length);
			v.forEach((x, i) => walk(x, type.list, `${path}[${i}]`));
		} else {
			if (!v || typeof v !== 'object') throw new Error(`packState: ${path} is not an object`);
			const keys = type.obj.map(x => x[0]);
			for (const k of Object.keys(v)) if (!keys.includes(k)) throw new Error(`packState: ${path}.${k} is not in the schema`);
			for (const [k, sub] of type.obj) {
				if (!(k in v)) throw new Error(`packState: ${path}.${k} is missing`);
				walk(v[k], sub, `${path}.${k}`);
			}
		}
	}
	walk(input, SCHEMA, 'input');
	return {ints: Int32Array.from(out), strings, dictSha256: DICT_SHA256};
}

// ---------------------------------------------------------------------------------------------------------
// The fast packer (U12, check 3.7): the same walk compiled once from SCHEMA into closures, with no path strings.
// It writes exactly what packStateChecked writes (same ints, same extra strings in the same order); any input
// that does not fit is handed to packStateChecked, which throws its own message. It also records where each
// Pokémon's `stats` field starts (statsAt: {p1: [...], p2: [...]}, by sheet index), so a speed guess can be set
// on the packed input directly (withGuessPacked).

const UNFIT = Symbol('unfit');
const STATS_PATH = /^sides\.(p[12])\.mons\[\]\.stats$/;

function compile(type, at) {
	if (type === 'int') {
		return (v, c) => {
			if (!Number.isInteger(v) || v <= NULL_INT || v > 2147483647) throw UNFIT;
			c.out.push(v);
		};
	}
	if (type === 'int?') {
		return (v, c) => {
			if (v === null) { c.out.push(NULL_INT); return; }
			if (!Number.isInteger(v) || v <= NULL_INT || v > 2147483647) throw UNFIT;
			c.out.push(v);
		};
	}
	if (type === 'bool') {
		return (v, c) => {
			if (typeof v !== 'boolean') throw UNFIT;
			c.out.push(v ? 1 : 0);
		};
	}
	if (type === 'str') {
		return (v, c) => {
			if (typeof v !== 'string') throw UNFIT;
			if (v === '') { c.out.push(0); return; }
			const i = DICT_INDEX.get(v);
			if (i !== undefined) { c.out.push(i + 1); return; }
			let k = c.extra.get(v);
			if (k === undefined) {
				k = c.strings.length;
				c.strings.push(v);
				c.extra.set(v, k);
			}
			c.out.push(-(1 + k));
		};
	}
	if (type.nullable) {
		const sub = compile(type.nullable, at);
		const m = STATS_PATH.exec(at);
		if (m) {
			const side = m[1];
			return (v, c) => {
				c.statsAt[side].push(c.out.length);
				if (v === null) { c.out.push(0); return; }
				c.out.push(1);
				sub(v, c);
			};
		}
		return (v, c) => {
			if (v === null) { c.out.push(0); return; }
			c.out.push(1);
			sub(v, c);
		};
	}
	if (type.list) {
		const sub = compile(type.list, `${at}[]`);
		return (v, c) => {
			if (!Array.isArray(v)) throw UNFIT;
			c.out.push(v.length);
			for (let i = 0; i < v.length; i++) sub(v[i], c);
		};
	}
	const keys = type.obj.map(x => x[0]);
	const keySet = new Set(keys);
	const subs = type.obj.map(([k, t]) => compile(t, at ? `${at}.${k}` : k));
	const n = keys.length;
	return (v, c) => {
		if (!v || typeof v !== 'object') throw UNFIT;
		let own = 0;
		for (const k in v) {
			if (!Object.prototype.hasOwnProperty.call(v, k)) continue;
			if (!keySet.has(k)) throw UNFIT;
			own++;
		}
		for (let i = 0; i < n; i++) {
			const k = keys[i];
			if (!(k in v)) throw UNFIT;
			subs[i](v[k], c);
		}
		if (own > n) throw UNFIT;
	};
}

const PACK = compile(SCHEMA, '');

function packState(input) {
	const c = {out: [], strings: [], extra: new Map(), statsAt: {p1: [], p2: []}};
	try {
		PACK(input, c);
	} catch (e) {
		if (e !== UNFIT) throw e;
		packStateChecked(input); // throws the reason
		throw new Error('packState: the fast packer refused an input the checked packer accepts');
	}
	const packed = {ints: Int32Array.from(c.out), strings: c.strings, dictSha256: DICT_SHA256};
	Object.defineProperty(packed, 'statsAt', {value: c.statsAt, enumerable: false});
	return packed;
}

/**
 * withGuessPacked(packed, {side, index, stats: [hp, atk, def, spa, spd, spe]}) -> packed: the packed form of the
 * same input with that Pokémon's stats set to the guess's (atk..spe), i.e. exactly
 * packState(speedsource.withGuess(input, guess)) (tested), without unpacking or copying the input object. The
 * extra strings are unchanged (stats are numbers).
 */
function withGuessPacked(packed, guess) {
	const at = packed.statsAt && packed.statsAt[guess.side] && packed.statsAt[guess.side][guess.index];
	if (!Number.isInteger(at)) throw new Error(`withGuessPacked: no stats position for ${guess.side} ${guess.index}`);
	const src = packed.ints;
	const had = src[at] === 1;
	const cut = had ? 6 : 1;
	const ints = new Int32Array(src.length - cut + 6);
	ints.set(src.subarray(0, at), 0);
	ints[at] = 1;
	for (let i = 1; i <= 5; i++) {
		const v = guess.stats[i];
		if (!Number.isInteger(v) || v <= NULL_INT || v > 2147483647) throw new Error(`withGuessPacked: stat ${v}`);
		ints[at + i] = v;
	}
	ints.set(src.subarray(at + cut), at + 6);
	const shift = 6 - cut;
	const statsAt = {p1: packed.statsAt.p1.slice(), p2: packed.statsAt.p2.slice()};
	for (const s of ['p1', 'p2']) statsAt[s] = statsAt[s].map(p => (p > at ? p + shift : p));
	const out = {ints, strings: packed.strings, dictSha256: packed.dictSha256};
	Object.defineProperty(out, 'statsAt', {value: statsAt, enumerable: false});
	return out;
}

function unpackState({ints, strings = []}) {
	let pos = 0;
	const next = () => {
		if (pos >= ints.length) throw new Error('unpackState: ran out of ints');
		return ints[pos++];
	};
	function walk(type) {
		if (type === 'int') return next();
		if (type === 'int?') { const v = next(); return v === NULL_INT ? null : v; }
		if (type === 'bool') return next() === 1;
		if (type === 'str') {
			const c = next();
			if (c === 0) return '';
			if (c > 0) {
				if (c > DICT.length) throw new Error(`unpackState: string code ${c} out of range`);
				return DICT[c - 1];
			}
			const k = -c - 1;
			if (k >= strings.length) throw new Error(`unpackState: extra string ${k} missing`);
			return strings[k];
		}
		if (type.nullable) return next() === 0 ? null : walk(type.nullable);
		if (type.list) {
			const n = next();
			const arr = [];
			for (let i = 0; i < n; i++) arr.push(walk(type.list));
			return arr;
		}
		const o = {};
		for (const [k, sub] of type.obj) o[k] = walk(sub);
		return o;
	}
	const v = walk(SCHEMA);
	if (pos !== ints.length) throw new Error(`unpackState: ${ints.length - pos} ints left over`);
	return v;
}

const REQUEST_FIELDS = ['attackerSide', 'attackerPosition', 'targetSide', 'targetPosition', 'move', 'hit'];

function slotParts(slot, what) {
	const m = /^p([12])([a-f])$/.exec(String(slot));
	if (!m) throw new Error(`packRequest: ${what} ${JSON.stringify(slot)} is not a slot such as 'p1a'`);
	return [Number(m[1]) - 1, m[2].charCodeAt(0) - 97];
}

function packRequest({attacker, target, move, hit = 1}, packed) {
	if (typeof move !== 'string' || !move) throw new Error('packRequest: no move');
	if (!Number.isInteger(hit) || hit < 1) throw new Error(`packRequest: hit ${hit}`);
	let code;
	const i = DICT_INDEX.get(move);
	if (i !== undefined) code = i + 1;
	else {
		if (!packed || !Array.isArray(packed.strings)) throw new Error(`packRequest: ${move} is not in the dictionary`);
		let k = packed.strings.indexOf(move);
		if (k < 0) k = packed.strings.push(move) - 1;
		code = -(1 + k);
	}
	return Int32Array.from([...slotParts(attacker, 'attacker'), ...slotParts(target, 'target'), code, hit]);
}

const LAYOUT = {version: LAYOUT_VERSION, nullInt: NULL_INT, schema: SCHEMA, dictSha256: DICT_SHA256, dictSize: DICT.length};

module.exports = {packState, packStateChecked, withGuessPacked, unpackState, packRequest, REQUEST_FIELDS, DICT, DICT_SHA256, NULL_INT, LAYOUT};
