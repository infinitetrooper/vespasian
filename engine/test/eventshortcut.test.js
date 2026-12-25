'use strict';
// The event shortcut (engine/src/eventshortcut.js; decisions.md "Showdown event lookup speed work"): Showdown finds the
// same handlers with it and without it.
//   - whole games with the shortcut on and off are the same: requests, views, options, facts, wire blocks, choice
//     outcomes, protocol log, result, battle RNG (VESPASIAN_EVENT_GAMES=2000 plays more;
//     engine/tools/event_shortcut.js identity does the same by hand)
//   - self-check mode compares the handler lists at every event, and does catch a missing name and a wrong order
//   - the names: every effect Showdown can build has only names in the set; an effect made later, a species handed over,
//     a rule changed between battles and custom battle handlers are all found
//   - what the shortcut leaves to Showdown; 'off' puts Showdown's own function back
//   - the pinned Showdown is the one the shortcut was written against (fingerprints; nothing adds a handler to an effect)
// Fixed seeds 8801-8805 (fast-test seeds; never formal).

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const {spawn} = require('node:child_process');
const {Teams} = require('pokemon-showdown');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Pokemon} = require('pokemon-showdown/dist/sim/pokemon');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const shortcut = require('../src/eventshortcut');
const {EventGames} = require('../src/harness/event_games');
const {FORMAT_ID, FORMAT_SPEC} = require('../src/config');

const GAMES = Number(process.env.VESPASIAN_EVENT_GAMES || 12);
const DIST = path.dirname(path.dirname(require.resolve('pokemon-showdown/dist/sim/battle')));
const RUN_DEX = Dex.forFormat(Dex.formats.get(FORMAT_ID, true));

let light = null; // battles alone, no facts or encoder
const lightGames = () => (light ||= new EventGames({seed: 8802, full: false, teams: 40}));

/** A started battle of the run's format (or another), past team preview. */
function battle(formatid = FORMAT_SPEC, teams = lightGames().teams) {
	const b = new Battle({formatid, seed: '1,2,3,4'});
	b.setPlayer('p1', {name: 'P1', team: teams[0]});
	b.setPlayer('p2', {name: 'P2', team: teams[1]});
	b.makeChoices();
	return b;
}
/** The shortcut's and Showdown's lists for one event; asserts they are the same and returns the list. */
function both(b, target, event, source = null) {
	const got = b.findEventHandlers(target, event, source);
	shortcut.install('off');
	const want = b.findEventHandlers(target, event, source);
	shortcut.install('on');
	assert.equal(shortcut.difference(got, want), null);
	return got;
}
test.afterEach(() => shortcut.install('off'));

test(`${GAMES} whole games are the same with the shortcut on and off`, () => {
	const E = new EventGames({seed: 8801, teams: GAMES > 100 ? 200 : 24});
	let decisions = 0;
	for (let i = 0; i < GAMES; i++) {
		const r = E.compare(i);
		assert.equal(r.diff, null);
		decisions += r.decisions;
	}
	assert.ok(decisions >= GAMES * 5, `${decisions} decisions`);
});

test('self-check: at every event of 30 games both lists are the same', () => {
	const E = lightGames();
	let events = 0;
	for (let i = 0; i < 30; i++) {
		E.play(i, 'check');
		const s = shortcut.stats();
		assert.equal(s.fallbacks, 0, 'the run\'s battles use the shortcut');
		events += s.checked;
	}
	assert.ok(events > 30000, `${events} events`);
});

