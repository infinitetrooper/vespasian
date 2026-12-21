'use strict';
// Hit observations with a disguised Illusion user (written before the fix, 2026-12-22). The narrowing works on what
// the player is shown (user decision 2026-12-20: "treat the illusion Pokemon as what Pokemon shown"): while Zoroark
// is disguised at the action's start, the input's slot points at the Pokémon it imitates, so the narrowing narrows
// that one's spread from a hit Zoroark made or took. The harness (engine/src/harness/calc_narrow.js) must:
//   - expect the narrowing's index to be the disguise's (the start-of-action state), never count it as an error;
//   - leave such a hit out of the truth check (the hit says nothing about the imitated Pokémon's true spread), and
//     count it visibly: tally.illusionHits {observations, leftOut, shownTruthRuledOut};
//   - still count an error when the narrowing's index differs with no disguise involved.

const test = require('node:test');
const assert = require('node:assert/strict');

const narrow = () => require('../src/harness/calc_narrow');

const IVS = {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31};
const set = (species, item, ability, moves, nature, evs) => ({name: '', species, item, ability, moves, nature, gender: '',
	evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...evs}, ivs: IVS, level: 50});
const filler = species => set(species, '', 'Run Away', ['Protect', 'Swords Dance'], 'Serious', {hp: 2, atk: 32, spe: 32});

// p1 brings all four in order (team 1234): Zoroark-Hisui leads in p1a disguised as the last one, Gardevoir (index 3)
const setup = dragonite => ({
	seed: 1,
	p1: [set('Zoroark-Hisui', '', 'Illusion', ['Shadow Ball', 'Protect', 'Nasty Plot'], 'Timid', {hp: 32, spa: 32, spe: 2}),
		filler('Pikachu'), filler('Raichu'),
		set('Gardevoir', '', 'Trace', ['Moonblast', 'Protect'], 'Modest', {hp: 32, spa: 32, def: 2})],
	p2: [dragonite, filler('Pikachu'), filler('Raichu'), filler('Raichu')],
	steps: [],
});
const DRAGONITE = set('Dragonite', '', 'Inner Focus', ['Sucker Punch', 'Iron Head', 'Protect', 'Dragon Dance'], 'Adamant',
	{hp: 2, atk: 32, spe: 32});
const ZOROARK = 0, GARDEVOIR = 3;

function play(choices, dragonite = DRAGONITE) {
	return narrow().playScenario({name: 'illusion_hit', setup: setup(dragonite), choices}, {mode: 'calc'});
}
const p2HitsOn = (events, k) => events.filter(e => e.viewer === 'p2' && e.type === 'hit' && e.k === k);
const noErrors = tally => assert.equal(tally.errors, 0, JSON.stringify(tally.errorExamples));

test('Illusion: a disguised attacker\'s hit is judged as shown (the disguise\'s index), left out of the truth check, counted', () => {
	// p1a Zoroark (shown as Gardevoir) Shadow Balls p2a Dragonite; Dragonite Dragon Dances
	const {tally, events, game} = play([{p1: 'move 1 1, move 1', p2: 'move 4, move 1'}]);
	const log = game.battle.log.join('\n');
	assert.match(log, /\|move\|p1a: Gardevoir\|Shadow Ball\|p2a: Dragonite/, 'Zoroark attacked disguised');
	assert.doesNotMatch(log, /\|replace\|/, 'the disguise held');
	noErrors(tally);
	assert.equal(p2HitsOn(events, GARDEVOIR).length, 1, 'p2 narrowed the shown Pokémon (Gardevoir)');
	assert.equal(p2HitsOn(events, ZOROARK).length, 0);
	assert.equal(tally.illusionHits.observations, 1);
	assert.equal(tally.illusionHits.leftOut, 1);
	assert.equal(tally.truthRuledOut, 0);
});

test('Illusion: a disguised target whose disguise breaks in that hit is judged by the start-of-action disguise', () => {
	// p2a Dragonite Iron Heads p1a Zoroark (shown as Gardevoir); the damage ends the Illusion
	const {tally, events, game} = play([{p1: 'move 3, move 1', p2: 'move 2 1, move 1'}]);
	const log = game.battle.log.join('\n');
	assert.match(log, /\|-damage\|p1a: Gardevoir\|/);
	assert.match(log, /\|replace\|p1a: Zoroark\|Zoroark-Hisui/, 'the hit broke the disguise');
	noErrors(tally);
	assert.equal(p2HitsOn(events, GARDEVOIR).length, 1, 'judged as the disguise shown at the action\'s start');
	assert.equal(tally.illusionHits.observations, 1);
	assert.equal(tally.illusionHits.leftOut, 1);
	assert.equal(tally.truthRuledOut, 0);
});

test('Illusion: a disguise broken earlier in the turn: the next action\'s hit is judged as the real Pokémon', () => {
	// p2a Dragonite's Sucker Punch (priority) breaks the disguise; then Zoroark, now shown as itself, Shadow Balls it
	const weak = set('Dragonite', '', 'Inner Focus', ['Sucker Punch', 'Iron Head', 'Protect', 'Dragon Dance'], 'Modest',
		{hp: 32, def: 32, spd: 2});
	const {tally, events, game} = play([{p1: 'move 1 1, move 1', p2: 'move 1 1, move 1'}], weak);
	const log = game.battle.log;
	const broke = log.findIndex(l => /^\|replace\|p1a: Zoroark/.test(l));
	const shot = log.findIndex(l => /^\|move\|p1a: Zoroark\|Shadow Ball\|p2a: Dragonite/.test(l));
	assert.ok(broke >= 0 && shot > broke, 'the disguise broke before Zoroark\'s own move');
	noErrors(tally);
	assert.equal(p2HitsOn(events, ZOROARK).length, 1, 'Zoroark\'s hit judged as Zoroark');
	assert.equal(tally.illusionHits.observations, 1, 'only the Sucker Punch into the disguise');
	assert.ok(tally.truthChecked >= 1);
	assert.equal(tally.truthRuledOut, 0);
});

test('a narrowing index that differs with no disguise involved still counts as an error', () => {
	const N = narrow();
	const {Narrowing} = require('../src/calc/narrow');
	const orig = Narrowing.prototype.observeHit;
	Narrowing.prototype.observeHit = function (args) {
		const ev = orig.call(this, args);
		return ev && !ev.skipped ? {...ev, k: ev.k + 1} : ev; // a planted mismatch
	};
	let r;
	try {
		// no Illusion user: Pikachu in p1a instead of Zoroark
		const s = setup(DRAGONITE);
		s.p1[0] = set('Pikachu', '', 'Static', ['Thunderbolt', 'Protect'], 'Timid', {hp: 2, spa: 32, spe: 32});
		r = N.playScenario({name: 'planted', setup: s, choices: [{p1: 'move 1 1, move 2', p2: 'move 4, move 1'}]}, {mode: 'calc'});
	} finally {
		Narrowing.prototype.observeHit = orig;
	}
	assert.ok(r.tally.errors >= 1, 'the planted mismatch was counted');
	assert.match(r.tally.errorExamples[0].error, /the narrowing judged team index/);
	assert.equal(r.tally.illusionHits.observations, 0);
});
