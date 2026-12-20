'use strict';
// TEST ONLY. Never loaded by the fact path (it is reached only from engine/src/reference/ and the harness).
//
// Fresh battle copies for the reference, made faster without changing what a copy IS (refspeed side job; see
// REFSPEED.md). The reference needs, for every computation, a fresh copy of the battle rebuilt from its snapshot
// string, so nothing one computation changes (a berry eaten, a Sash used) can reach another. Battle.fromJSON does
// that by parsing the text and running Showdown's constructors every time (about 0.3 ms, 55-70% of every big
// Phase 3 job). freshCopy(snapStr) gives a copy that is, object for object, the same as Battle.fromJSON(snapStr):
//
//   1. For a snapshot asked for a third time, three copies are made with Battle.fromJSON: T1 (the template, never
//      handed out), T2 and T3. T1 and T2 are walked side by side over every reachable object: an object that is the
//      same in both (the dex data, the format, Showdown's functions) is SHARED by every copy; one that differs is
//      OWNED by the copy and must be made fresh. Two copies that are not alike there (anything but identity of
//      owned objects differs) mean fromJSON is not a pure function of the text: the snapshot falls back.
//   2. A plan is compiled per owned object: its prototype, its own keys in order, their descriptors. Anything the
//      clone could not reproduce exactly refuses the plan and the snapshot falls back to Battle.fromJSON for good:
//      an object with internal state that own properties do not show (Date, RegExp, Error, Promise, WeakMap,
//      WeakSet, ArrayBuffer, DataView, boxed primitives, a Map or Set or array of another prototype, a tagged
//      object), a non-extensible owned object, an array with holes or extra keys, an owned accessor function, and
//      any owned function except the three per-object closures Showdown's constructors make, whose exact source
//      text is audited below (Pokemon's getFullDetails and getHealth, Battle's send). Those are rebuilt from
//      Showdown's own source text, bound to the clone (they use only `this` and the global Math).
//   3. T1's owned objects are frozen (a write to the template throws), and a clone is made from T1 with the plan:
//      owned objects fresh, shared objects referenced. That first clone is compared with T3 (a separate fresh
//      fromJSON copy) by the same full walk: same prototypes, the same own keys in the same order, the same
//      descriptors, the same primitive values (Object.is), the same Map and Set contents in order, the same typed
//      array contents, the same aliasing (one-to-one), the same shared objects, the same function source text and
//      function properties, the same extensibility, and no object of the template reachable from the clone. A
//      second, throw-away clone checks that every rebuilt Pokémon closure reads the clone's own Pokémon (its hp is
//      changed and getHealth / getFullDetails must show it). Any difference: the snapshot falls back.
//   4. From then on, a copy of that snapshot is a clone by the same plan from the same frozen template, i.e. the
//      same objects as the clone just proven equal to a fresh fromJSON copy. T2, T3 and the proven clone are
//      handed out as copies too (the walks only read them).
// A snapshot asked for once or twice is copied by Battle.fromJSON (a template would not pay for itself).
// VESPASIAN_REF_COPIES=fromjson makes every copy Battle.fromJSON (the old path; the permanent old-vs-new test uses
// it). VESPASIAN_REF_COPY_STATS=1 prints the counts (getStats) to stderr at exit; nothing is printed otherwise.
//
// freshCopy(snapStr) -> Battle    getStats() -> {fromJSON, clones, templates, handedSpares, fallbacks: {reason: n}}
// walkPair(a, b, {owned, forbid}) -> problems[]  (the full walk; exported for the permanent test)

const crypto = require('node:crypto');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Pokemon} = require('pokemon-showdown/dist/sim/pokemon');

let MODE = process.env.VESPASIAN_REF_COPIES === 'fromjson' ? 'fromjson' : 'factory';
const CACHE_LIMIT = 32; // snapshots kept (least recently used dropped)
const TEMPLATE_AT = 3; // the request that builds a template