test('self-check catches a missing name, and a difference in order or fields', () => {
	const E = lightGames();
	E.play(0, 'check');
	const names = shortcut.namesOfRun();
	assert.ok(names.set.delete('onModifySpe'));
	names.plans.clear();
	try {
		assert.throws(() => { for (let i = 0; i < 40; i++) E.play(i, 'check'); }, shortcut.EventShortcutMismatch);
	} finally {
		names.add('onModifySpe');
	}
	const h = (id, x) => ({effect: {id, effectType: 'Ability'}, callback: x});
	const f = () => {}, a = h('a', f), b = h('b', f);
	assert.equal(shortcut.difference([a, b], [a, b]), null);
	assert.match(shortcut.difference([b, a], [a, b]), /differs in effect/);
	assert.match(shortcut.difference([a], [a, b]), /1 handlers instead of 2/);
	assert.match(shortcut.difference([{...a, index: 0}], [a]), /fields/);
	assert.match(shortcut.difference([{...a, callback: () => {}}], [a]), /differs in callback/);
});

test('every effect Showdown can build for the format has only names in the set', () => {
	shortcut.install('on');
	battle();
	const names = shortcut.namesOfRun();
	const before = new Set(names.set);
	const dex = RUN_DEX;
	let effects = 0;
	const look = e => {
		effects++;
		for (const k in e) if (k.startsWith('on')) assert.ok(before.has(k), `${e.id}: ${k}`);
		// keys for...in does not show
		for (let o = e; o && o !== Object.prototype; o = Object.getPrototypeOf(o)) {
			for (const k of Reflect.ownKeys(o)) if (String(k).startsWith('on')) assert.ok(before.has(k), `${e.id}: ${String(k)}`);
		}
	};
	const D = dex.data;
	for (const id of new Set(['Conditions', 'Moves', 'Abilities', 'Items', 'Rulesets', 'Pokedex'].flatMap(t => Object.keys(D[t])))) {
		look(dex.conditions.getByID(id));
	}
	for (const id in D.Items) { look(dex.items.getByID(id)); look(dex.conditions.getByID(`item:${id}`)); }
	for (const id in D.Abilities) { look(dex.abilities.getByID(id)); look(dex.conditions.getByID(`ability:${id}`)); }
	for (const id in D.Pokedex) look(dex.species.getByID(id));
	for (const id in D.Rulesets) look(dex.formats.get(id));
	look(Dex.formats.get(FORMAT_SPEC, true));
	assert.ok(effects > 5000, `${effects} effects`);
	// and the set does leave names out: the point of it
	for (const k of ['onAllyUpdate', 'onSourceStallMove', 'onFoeModifySpD']) assert.equal(before.has(k), false, k);
});

test('handlers that appear later are found: a new effect, a species, a rule changed between battles', () => {
	shortcut.install('on');
	const b = battle();
	const names = shortcut.namesOfRun();
	const mon = b.p1.active[0], foe = b.p2.active[0];

	assert.equal(both(b, mon, 'TestLate').length, 0);
	RUN_DEX.data.Conditions.testlate = {name: 'testlate', onFoeTestLate() {}, onFoeTestLatePriority: 7};
	try {
		assert.ok(foe.addVolatile('testlate'));
		const late = both(b, mon, 'TestLate');
		assert.equal(late.length, 1);
		assert.equal(late[0].priority, 7);
	} finally {
		delete foe.volatiles.testlate;
		delete RUN_DEX.data.Conditions.testlate;
		RUN_DEX.conditions.conditionCache.delete('testlate');
	}

	assert.equal(both(b, mon, 'TestSpecies').length, 0);
	const species = Object.assign(RUN_DEX.deepClone(mon.baseSpecies), {onTestSpecies() {}});
	mon.formeChange(species, b.effect, true);
	assert.equal(mon.baseSpecies, species);
	assert.equal(both(b, mon, 'TestSpecies').length, 1);

	const rule = RUN_DEX.conditions.getByID('sleepclausemod');
	assert.equal(Object.isFrozen(rule), false, 'Showdown does not freeze rules');
	rule.onTestRule = () => {};
	try {
		const next = battle();
		assert.ok(next.field.addPseudoWeather('sleepclausemod', next.p1.active[0]));
		assert.equal(both(next, null, 'TestRule').length, 1);
	} finally {
		delete rule.onTestRule;
	}
	for (const k of ['onFoeTestLate', 'onFoeTestLatePriority', 'onTestSpecies', 'onTestRule']) {
		assert.ok(names.set.delete(k), k);
	}
	names.plans.clear();
});

