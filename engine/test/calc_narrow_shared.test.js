'use strict';
// What the in-game narrowing (engine/src/calc/ingame.js, narrow.js) shares between observations, written before the
// code: the view read at an action's start is packed once, when an observation first needs it, and every observation of
// that action uses it. At every use in real games the shared packed form is what packing the view afresh gives (a name
// not in the dictionary included), and the view itself is as it was read. A view that cannot be packed fails each
// observation that needs it, as its own packing did. Fixed seeds.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Teams3} = require('../src/calc/teams3');
const {TeamGenerator} = require('../src/teamgen');
const {IllusionPairs} = require('../src/harness/illusion_teams');
const {Rng} = require('../src/rng');
const pack = require('../src/calc/pack');
const odds = require('../src/calc/odds');
const {InGameNarrowing} = require('../src/calc/ingame');
const {Narrowing} = require('../src/calc/narrow');

const calc = odds.attach(require('../src/calc/binding').load({mode: 'verify'}), odds.loadTable());
const flat = p => ({ints: Array.from(p.ints), strings: p.strings.slice()});

/** Random games with the narrowing on; a nickname per Pokémon, so that the packed form has strings of its own. */
function play(seed, games, pairOf, makeCalc, onGame) {
	const rng = new Rng(seed);
	for (let gi = 0; gi < games; gi++) {
		const pair = pairOf(gi);
		const pack6 = (team, s) => Teams.pack(team.map((set, i) => ({...set, name: `Nick ${s}${i}`})));
		const g = new Game({gameId: `ns${seed}-${gi}`, seed: rng.u32(), teams: {p1: pack6(pair.p1, 'a'), p2: pack6(pair.p2, 'b')}});
		const n = new InGameNarrowing(g, {calc: makeCalc});
		onGame(n);
		while (!g.ended) {
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
		}
	}
}

function sources(seed) {
	const gen = new TeamGenerator({seed});
	const illusion = new IllusionPairs({seed, normal: new Teams3({seed: seed + 1})});
	return {generated: () => ({p1: gen.next().team, p2: gen.next().team}), illusion: gi => illusion.pair(gi)};
}

test('every observation of an action reads the packed form a fresh packing gives, and the view as it was read', () => {
	const count = {hit: 0, order: 0, shared: 0, strings: 0};
	let now = null; // {input, request?} of the observation under way
	const check = packed => {
		const fresh = pack.packStateChecked(now.input);
		if (now.request) pack.packRequest(now.request, fresh);
		assert.deepEqual(flat(packed), flat(fresh));
		if (packed.strings.length) count.strings++;
	};
	const spy = Object.create(calc);
	for (const k of ['hiddenPairPacked', 'narrowHitPacked', 'speedsGuessesPacked', 'narrowOrderPacked']) {
		if (calc[k]) spy[k] = (packed, ...a) => { check(packed); return calc[k](packed, ...a); };
	}
	const onGame = n => {
		const asRead = new WeakMap(); // view -> its JSON text when it was read
		const used = new WeakSet();
		const before = n.before.bind(n);
		n.before = action => {
			const pend = before(action);
			for (const v of ['p1', 'p2']) asRead.set(pend.inputs[v], JSON.stringify(pend.inputs[v]));
			return pend;
		};
		for (const v of ['p1', 'p2']) {
			for (const [k, kind] of [['observeHit', 'hit'], ['observeOrder', 'order']]) {
				const observe = n.narrow[v][k].bind(n.narrow[v]);
				n.narrow[v][k] = x => {
					assert.equal(JSON.stringify(x.input), asRead.get(x.input), 'the view changed after it was read');
					count[kind]++;
					if (used.has(x.input)) count.shared++;
					used.add(x.input);
					now = x;
					return observe(x);
				};
			}
		}
		n._error = e => { throw e; };
	};
	const s = sources(4201);
	play(4201, 12, s.generated, spy, onGame);
	play(4202, 6, s.illusion, spy, onGame);
	assert.ok(count.hit > 200 && count.order > 200 && count.shared > 100 && count.strings > 400, JSON.stringify(count));
});

test("a request's own strings never reach the shared packed form", () => {
	const s = sources(4203);
	let tried = 0;
	play(4203, 1, s.generated, calc, n => {
		const observe = n.narrow.p1.observeHit;
		n.narrow.p1.observeHit = function (x) {
			const shared = x.packed(), before = flat(shared);
			const probe = new Narrowing({calc, viewer: 'p1', input: x.input});
			try {
				probe.observeHit({...x, request: {...x.request, move: 'notamove'}});
			} catch { /* the calculator may refuse the move */ }
			assert.deepEqual(flat(shared), before);
			assert.equal(x.packed(), shared);
			tried++;
			return observe.call(this, x);
		};
	});
	assert.ok(tried > 5, `${tried} hits`);
});

test('a view that cannot be packed fails every observation that needs it, after the hit was counted', () => {
	const s = sources(4204);
	const packState = pack.packState;
	let packs = 0;
	const games = [];
	try {
		pack.packState = () => { packs++; throw new Error('planted: packState'); };
		play(4204, 6, s.generated, calc, n => { games.push(n); });
	} finally {
		pack.packState = packState;
	}
	const errors = games.reduce((a, n) => a + n.errors, 0);
	const hits = games.reduce((a, n) => a + n.narrow.p1.stats.observations + n.narrow.p2.stats.observations, 0);
	assert.ok(hits > 30 && errors > hits, `${hits} hits, ${errors} errors`); // an order observation fails before it is counted
	assert.equal(packs, errors); // a failed packing is not remembered
	for (const n of games) assert.match(n.lastError, /planted: packState/);
	for (const n of games) assert.equal(n.narrow.p1.events.length + n.narrow.p2.events.length, 0);
});