// The owned functions a clone may rebuild: [holder prototype, key, sha256 of the function's source text]. The texts
// are Showdown's (pinned) dist/sim/pokemon.js and battle.js; they read only `this` (the holder, bound lexically by
// the arrow) and the global Math. Another text (a Showdown upgrade) is not rebuilt: its snapshot falls back.
const REBUILDABLE = [
	[Pokemon.prototype, 'getFullDetails', '5cd49a37c58e9af8e3d6a016b8c2edb76926313266f43815a33485b32322f5ac'],
	[Pokemon.prototype, 'getHealth', 'f92f2ca3cae02fd8b2eee4bd78fa8ad6b5545d0c14940f16fc1430b4e6d17aed'],
	[Battle.prototype, 'send', 'd8c7ff76b38a6ba1f0dfd0cae507faf3b110de37901ad7d18c725ff3358b6176'],
];

const stats = {fromJSON: 0, clones: 0, templates: 0, handedSpares: 0, fallbacks: {}};
function getStats() {
	return JSON.parse(JSON.stringify(stats));
}
if (process.env.VESPASIAN_REF_COPY_STATS === '1') {
	process.on('exit', () => process.stderr.write(`ref copies: ${JSON.stringify(stats)}\n`));
}

class Refuse extends Error {}

const sha256 = s => crypto.createHash('sha256').update(s).digest('hex');
const TYPED_PROTOS = new Set([Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array, Int32Array, Uint32Array,
	Float32Array, Float64Array, BigInt64Array, BigUint64Array].map(c => c.prototype));
const SLOTTED = [Date, RegExp, Error, Promise, WeakMap, WeakSet, ArrayBuffer, DataView, Number, String, Boolean, Symbol,
	BigInt, typeof WeakRef === 'function' ? WeakRef : Date, typeof SharedArrayBuffer === 'function' ? SharedArrayBuffer : Date];

/** What a reachable non-primitive is, for cloning; throws Refuse for anything a clone cannot reproduce exactly. */
function kindOf(x) {
	if (typeof x === 'function') return 'function';
	const proto = Object.getPrototypeOf(x);
	if (Array.isArray(x)) {
		if (proto !== Array.prototype) throw new Refuse('array of another prototype');
		return 'array';
	}
	if (ArrayBuffer.isView(x)) {
		if (TYPED_PROTOS.has(proto)) return 'typed';
		throw new Refuse('a DataView or typed array of another prototype');
	}
	if (x instanceof Map) {
		if (proto !== Map.prototype) throw new Refuse('a Map of another prototype');
		return 'map';
	}
	if (x instanceof Set) {
		if (proto !== Set.prototype) throw new Refuse('a Set of another prototype');
		return 'set';
	}
	for (const C of SLOTTED) if (x instanceof C) throw new Refuse(`an object with internal state (${C.name})`);
	if (Object.prototype.toString.call(x) !== '[object Object]') throw new Refuse('a tagged object');
	return 'object';
}

const isIndex = k => typeof k === 'string' && /^(0|[1-9]\d*)$/.test(k) && Number(k) < 4294967295;

/**
 * Walk graphs a and b side by side from their roots. Returns the problems found (each a string with its path).
 * - owned (a Set, or null): filled with every non-primitive of a that is not the identical object in b.
 * - forbid (a Set, or null): objects that must not be reachable from a (the template's owned objects).
 * Identical objects (shared) are not entered. Distinct ones must agree in everything listed in the header (step 3),
 * with the pairing one-to-one (aliasing).
 */
