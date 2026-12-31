'use strict';
// Added in U3 (the plan allows adding checks, never removing them): the generator, the Rust side's reading of the
// packed input, the request packing, the 'not computed' schema skeleton (3.12a), the review-record format (3.1c),
// the coverage rule (3.1b) on synthetic tables, and the binding's production and planted refusals (3.17d, 3.19a,
// 3.21). Expected Showdown values are never typed here: the tests check structure and refusals.

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {spawnSync} = require('node:child_process');
const {turnOne, preview, P2_ILLUSION} = require('./helpers/calc_fixtures');

const ROOT = path.resolve(__dirname, '..', '..');
const gen = () => require('../tools/calc_gen');
const binding = () => require('../src/calc/binding');
const state = () => require('../src/calc/state');
const pack = () => require('../src/calc/pack');
const facts = () => require('../src/calc/facts');
const coverage = () => require('../src/harness/calc_coverage');
const manifest = () => require('../src/calc/manifest');
const tmpdir = () => fs.mkdtempSync(path.join(os.tmpdir(), 'vesp-calcgen-'));

test('every generated file is what a fresh generation from the pinned Showdown gives', () => {
	const r = spawnSync(process.execPath, [path.join(ROOT, 'engine/tools/calc_gen.js'), 'check'], {encoding: 'utf8'});
	assert.equal(r.status, 0, r.stderr);
});

test('the Rust side decodes exactly the input the state reader wrote (real battles, both views)', () => {
	const calc = binding().load({mode: 'verify'});
	const battles = [turnOne().battle, preview().battle, turnOne({p2: P2_ILLUSION}).battle];
	let n = 0;
	for (const b of battles) {
		for (const side of ['p1', 'p2']) {
			for (const trueSpreads of [false, true]) {
				const input = state().readState(b, side, {trueSpreads});
				assert.deepEqual(calc.decodeInput(input), input);
				n++;
			}
		}
	}
	assert.equal(n, 12);
});

test('a string outside the dictionary travels as an extra string and decodes back', () => {
	const calc = binding().load({mode: 'verify'});
	const input = state().readState(turnOne().battle, 'p1', {trueSpreads: true});
	input.sides.p1.mons[0].name = 'A nickname not in Showdown';
	const packed = pack().packState(input);
	assert.ok(packed.strings.includes('A nickname not in Showdown'));
	assert.deepEqual(calc.decodeInput(input), input);
});

test('requests pack to six integers and bad requests are refused', () => {
	const p = pack();
	const packed = p.packState(state().readState(turnOne().battle, 'p1'));
	const req = p.packRequest({attacker: 'p1b', target: 'p2a', move: 'thunderbolt'}, packed);
	assert.deepEqual([...req.slice(0, 4)], [0, 1, 1, 0]);
	assert.equal(p.DICT[req[4] - 1], 'thunderbolt');
	assert.equal(req[5], 1);
	assert.equal(p.REQUEST_FIELDS.length, req.length);
	assert.throws(() => p.packRequest({attacker: 'p3a', target: 'p2a', move: 'thunderbolt'}, packed));
	assert.throws(() => p.packRequest({attacker: 'p1a', target: 'p2a', move: ''}, packed));
	assert.throws(() => p.packRequest({attacker: 'p1a', target: 'p2a', move: 'tackle', hit: 0}, packed));
	const calc = binding().load({mode: 'verify'});
	assert.throws(() => calc.damagePacked(packed, Int32Array.from([0, 0, 1, 0, req[4]])), /request/);
	const bad = {ints: packed.ints.slice(0, packed.ints.length - 1), strings: packed.strings};
	assert.throws(() => calc.damagePacked(bad, req), /packed input/);
});

test('3.12a every calculator answer carries the \'not computed\' marker; a marked one carries no values', () => {
	const calc = binding().load({mode: 'verify'});
	const input = state().readState(turnOne().battle, 'p1', {trueSpreads: true});
	for (const [attacker, target, move] of [['p1a', 'p2a', 'dragonclaw'], ['p1b', 'p2b', 'thunderbolt'], ['p1a', 'p1b', 'earthquake']]) {
		const r = calc.damage(input, {attacker, target, move});
		assert.ok(Object.hasOwn(r, 'notComputed'));
		if (r.notComputed) {
			assert.ok(r.notComputed.cause);
			for (const k of ['kind', 'rolls', 'critRolls', 'typeMod', 'accuracy']) assert.equal(r[k], null, k);
		}
	}
});

