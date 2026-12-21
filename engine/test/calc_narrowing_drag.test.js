'use strict';
// Check 3.11a / 4.20 (truth never ruled out) when the hit itself forces a switch (written before the fix,
// 2026-12-22). Found in 4.20 shard 9, game cn2872800639-48, turn 2: p1a Dragonite's Heat Wave hit Primarina, whose
// Red Card dragged Volcarona into p1a. The narrowing (engine/src/calc/narrow.js) used the start-of-action input's
// hidden index (Dragonite) and was right; the harness read the hidden Pokémon from the slot after the action
// (Volcarona) and compared Volcarona's true spread with Dragonite's narrowing: a false "truth ruled out".
// The harness must judge the Pokémon that was in the slot when the action started, and the index it judges must be
// the index the narrowing used.

const test = require('node:test');
const assert = require('node:assert/strict');

const narrow = () => require('../src/harness/calc_narrow');

const IVS = {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31};
const set = (species, item, ability, moves, nature, evs) => ({name: '', species, item, ability, moves, nature, gender: '',
	evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...evs}, ivs: IVS, level: 50});
const filler = species => set(species, '', 'Run Away', ['Protect', 'Swords Dance'], 'Serious', {hp: 2, atk: 32, spe: 32});

const SETUP = {
	seed: 1,
	// p1a: the attacker (hidden from p2); p1's bench: two Pokémon Red Card can drag in (indices 2 and 3)
	p1: [set('Dragonite', '', 'Inner Focus', ['Extreme Speed', 'Protect'], 'Adamant', {hp: 2, atk: 32, spe: 32}),
		filler('Pikachu'),
		set('Volcarona', '', 'Flame Body', ['Quiver Dance', 'Protect'], 'Timid', {hp: 2, spa: 32, spe: 32}),
		set('Incineroar', '', 'Blaze', ['Fake Out', 'Protect'], 'Careful', {hp: 32, spd: 32, def: 2})],
	// p2a: Primarina holding Red Card (the target of the hit)
	p2: [set('Primarina', 'Red Card', 'Torrent', ['Calm Mind', 'Protect'], 'Modest', {hp: 32, spa: 32, def: 2}),
		filler('Pikachu'), filler('Raichu'), filler('Raichu')],
	steps: [],
};

test('3.11a: a hit that forces a switch (Red Card) judges the attacker\'s own spread, never the Pokémon dragged in', () => {
	const N = narrow();
	const W = N.Watcher.prototype;
	// record every truth the harness judges, with the hit's request
	const judged = [];
	const origTruth = W._truth;
	W._truth = function (v, ev, row, truthText, info) {
		if (info.type === 'hit') {
			judged.push({v, k: ev.k, truthText, attacker: info.request.attacker, target: info.request.target, kind: info.observation.kind});
		}
		return origTruth.call(this, v, ev, row, truthText, info);
	};
	let r;
	try {
		// p1a Dragonite: Extreme Speed into p2a Primarina; everyone else waits
		r = N.playScenario({name: 'red_card_drag', setup: SETUP, choices: [{p1: 'move 1 1, move 2', p2: 'move 1, move 2'}]},
			{mode: 'calc'});
	} finally {
		W._truth = origTruth;
	}
	const {tally, events, game} = r;
	const log = game.battle.log.join('\n');
	assert.match(log, /\|-enditem\|p2a: Primarina\|Red Card/, 'Red Card activated');
	assert.match(log, /\|drag\|p1a: (Volcarona|Incineroar)/, 'Red Card dragged a bench Pokémon into p1a');
	const dragonite = game.battle.sides[0].team.findIndex(s => s.species === 'Dragonite');
	assert.equal(dragonite, 0);
	// p2 saw its own Primarina's exact HP loss: the hidden Pokémon is the attacker in p1a, Dragonite
	const p2hits = events.filter(e => e.viewer === 'p2' && e.type === 'hit');
	assert.ok(p2hits.length >= 1, 'p2 made a hit observation');
	for (const e of p2hits) assert.equal(e.k, dragonite, 'the observation is about Dragonite (team index 0)');
	const p2judged = judged.filter(j => j.v === 'p2' && j.attacker === 'p1a');
	assert.ok(p2judged.length >= 1, 'the truth was judged for p2\'s observation');
	const spreadText = s => `${s.nature}:${['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(x => s.evs[x] || 0).join('/')}`;
	for (const j of p2judged) {
		assert.equal(j.k, dragonite);
		assert.equal(j.truthText, spreadText(SETUP.p1[0]), 'the truth judged is Dragonite\'s own spread');
	}
	assert.equal(tally.truthRuledOut, 0, '3.11a');
	assert.equal(tally.errors, 0, JSON.stringify(tally.errorExamples));
});