function walkPair(a, b, {owned = null, forbid = null} = {}) {
	const problems = [];
	const fwd = new Map(), back = new Map();
	const stack = [[a, b, '']];
	const bad = msg => { if (problems.length < 20) problems.push(msg); };
	while (stack.length) {
		const [x, y, path] = stack.pop();
		const tx = typeof x;
		const xPrim = x === null || (tx !== 'object' && tx !== 'function');
		if (forbid && !xPrim && forbid.has(x)) { bad(`template object reachable at ${path}`); continue; }
		if (x === y) continue; // the same primitive, or a shared object
		const yPrim = y === null || (typeof y !== 'object' && typeof y !== 'function');
		if (xPrim || yPrim) {
			if (!(xPrim && yPrim && Object.is(x, y))) bad(`value differs at ${path}`);
			continue;
		}
		if (tx !== typeof y) { bad(`type differs at ${path}`); continue; }
		if (fwd.has(x) || back.has(y)) {
			if (fwd.get(x) !== y || back.get(y) !== x) bad(`aliasing differs at ${path}`);
			continue;
		}
		fwd.set(x, y);
		back.set(y, x);
		if (owned) owned.add(x);
		let kx, ky;
		try {
			kx = kindOf(x);
			ky = kindOf(y);
		} catch (e) {
			if (!(e instanceof Refuse)) throw e;
			bad(`${e.message} at ${path}`);
			continue;
		}
		if (kx !== ky) { bad(`kind differs at ${path}`); continue; }
		if (Object.getPrototypeOf(x) !== Object.getPrototypeOf(y)) { bad(`prototype differs at ${path}`); continue; }
		if (Object.isExtensible(x) !== Object.isExtensible(y) || Object.isFrozen(x) !== Object.isFrozen(y)
			|| Object.isSealed(x) !== Object.isSealed(y)) { bad(`extensibility differs at ${path}`); continue; }
		if (kx === 'function' && Function.prototype.toString.call(x) !== Function.prototype.toString.call(y)) {
			bad(`function source differs at ${path}`);
			continue;
		}
		if (kx === 'typed') {
			if (x.length !== y.length || x.byteOffset !== y.byteOffset || x.buffer.byteLength !== y.buffer.byteLength) {
				bad(`typed array shape differs at ${path}`);
				continue;
			}
			for (let i = 0; i < x.length; i++) if (!Object.is(x[i], y[i])) { bad(`typed array differs at ${path}[${i}]`); break; }
		}
		if (kx === 'map' || kx === 'set') {
			if (x.size !== y.size) { bad(`size differs at ${path}`); continue; }
			const ex = [...x.entries()], ey = [...y.entries()];
			for (let i = 0; i < ex.length; i++) {
				stack.push([ex[i][0], ey[i][0], `${path}<${i}k>`]);
				stack.push([ex[i][1], ey[i][1], `${path}<${i}v>`]);
			}
		}
		const kxs = Reflect.ownKeys(x), kys = Reflect.ownKeys(y);
		if (kxs.length !== kys.length || kxs.some((k, i) => k !== kys[i])) { bad(`keys differ at ${path}`); continue; }
		for (const k of kxs) {
			const dx = Object.getOwnPropertyDescriptor(x, k), dy = Object.getOwnPropertyDescriptor(y, k);
			const p = `${path}.${String(k)}`;
			if (dx.enumerable !== dy.enumerable || dx.configurable !== dy.configurable || ('value' in dx) !== ('value' in dy)) {
				bad(`descriptor differs at ${p}`);
				continue;
			}
			if ('value' in dx) {
				if (dx.writable !== dy.writable) { bad(`descriptor differs at ${p}`); continue; }
				stack.push([dx.value, dy.value, p]);
			} else {
				stack.push([dx.get, dy.get, `${p}<get>`]);
				stack.push([dx.set, dy.set, `${p}<set>`]);
			}
		}
	}
	return problems;
}

const makers = new Map(); // audited source text -> function () { return (<arrow>); }
function makerFor(src) {
	let m = makers.get(src);
	if (!m) {
		// Showdown's own source text of the arrow, compiled once; called with `this` = the clone's holder object, it
		// returns the arrow bound to that object, as Showdown's constructor binds it to the object it builds.
		m = new Function(`return function () { return (${src}); };`)(); // eslint-disable-line no-new-func
		makers.set(src, m);
	}
	return m;
}