test('3.12a the schema check names facts without the marker, marked facts without a cause, and non-neutral values', () => {
	const {markerProblems, NEUTRAL, FACT_GROUPS} = facts();
	assert.equal(FACT_GROUPS.length, 6);
	const good = {attacker: 'p1a', target: 'p2a', move: 'x', group: 'active', notComputed: false, rolls: [1]};
	const marked = {attacker: 'p1a', target: 'p2b', move: 'x', group: 'active', notComputed: {cause: 'illusion'}, ...NEUTRAL};
	assert.deepEqual(markerProblems([good, marked]), []);
	assert.equal(markerProblems({groups: {active: [{attacker: 'p1a', target: 'p2a', move: 'x'}], preview: null}}).length, 1);
	assert.equal(markerProblems([{...marked, notComputed: {}}]).length, 1);
	assert.equal(markerProblems([{...marked, rolls: [1, 2]}]).length, 1);
});

test('handler rows: every event is of an allowed form, and the forms find the entries they should', () => {
	const g = gen();
	const rows = g.handlerRows();
	const events = new Set(g.DAMAGE_SPEED_EVENTS);
	const codeFns = new Set(g.CODE_FUNCTIONS.map(x => x[1]));
	const dataFields = new Set([...Object.keys(g.MOVE_DATA_FIELDS), ...Object.keys(g.ABILITY_DATA_FIELDS)]);
	for (const r of rows) {
		assert.ok(r.events.length > 0);
		for (const e of r.events) {
			const base = e.replace(/^condition\./, '');
			const m = /^on(Ally|Foe|Source|Any)?([A-Z][A-Za-z]*)$/.exec(base);
			const ok = (m && events.has(m[2])) || ['basePowerCallback', 'damageCallback'].includes(e) ||
				(e.startsWith('code:') && codeFns.has(e.slice(5))) || (e.startsWith('data:') && dataFields.has(e.slice(5)));
			assert.ok(ok, `${r.kind}:${r.id} event ${e}`);
		}
	}
	const has = (key, ev) => rows.some(r => `${r.kind}:${r.id}` === key && r.events.includes(ev));
	// each rule finds at least one entry it is written for (read from Showdown, so a broken rule shows here)
	assert.ok(has('ability:levitate', 'code:isGrounded'), 'code: Levitate in isGrounded');
	assert.ok(has('condition:brn', 'code:modifyDamage'), 'code: burn in modifyDamage');
	assert.ok(has('move:foulplay', 'data:overrideOffensivePokemon'), 'data: Foul Play');
	assert.ok(has('move:bodypress', 'data:overrideOffensiveStat'), 'data: Body Press');
	assert.ok(rows.some(r => r.kind === 'move' && r.events.includes('basePowerCallback')), 'basePowerCallback');
	assert.ok(rows.some(r => r.kind === 'move' && r.events.some(e => e.startsWith('condition.') && e.endsWith('ModifySpe'))), 'a side condition on speed');
	assert.ok(rows.some(r => r.kind === 'item' && r.events.includes('onModifyAtk')), 'an item on attack');
	assert.ok(rows.some(r => r.kind === 'condition' && r.events.includes('onWeatherModifyDamage')), 'a weather');
	assert.ok(!rows.some(r => r.kind === 'item' && r.id === 'leftovers'), 'Leftovers changes no damage or speed');
});