test('custom battle handlers, side and battle targets, and lists give Showdown\'s handlers', () => {
	shortcut.install('on');
	const b = battle();
	const [m1, m2] = b.p1.active;
	b.p1.addSideCondition('tailwind', m1);
	b.p2.addSideCondition('reflect', b.p2.active[0]);
	b.field.setTerrain('grassyterrain', m1);
	b.field.addPseudoWeather('trickroom', m1);
	const events = ['ModifySpe', 'AnyModifyDamage', 'ModifyDamage', 'BasePower', 'TryHit', 'Update', 'Weather', 'SwitchIn',
		'SideConditionStart', 'TryHitSide', 'Residual', 'BeforeTurn', 'NoSuchEvent'];
	for (const e of events) {
		for (const target of [m1, b.p1, b.p2, b, b.field, [m1, m2, b.p2.active[0]], []]) {
			for (const source of [null, b.p2.active[1]]) both(b, target, e, source);
		}
	}
	assert.equal(both(b, m1, 'NoSuchEvent').length, 0);
	b.onEvent('NoSuchEvent', b.format, 3, () => {});
	assert.equal(both(b, m1, 'NoSuchEvent').length, 1);
});

test('what is left to Showdown: another format, a battle with its own search functions', () => {
	shortcut.install('on');
	const other = new Battle({formatid: 'gen9randombattle', seed: '1,2,3,4'});
	other.runEvent('Update');
	assert.equal(shortcut.stats().fallbacks, 1);
	for (const k of shortcut.STOOD_IN) {
		shortcut.install('on');
		const b = battle();
		assert.equal(shortcut.stats().fallbacks, 0);
		const own = b[k];
		b[k] = function (...a) { return own.apply(this, a); };
		shortcut.install('on'); // the next event is the battle's first one again
		b.runEvent('Update');
		assert.equal(shortcut.stats().fallbacks, 1, k);
	}
});

test('off puts Showdown\'s own functions back; an unknown mode is refused', () => {
	const find = Battle.prototype.findEventHandlers, set = Pokemon.prototype.setSpecies;
	shortcut.install('on');
	assert.notEqual(Battle.prototype.findEventHandlers, find);
	shortcut.install('off');
	assert.equal(Battle.prototype.findEventHandlers, find);
	assert.equal(Pokemon.prototype.setSpecies, set);
	assert.throws(() => shortcut.install('maybe'), /on, off, check/);
});

// If this fails after a change of the pinned Showdown: read the changed function again, bring the copy in
// eventshortcut.js in line with it, and only then write the new fingerprint here.
test('the Showdown functions the shortcut copies are the ones it was written against', () => {
	shortcut.install('off');
	const print = f => crypto.createHash('sha256').update(f.toString()).digest('hex').slice(0, 16);
	const P = Battle.prototype;
	const got = Object.fromEntries(['findEventHandlers', ...shortcut.STOOD_IN].map(k => [k, print(P[k])]));
	got.getByID = print(Object.getPrototypeOf(RUN_DEX.conditions).getByID);
	got.setSpecies = print(Pokemon.prototype.setSpecies);
	assert.deepEqual(got, FINGERPRINTS);
});
const FINGERPRINTS = {
	findEventHandlers: '7f64f1e5c6af238e',
	findPokemonEventHandlers: 'caacad8cc496a6d7',
	findSideEventHandlers: '89d824400b881612',
	findFieldEventHandlers: '5fd1796aec489aa9',
	findBattleEventHandlers: '763099a7e759f162',
	getCallback: '684fa84edb472588',
	getByID: '9d4854c2e0f13e9d',
	setSpecies: '5edf7cb855763df0',
};