/** The plan for every owned object of the template (see the header, step 2); throws Refuse. */
function compilePlan(owned) {
	const plans = new Map();
	const fnHolders = new Map(); // owned function -> number of places holding it
	for (const x of owned) {
		const kind = kindOf(x);
		if (kind === 'function') continue; // planned where it is held (below)
		if (kind !== 'typed' && !Object.isExtensible(x)) throw new Refuse('a non-extensible owned object');
		if (kind === 'map' || kind === 'set' || kind === 'typed') {
			if (Reflect.ownKeys(x).some(k => !(kind === 'typed' && isIndex(k)))) throw new Refuse(`a ${kind} with own properties`);
			plans.set(x, {kind});
			continue;
		}
		const keys = Reflect.ownKeys(x);
		if (kind === 'array') {
			const n = x.length;
			if (keys.length !== n + 1 || keys[n] !== 'length') throw new Refuse('an array with holes or extra keys');
			for (let i = 0; i < n; i++) {
				const d = Object.getOwnPropertyDescriptor(x, i);
				if (keys[i] !== String(i) || !d || !('value' in d) || !d.writable || !d.enumerable || !d.configurable) {
					throw new Refuse('an array with holes or extra keys');
				}
				if (typeof d.value === 'function' && owned.has(d.value)) throw new Refuse('an owned function in an array');
			}
			plans.set(x, {kind});
			continue;
		}
		const proto = Object.getPrototypeOf(x);
		const descs = [], makersOf = [];
		for (const k of keys) {
			const d = Object.getOwnPropertyDescriptor(x, k);
			let maker = null;
			if ('value' in d) {
				if (typeof d.value === 'function' && owned.has(d.value)) {
					const src = Function.prototype.toString.call(d.value);
					const row = REBUILDABLE.find(r => r[0] === proto && r[1] === k);
					if (!row || sha256(src) !== row[2]) throw new Refuse(`an owned function not audited (${String(k)})`);
					if (Reflect.ownKeys(d.value).join() !== 'length,name' || d.value.name !== '' || 'prototype' in d.value) {
						throw new Refuse(`an owned function with other properties (${String(k)})`);
					}
					fnHolders.set(d.value, (fnHolders.get(d.value) || 0) + 1);
					maker = makerFor(src);
				}
			} else if ((d.get && owned.has(d.get)) || (d.set && owned.has(d.set))) {
				throw new Refuse('an owned accessor function');
			}
			const plain = 'value' in d && d.writable && d.enumerable && d.configurable;
			descs.push(plain ? null : d);
			makersOf.push(maker);
		}
		plans.set(x, {kind, proto, keys, descs, makers: makersOf.some(m => m) ? makersOf : null});
	}
	for (const x of owned) {
		if (typeof x === 'function' && fnHolders.get(x) !== 1) throw new Refuse('an owned function held in other places');
	}
	return plans;
}

/** One clone of the template by its plan: owned objects fresh, shared objects referenced. */
function cloneWithPlan(root, plans) {
	const map = new Map();
	function c(x) {
		if (x === null || typeof x !== 'object') return x; // primitives; functions here are shared (owned ones are rebuilt)
		const plan = plans.get(x);
		if (plan === undefined) return x; // shared
		let y = map.get(x);
		if (y !== undefined) return y;
		switch (plan.kind) {
		case 'array': {
			const n = x.length;
			y = new Array(n);
			map.set(x, y);
			for (let i = 0; i < n; i++) y[i] = c(x[i]);
			return y;
		}
		case 'map':
			y = new Map();
			map.set(x, y);
			for (const [k, v] of x) y.set(c(k), c(v));
			return y;
		case 'set':
			y = new Set();
			map.set(x, y);
			for (const v of x) y.add(c(v));
			return y;
		case 'typed':
			y = new x.constructor(x);
			map.set(x, y);
			return y;
		default: {
			y = plan.proto === Object.prototype ? {} : Object.create(plan.proto);
			map.set(x, y);
			const {keys, descs, makers: mk} = plan;
			for (let i = 0; i < keys.length; i++) {
				const k = keys[i];
				const d = descs[i];
				const v = mk && mk[i] ? mk[i].call(y) : c(x[k]);
				if (d === null) y[k] = v;
				else if ('value' in d) Object.defineProperty(y, k, {value: v, writable: d.writable, enumerable: d.enumerable, configurable: d.configurable});
				else Object.defineProperty(y, k, d);
			}
			return y;
		}
		}
	}
	return c(root);
}