test('3.1c the review record format: current table, every not-affecting row confirmed, nothing else', () => {
	const dir = tmpdir();
	const table = path.join(dir, 'handler-table.json');
	const rows = [
		{kind: 'item', id: 'a', events: ['onBasePower'], status: 'not_affecting', reason: 'r'},
		{kind: 'item', id: 'b', events: ['onBasePower'], status: 'not_computed', cause: 'c'},
	];
	fs.writeFileSync(table, JSON.stringify({rows}));
	const sha = crypto.createHash('sha256').update(fs.readFileSync(table)).digest('hex');
	const {reviewProblems, reviewRequest} = coverage();
	assert.deepEqual(reviewRequest({table}).map(x => x.key), ['item:a']);
	const ok = {tableSha256: sha, reviewer: 'independent reviewer agent', rows: {'item:a': {confirmed: true, note: 'n'}}};
	assert.deepEqual(reviewProblems({table, review: ok}), []);
	assert.equal(reviewProblems({table, review: {...ok, tableSha256: '0'.repeat(64)}}).length, 1);
	assert.equal(reviewProblems({table, review: {...ok, rows: {'item:a': {confirmed: false}}}}).length, 1);
	assert.equal(reviewProblems({table, review: {...ok, rows: {...ok.rows, 'item:b': {confirmed: true}}}}).length, 1);
	assert.equal(reviewProblems({table, review: {...ok, reviewer: ''}}).length, 1);
	assert.equal(reviewProblems({table, review: path.join(dir, 'none.json')}).length, 1);
});

test('3.1b the coverage rule on a synthetic table: handlers must run, handlerless rows need presence', () => {
	const input = state().readState(turnOne().battle, 'p1', {trueSpreads: true});
	const atk = input.sides.p1.mons[input.sides.p1.active[0]];
	const tgt = input.sides.p2.mons[input.sides.p2.active[0]];
	const rows = [
		{kind: 'item', id: 'choiceband', events: ['onModifyAtk'], status: 'ported'},
		{kind: 'ability', id: tgt.ability, events: ['code:isGrounded'], status: 'ported'},
		{kind: 'ability', id: atk.ability, events: ['onModifyAtk'], status: 'ported'},
		{kind: 'item', id: 'lifeorb', events: ['onModifyDamage'], status: null},
		{kind: 'move', id: 'dragonclaw', events: ['onBasePower'], status: 'not_computed', cause: 'x'},
	];
	const scen = [{input, request: {attacker: 'p1a', target: 'p2a', move: 'dragonclaw'}, handlers: ['item:choiceband']}];
	const c = coverage().coverage({rows, scenarios: scen});
	assert.equal(c.covered['item:choiceband'], 1, 'its handler ran');
	assert.equal(c.covered[`ability:${tgt.ability}`], 1, 'handlerless row present');
	assert.equal(c.covered[`ability:${atk.ability}`], undefined, 'present but its handler did not run');
	const missing = new Set(c.missing.map(m => `${m.kind}:${m.id}`));
	assert.ok(missing.has('item:lifeorb'), 'a required row with no status is missing');
	assert.ok(!missing.has('move:dragonclaw'), 'a not-computed row is not missing');
	assert.ok(!missing.has('item:choiceband'));
});

test('3.19a / 3.21 production load: a matching manifest loads; another build is refused (code BUILD)', () => {
	const m = manifest();
	const sources = JSON.parse(fs.readFileSync(m.SOURCES_PATH, 'utf8'));
	const current = m.showdownState(Object.keys(sources.files));
	const {load, CalcLoadError} = binding();
	const hash = load({mode: 'verify'}).buildHash();
	const dir = tmpdir();
	const good = path.join(dir, 'good.json');
	fs.writeFileSync(good, JSON.stringify({...current, build_hash: hash}));
	const calc = load({mode: 'production', manifestPath: good});
	assert.equal(calc.binding, 'napi-rs');
	assert.equal(calc.buildHash(), hash);
	const other = path.join(dir, 'other.json');
	fs.writeFileSync(other, JSON.stringify({...current, build_hash: 'f'.repeat(64)}));
	assert.throws(() => load({mode: 'production', manifestPath: other}), e => e instanceof CalcLoadError && e.code === 'BUILD');
	assert.throws(() => load({mode: 'production', manifestPath: path.join(dir, 'none.json')}),
		e => e instanceof CalcLoadError && e.code === 'MANIFEST');
});

test('3.13b the production addon is refused where the planted one is asked for, and never planted', () => {
	const {load, DEFAULT_ADDON, CalcLoadError} = binding();
	assert.throws(() => load({mode: 'verify', planted: true, addonPath: DEFAULT_ADDON}),
		e => e instanceof CalcLoadError && e.code === 'BUILD');
	assert.throws(() => load({mode: 'production', planted: true}), e => e instanceof CalcLoadError);
	assert.equal(load({mode: 'verify'}).planted, false);
});