test('no line of the pinned Showdown the run can reach adds a handler to an existing effect', () => {
	const files = [];
	const add = (dir, deep) => {
		for (const f of fs.readdirSync(path.join(DIST, dir), {withFileTypes: true})) {
			if (f.isFile() && f.name.endsWith('.js')) files.push(path.join(dir, f.name));
			else if (deep && f.isDirectory()) add(path.join(dir, f.name), true);
		}
	};
	add('sim', false);
	add('data', false);
	for (let dex = RUN_DEX; !dex.isBase; dex = Dex.mod(dex.parentMod)) add(path.join('data', 'mods', dex.currentMod), true);
	const found = new Set();
	for (const f of files) {
		for (const line of fs.readFileSync(path.join(DIST, f), 'utf8').split('\n')) {
			if (line.startsWith('//# sourceMappingURL')) continue;
			for (const m of line.matchAll(/([\w.\])]+)\.(on[A-Z]\w*) = |(\w+)\[[`"']on/g)) found.add(`${f}: ${m[0].trim()}`);
		}
	}
	// a move in play (never searched), and constructors of the effect itself (scanned after it is built)
	const known = /^(data\/(moves|rulesets)\.js: (move|m)\.on\w+ =|sim\/dex-(items|formats)\.js: (this|ruleTable)\.on\w+ =|sim\/battle\.js: (effect|sourceEffect)\[`on)$/;
	assert.deepEqual([...found].filter(x => !known.test(x)), []);
	assert.ok(found.size >= 8, `the search finds the known lines: ${found.size}`);
	assert.ok(files.length > 40, `${files.length} files read`);
});

function runWorker(extra) {
	const {encode, FrameDecoder} = require('../src/protocol');
	return new Promise((resolve, reject) => {
		let ready = null, end = null;
		const server = net.createServer(sock => {
			const dec = new FrameDecoder();
			sock.on('error', () => {});
			sock.on('data', chunk => {
				for (const m of dec.push(chunk)) {
					if (m.t === 'ready') { ready = m; sock.write(encode({t: 'go'})); }
					else if (m.t === 'decide') sock.write(encode({t: 'act', w: m.w, g: m.g, s: m.s, q: m.q, a: 0}));
					else if (m.t === 'end' && !end) { end = m; sock.write(encode({t: 'stop'})); }
				}
			});
		});
		server.listen(0, '127.0.0.1', () => {
			const cfg = {mode: 'play', worker: 0, gen: 0, host: '127.0.0.1', port: server.address().port, seed: 8805, games: 1, teams: 2, ...extra};
			const child = spawn(process.execPath, [path.join(__dirname, '../src/worker.js'), JSON.stringify(cfg)], {stdio: ['ignore', 'ignore', 'pipe']});
			let err = '';
			child.stderr.on('data', d => { err += d; });
			const timer = setTimeout(() => { child.kill('SIGKILL'); reject(new Error(`timeout; stderr: ${err}`)); }, 120000);
			child.on('exit', code => { clearTimeout(timer); server.close(); resolve({code, err, ready, end}); });
		});
	});
}

test('the worker: on by default, off and check by its option, an unknown mode stops it', async () => {
	const ends = [];
	for (const [extra, mode] of [[{}, 'on'], [{eventShortcut: 'off'}, 'off'], [{eventShortcut: 'check'}, 'check']]) {
		const r = await runWorker(extra);
		assert.equal(r.code, 0, r.err);
		assert.equal(r.ready.eventShortcut, mode);
		assert.notEqual(r.end.reason, 'crash', r.err);
		ends.push([r.end.reason, r.end.result, r.end.decisions]);
	}
	assert.deepEqual(ends[1], ends[0]);
	assert.deepEqual(ends[2], ends[0]);
	const bad = await runWorker({eventShortcut: 'maybe'});
	assert.equal(bad.code, 4);
	assert.match(bad.err, /on, off, check/);
});