/** The rebuilt closures read the clone's own Pokémon (header, step 3): on a throw-away clone. */
function closuresBound(clone) {
	for (const side of clone.sides) {
		for (const p of side.pokemon) {
			if (!(p instanceof Pokemon)) return false;
			p.hp = 7;
			if (!p.getHealth().secret.startsWith(`7/${p.maxhp}`)) return false;
			if (!p.getFullDetails().secret.includes(`|7/${p.maxhp}`)) return false;
		}
	}
	return true;
}

class Template {
	constructor(snapStr) {
		this.spares = [];
		this.root = null;
		this.plans = null;
		const t1 = Battle.fromJSON(snapStr), t2 = Battle.fromJSON(snapStr), t3 = Battle.fromJSON(snapStr);
		stats.fromJSON += 3;
		this.spares.push(t2, t3);
		try {
			const owned = new Set();
			const p1 = walkPair(t1, t2, {owned});
			if (p1.length) throw new Refuse(`two fromJSON copies differ: ${p1[0]}`);
			const plans = compilePlan(owned);
			for (const x of owned) {
				const kind = kindOf(x);
				if (kind === 'object' || kind === 'array') Object.freeze(x);
			}
			const first = cloneWithPlan(t1, plans);
			const p2 = walkPair(first, t3, {forbid: owned});
			if (p2.length) throw new Refuse(`the clone differs from a fresh copy: ${p2[0]}`);
			if (!closuresBound(cloneWithPlan(t1, plans))) throw new Refuse('a rebuilt closure does not read its own Pokémon');
			this.root = t1;
			this.plans = plans;
			this.spares.push(first);
			stats.templates++;
		} catch (e) {
			if (!(e instanceof Refuse)) throw e;
			const reason = e.message.replace(/ at .*$/, '').replace(/: .*$/, '');
			stats.fallbacks[reason] = (stats.fallbacks[reason] || 0) + 1;
			if (process.env.VESPASIAN_REF_COPY_STATS === '1') process.stderr.write(`ref copies: fallback: ${e.message}\n`);
		}
	}

	next(snapStr) {
		if (this.spares.length) {
			stats.handedSpares++;
			return this.spares.shift();
		}
		if (this.plans) {
			stats.clones++;
			return cloneWithPlan(this.root, this.plans);
		}
		stats.fromJSON++;
		return Battle.fromJSON(snapStr);
	}
}

const cache = new Map(); // snapshot string -> {asked, template}
/** A fresh copy of the battle in snapStr: the same objects as Battle.fromJSON(snapStr) (see the header). */
function freshCopy(snapStr) {
	if (MODE === 'fromjson' || typeof snapStr !== 'string') {
		stats.fromJSON++;
		return Battle.fromJSON(snapStr);
	}
	let e = cache.get(snapStr);
	if (e) {
		cache.delete(snapStr); // least recently used order
		cache.set(snapStr, e);
	} else {
		e = {asked: 0, template: null};
		cache.set(snapStr, e);
		if (cache.size > CACHE_LIMIT) cache.delete(cache.keys().next().value);
	}
	e.asked++;
	if (!e.template && e.asked < TEMPLATE_AT) {
		stats.fromJSON++;
		return Battle.fromJSON(snapStr);
	}
	if (!e.template) e.template = new Template(snapStr);
	return e.template.next(snapStr);
}

/** Tests only (engine/test/calc_copies.test.js): run the old path ('fromjson') and the new ('factory') in one process. */
function setModeForTest(mode) {
	if (mode !== 'fromjson' && mode !== 'factory') throw new Error(`copies: unknown mode ${mode}`);
	MODE = mode;
	cache.clear();
}

module.exports = {freshCopy, getStats, walkPair, setModeForTest};
