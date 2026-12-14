'use strict';
// Check 1.2 (list shape and pair rules on real requests) and 1.2f (reads only the request).
//
// Contract (engine/src/actions.js):
//   legalActions(request, {exclude?: string[]}) -> {kind: 'preview'|'move'|'switch'|'wait', actions: Action[]}
//   Action = {choice: string, slots: SlotOption[]}                       (turns)
//          | {choice: 'team ABCD', bring: [4 team positions], lead: [2 of them]}  (preview)
//   SlotOption = {type: 'move', move: 1-4, id, target: null|1|2|-1|-2, mega: boolean}
//              | {type: 'switch', to: team position 1-6} | {type: 'pass'}
//   Canonical preview choice: the two leads in ascending order, then the two benched in ascending order.
//   PREVIEW_COUNT = 90.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const {mon, RawBattle} = require('./helpers/showdown');

const P1 = [
	mon('Charizard', {item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Flamethrower', 'Dragon Pulse']}),
	mon('Gengar', {item: 'Gengarite', ability: 'Cursed Body', moves: ['Protect', 'Shadow Ball', 'Sludge Bomb', 'Imprison']}),
	mon('Indeedee-F', {item: 'Focus Sash', ability: 'Own Tempo', moves: ['Helping Hand', 'Protect', 'Psychic', 'Follow Me']}),
	mon('Garchomp', {item: 'Choice Scarf', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
	mon('Toxtricity', {item: 'Lum Berry', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst']}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
];
const P2 = [
	mon('Farigiraf', {item: 'Sitrus Berry', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Kingambit', {item: 'Leftovers', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
	mon('Milotic', {item: 'Focus Sash', ability: 'Competitive', moves: ['Protect', 'Scald', 'Recover', 'Ice Beam']}),
	mon('Sylveon', {item: 'Life Orb', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
	mon('Clefable', {item: 'Lum Berry', ability: 'Magic Guard', moves: ['Healing Wish', 'Protect', 'Moonblast', 'Follow Me']}),
	mon('Hatterene', {item: 'Charcoal', ability: 'Magic Bounce', moves: ['Healing Wish', 'Protect', 'Psychic', 'Dazzling Gleam']}),
];

function combos(arr, k) {
	if (k === 0) return [[]];
	if (arr.length < k) return [];
	const [h, ...t] = arr;
	return [...combos(t, k - 1).map(c => [h, ...c]), ...combos(t, k)];
}

test('preview: exactly 90 options, all distinct, every bring-4/lead-2 combination once, canonical strings', () => {
	const b = new RawBattle({p1: P1, p2: P2, seed: 1});
	const req = b.request('p1');
	assert.ok(req.teamPreview);
	const {legalActions, PREVIEW_COUNT} = require('../src/actions');
	assert.equal(PREVIEW_COUNT, 90);
	const list = legalActions(req);
	assert.equal(list.kind, 'preview');
	assert.equal(list.actions.length, 90);
	const seen = new Set();
	for (const a of list.actions) {
		assert.match(a.choice, /^team [1-6]{4}$/);
		assert.equal(new Set(a.bring).size, 4);
		assert.equal(a.lead.length, 2);
		for (const l of a.lead) assert.ok(a.bring.includes(l));
		const lead = a.lead.slice().sort();
		const bench = a.bring.filter(x => !a.lead.includes(x)).sort();
		assert.equal(a.choice, `team ${[...lead, ...bench].join('')}`, 'canonical order');
		seen.add(`${a.bring.slice().sort().join('')}|${lead.join('')}`);
	}
	const expected = new Set();
	for (const bring of combos([1, 2, 3, 4, 5, 6], 4)) {
		for (const lead of combos(bring, 2)) expected.add(`${bring.join('')}|${lead.join('')}`);
	}
	assert.equal(expected.size, 90);
	assert.deepEqual([...seen].sort(), [...expected].sort());
	// Showdown accepts every one of them
	for (const a of list.actions) {
		const r = b.choose('p1', a.choice);
		assert.ok(r.ok, `${a.choice}: ${r.error}`);
		b.battle.undoChoice('p1');
	}
});

test('turn 1: joint pairs, pair rules, every option accepted by Showdown', () => {
	const b = new RawBattle({p1: P1, p2: P2, seed: 2});
	b.turn('team 1234', 'team 1234');
	const req = b.request('p1');
	assert.deepEqual(req.active.map(a => !!a.canMegaEvo), [true, true], 'precondition: both actives can Mega Evolve');
	const {legalActions} = require('../src/actions');
	const list = legalActions(req);
	assert.equal(list.kind, 'move');
	const choices = new Set();
	let switchPairs = 0;
	for (const a of list.actions) {
		assert.equal(a.slots.length, 2);
		assert.ok(!choices.has(a.choice), `duplicate ${a.choice}`);
		choices.add(a.choice);
		const [x, y] = a.slots;
		if (x.type === 'switch' && y.type === 'switch') {
			switchPairs++;
			assert.notEqual(x.to, y.to, 'both slots cannot switch to the same Pokémon');
		}
		assert.ok(!(x.type === 'move' && x.mega && y.type === 'move' && y.mega), 'at most one Mega per turn');
		const r = b.choose('p1', a.choice);
		assert.ok(r.ok, `${a.choice}: ${r.error}`);
		b.battle.undoChoice('p1');
	}
	assert.equal(switchPairs, 2, 'two benched Pokémon: (3,4) and (4,3)');
	assert.ok(list.actions.some(a => a.slots[0].type === 'move' && a.slots[0].mega));
	assert.ok(list.actions.some(a => a.slots[1].type === 'move' && a.slots[1].mega));
});

test('targets: a normal move offers both foes and the partner; Helping Hand only the partner; self and spread moves no target', () => {
	const b = new RawBattle({p1: P1, p2: P2, seed: 3});
	b.turn('team 3412', 'team 1234'); // Indeedee-F slot 1, Garchomp slot 2
	const {legalActions} = require('../src/actions');
	const list = legalActions(b.request('p1'));
	const slot1 = new Map();
	for (const a of list.actions) {
		const o = a.slots[0];
		if (o.type !== 'move') continue;
		if (!slot1.has(o.id)) slot1.set(o.id, new Set());
		slot1.get(o.id).add(o.target);
	}
	assert.deepEqual([...slot1.get('psychic')].sort(), [-2, 1, 2].sort(), 'normal move: foes 1, 2 and partner -2');
	assert.deepEqual([...slot1.get('helpinghand')], [-2], 'adjacentAlly: partner only');
	assert.deepEqual([...slot1.get('protect')], [null], 'self: no target');
	const slot2 = new Map();
	for (const a of list.actions) {
		const o = a.slots[1];
		if (o.type === 'move') { if (!slot2.has(o.id)) slot2.set(o.id, new Set()); slot2.get(o.id).add(o.target); }
	}
	assert.deepEqual([...slot2.get('earthquake')], [null], 'allAdjacent spread: no target');
	assert.deepEqual([...slot2.get('rockslide')], [null], 'allAdjacentFoes spread: no target');
	assert.deepEqual([...slot2.get('dragonclaw')].sort(), [-1, 1, 2].sort(), 'slot 2 partner is -1');
});

test('exclude removes exactly the refused option (C1)', () => {
	const b = new RawBattle({p1: P1, p2: P2, seed: 4});
	b.turn('team 1234', 'team 1234');
	const {legalActions} = require('../src/actions');
	const full = legalActions(b.request('p1'));
	const drop = full.actions[3].choice;
	const less = legalActions(b.request('p1'), {exclude: [drop]});
	assert.equal(less.actions.length, full.actions.length - 1);
	assert.ok(!less.actions.some(a => a.choice === drop));
});

test('1.2f: the list builder loads no simulator code and does not depend on mutable request state', () => {
	const src = fs.readFileSync(path.resolve(__dirname, '../src/actions.js'), 'utf8');
	assert.doesNotMatch(src, /require\(['"]pokemon-showdown/, 'actions.js must not load Showdown');
	assert.doesNotMatch(src, /\.battle\b|activeRequest/, 'actions.js must not touch a battle object');
	const b = new RawBattle({p1: P1, p2: P2, seed: 5});
	b.turn('team 1234', 'team 1234');
	const req = b.request('p1');
	const deepFreeze = o => { Object.freeze(o); for (const v of Object.values(o)) if (v && typeof v === 'object') deepFreeze(v); return o; };
	const {legalActions} = require('../src/actions');
	const a = legalActions(JSON.parse(JSON.stringify(req)));
	const frozen = legalActions(deepFreeze(JSON.parse(JSON.stringify(req))));
	assert.deepEqual(frozen, a);
});

test('a wait request yields no actions', () => {
	const {legalActions} = require('../src/actions');
	const list = legalActions({wait: true, side: {name: 'P1', id: 'p1', pokemon: []}});
	assert.equal(list.kind, 'wait');
	assert.equal(list.actions.length, 0);
});

test('Revival Blessing can revive a partner that fainted on the field this turn (found in U2 throughput runs)', () => {
	// The request Showdown sent in game 3.0.417 (seed sodium,...f6f4e056): Pawmot used Revival Blessing
	// in the turn its partner Malamar fainted; the only fainted Pokémon is the active partner in slot 2.
	// Showdown accepts exactly 'switch 2' (checked on a copy of that battle: switch 1/3/4 and pass are
	// refused as invalid).
	const {legalActions} = require('../src/actions');
	const req = {forceSwitch: [true, false], side: {id: 'p2', pokemon: [
		{ident: 'p2: Pawmot', condition: '53/156', active: true, reviving: true},
		{ident: 'p2: Malamar', condition: '0 fnt', active: true},
		{ident: 'p2: Avalugg', condition: '181/181', active: false},
		{ident: 'p2: Rhyperior', condition: '201/201', active: false},
	]}};
	const l = legalActions(req);
	assert.equal(l.kind, 'switch');
	assert.deepEqual(l.actions.map(a => a.choice), ['switch 2, pass']);
});

test('Revival Blessing with no live Pokémon on the bench may also pass (found by the completeness harness, U4)', () => {
	// The request Showdown sent in completeness sample game c319 (run seed 9001; battle seed
	// sodium,...ccdd6841, turn 6): Pawmot used Revival Blessing; both benched Pokémon have fainted and none is
	// alive on the bench. Showdown counts the reviving slot as one to fill, finds no live Pokémon to send in,
	// and so gives it a pass: on a copy of that battle it accepts 'switch 3, pass', 'switch 4, pass' and
	// 'pass, pass' (the revival is skipped). Before this fix the list lacked 'pass, pass'.
	const {legalActions} = require('../src/actions');
	const req = {forceSwitch: [true, false], side: {id: 'p1', pokemon: [
		{ident: 'p1: Pawmot', condition: '64/156', active: true, reviving: true},
		{ident: 'p1: Araquanid', condition: '80/154', active: true, reviving: false},
		{ident: 'p1: Runerigus', condition: '0 fnt', active: false, reviving: false},
		{ident: 'p1: Meganium', condition: '0 fnt', active: false, reviving: false},
	]}};
	const l = legalActions(req);
	assert.equal(l.kind, 'switch');
	assert.deepEqual(l.actions.map(a => a.choice).sort(), ['pass, pass', 'switch 3, pass', 'switch 4, pass']);
});

test('forced switch: a Revival Blessing slot and a fainted slot share Showdown\'s switch count (U4)', () => {
	// Synthetic request (not seen in play): slot 1 is reviving, slot 2 fainted, one live Pokémon benched.
	// Showdown (Side.clearChoice) allows min(2 flagged, 1 live) = 1 switch-in and 1 pass; a revive uses the
	// switch-in up, after which a second switch-in makes Showdown throw ("Player somehow switched too many
	// Pokemon"), so 'switch 3, switch 4' must not be offered.
	const {legalActions} = require('../src/actions');
	const req = {forceSwitch: [true, true], side: {id: 'p1', pokemon: [
		{ident: 'p1: Pawmot', condition: '64/156', active: true, reviving: true},
		{ident: 'p1: Araquanid', condition: '0 fnt', active: true, reviving: false},
		{ident: 'p1: Runerigus', condition: '0 fnt', active: false, reviving: false},
		{ident: 'p1: Meganium', condition: '120/166', active: false, reviving: false},
	]}};
	const got = legalActions(req).actions.map(a => a.choice).sort();
	assert.deepEqual(got, ['pass, switch 4', 'switch 2, pass', 'switch 3, pass']);
});
