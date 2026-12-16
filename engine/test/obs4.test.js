'use strict';
// Phase 4 observation (track E1): engine/src/obs4/index.js, the player's view for the full encoder. Written before
// the code. Contract (docs/verification/phase-4.md, "Code layout"):
//   const {Observer4, OBS4_VERSION} = require('../src/obs4');
//   const ob = new Observer4(side, {rules: 'open' | 'closed'}); ob.update(viewLines);
//   ob.observe(request, {facts}) -> obs4 (plain JSON):
//     {v, side, turn, preview, rules, own: [6], opp: [6], field, megaUsed: {own, opp}, megaAvailable: {own, opp},
//      revealed: [6 per opponent Pokémon: {species, item, ability, moves: {moveid: bool}}], history, counters, facts}
//   Built only from what the player is shown (its request, its own view lines, the open sheet; the facts are passed
//   in by the worker). Nothing about the opponent's spread (no nature, Stat Points, IVs, exact stats, max HP)
//   [B2, C11]. In closed mode an unrevealed opponent item, ability or move is not in obs4 at all (null / left out).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

/** A short random game; returns p1's observations (and requests) at its decisions. */
function play({n = 15, seed = 4801, rules = 'open'} = {}) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {Observer4} = require('../src/obs4');
	const src = new TeamSource({seed});
	const g = new Game({gameId: 'obs4', seed, teams: {p1: src.next(), p2: src.next()}});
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
				const request = g.request('p1');
				out.push({request, obs: ob.observe(request, {facts: null}), log: g.viewLines('p1', 0)});
			}
			decide(g, side, bots[side]);
		}
	}
	return out;
}

test('obs4 contract: version, rules flag, 6 + 6 Pokémon, revealed record, history and counters', () => {
	const {OBS4_VERSION} = require('../src/obs4');
	assert.ok(Number.isInteger(OBS4_VERSION) && OBS4_VERSION >= 1);
	const rows = play();
	assert.ok(rows.length >= 5);
	assert.ok(rows[0].obs.preview, 'the first decision is team preview');
	for (const {obs} of rows) {
		assert.equal(obs.v, OBS4_VERSION);
		assert.equal(obs.side, 'p1');
		assert.equal(obs.rules, 'open');
		assert.equal(obs.own.length, 6);
		assert.equal(obs.opp.length, 6);
		assert.equal(obs.revealed.length, 6);
		for (const k of ['field', 'megaUsed', 'megaAvailable', 'history', 'counters']) assert.ok(obs[k], k);
		for (const s of ['own', 'opp']) assert.equal(typeof obs.megaAvailable[s], 'boolean');
	}
});

test('rules must be open or closed', () => {
	const {Observer4} = require('../src/obs4');
	assert.throws(() => new Observer4('p1', {rules: 'half'}));
	assert.throws(() => new Observer4('p3', {rules: 'open'}));
});

test('nothing about the opponent\'s spread is in the observation [B2, C11]', () => {
	const bad = /"(nature|evs|ivs|stats|maxhp|statPoints)"\s*:/;
	for (const rules of ['open', 'closed']) {
		for (const {obs} of play({rules})) {
			for (const m of obs.opp) assert.doesNotMatch(JSON.stringify(m), bad);
			assert.doesNotMatch(JSON.stringify(obs.revealed), bad);
		}
	}
});

test('open sheets: the opponent\'s items, abilities and moves are all there', () => {
	for (const {obs} of play({rules: 'open'})) {
		for (const m of obs.opp) {
			assert.ok(m.item !== null && m.item !== undefined, `${m.species} item`);
			assert.ok(m.ability, `${m.species} ability`);
			assert.ok(m.moves.length >= 1);
		}
	}
});

test('closed sheets: an unrevealed opponent detail is left out; a used move appears with its reveal', () => {
	const rows = play({rules: 'closed', n: 25});
	const first = rows[0].obs;
	for (let i = 0; i < 6; i++) {
		assert.equal(first.revealed[i].item, false);
		assert.equal(first.revealed[i].ability, false);
		assert.equal(first.opp[i].item, null, 'unrevealed item is not in the closed-sheet observation');
		assert.equal(first.opp[i].ability, null);
		assert.equal(first.opp[i].moves.length, 0);
	}
	// every move the opponent is shown using appears in the record, and only those
	const last = rows[rows.length - 1];
	const used = new Set();
	for (const line of last.log) {
		const m = /^\|move\|p2[ab]: ([^|]+)\|([^|]+)/.exec(line);
		if (m && !/\[from\]/.test(line)) used.add(`${m[1]}|${m[2].toLowerCase().replace(/[^a-z0-9]/g, '')}`);
	}
	for (let i = 0; i < 6; i++) {
		const mon = last.obs.opp[i];
		for (const id of mon.moves.map(x => x.id)) {
			assert.equal(last.obs.revealed[i].moves[id], true, `${mon.species} ${id} shown but not revealed`);
		}
		for (const [id, rev] of Object.entries(last.obs.revealed[i].moves)) {
			if (rev) assert.ok(mon.moves.some(x => x.id === id), `${mon.species} ${id} revealed but not shown`);
		}
	}
	assert.ok(used.size > 0, 'the opponent used some move in the sample');
});

test('facts are passed through as given', () => {
	const {Observer4} = require('../src/obs4');
	const rows = play({n: 2});
	const ob = new Observer4('p1', {rules: 'open'});
	ob.update(rows[0].log);
	const facts = {v: 1, side: 'p1', groups: {}};
	assert.deepEqual(ob.observe(rows[0].request, {facts}).facts, facts);
});

test('the observer reads no battle object and no simulator internals', () => {
	const dir = path.join(__dirname, '../src/obs4');
	for (const f of fs.readdirSync(dir).filter(x => x.endsWith('.js'))) {
		const src = fs.readFileSync(path.join(dir, f), 'utf8');
		assert.doesNotMatch(src, /\.battle\b|sim\/battle|factInput|readState/, `${f} reaches into the battle`);
	}
});

test('own Pokémon left behind at team preview keep the stats and max HP the preview request showed', () => {
	const rows = play({n: 6});
	const first = rows[0].obs;
	const later = rows.find(r => !r.obs.preview);
	assert.ok(later, 'a turn decision');
	const left = later.obs.own.filter(m => !m.brought);
	assert.equal(left.length, 2);
	for (const m of left) {
		const atPreview = first.own.find(x => x.key === m.key);
		assert.ok(m.stats && m.maxhp, `${m.name} keeps its stats`);
		assert.deepEqual(m.stats, atPreview.stats);
		assert.equal(m.maxhp, atPreview.maxhp);
	}
});

test('a cosmetic form is given as its base species (the dictionary has no entry for the form itself)', () => {
	const {Observer4} = require('../src/obs4');
	const {Teams} = require('pokemon-showdown');
	const ob = new Observer4('p1', {rules: 'open'});
	const team = Teams.pack(Teams.import('Furfrou-Dandy @ Leftovers\nAbility: Fur Coat\nLevel: 50\n- Protect\n'));
	ob.update(['|player|p1|P1||', '|player|p2|P2||', `|showteam|p2|${team}`, '|poke|p2|Furfrou-Dandy, L50, M|']);
	const obs = ob.observe({teamPreview: true, side: {pokemon: []}}, {facts: null});
	assert.equal(obs.opp[0].species, 'furfrou');
	assert.equal(obs.opp[0].name, 'Furfrou-Dandy');
});

test('Illusion beside its disguise: the opponent slot keeps its disguised Pokémon (the sheet\'s Illusion user), the newcomer is the real one', () => {
	// Found by the 4.16 bench (merge step): Zoroark-Hisui disguised as a teammate, then that teammate switches in beside
	// it. The view shows the same name in both slots; the one already there is the Illusion user (Illusion copies a
	// Pokémon in the back, so the newcomer is the real one). The facts name both slots, so both must be on the board.
	const {Teams} = require('pokemon-showdown');
	const {Game} = require('../src/game');
	const {Observer4} = require('../src/obs4');
	const sc = JSON.parse(fs.readFileSync(path.join(__dirname, '../../tests/phase4/positions/history/illusion-opp-revealed.json'), 'utf8'));
	// p2 brings Zoroark-Hisui (disguised as Sinistcha, its 4th) and Garchomp; Garchomp switches out to Sinistcha
	const g = new Game({gameId: 'illusion-beside', seed: sc.seed, teams: {p1: Teams.import(sc.teams.p2), p2: Teams.import(sc.teams.p1)}});
	for (const [side, choice] of [['p1', 'team 1234'], ['p2', 'team 1234'], ['p1', 'move protect, move protect'],
		['p2', 'move protect, switch 4']]) {
		const r = g.choose(side, choice);
		assert.ok(r.ok, `${side} ${choice}: ${r.message || r.kind}`);
	}
	const lines = g.viewLines('p1', 0);
	assert.ok(lines.some(l => l.startsWith('|switch|p2a: Sinistcha')), 'Zoroark-Hisui leads disguised as Sinistcha');
	assert.ok(lines.some(l => l.startsWith('|switch|p2b: Sinistcha')), 'the real Sinistcha comes in beside it');
	const ob = new Observer4('p1', {rules: 'open'});
	ob.update(lines);
	const o = ob.observe(g.requestAndLegal('p1').request, {facts: null});
	const at = pos => o.opp.filter(m => m.position === pos).map(m => m.name);
	assert.deepEqual(at(0), ['Zoroark-Hisui']);
	assert.deepEqual(at(1), ['Sinistcha']);
	const closed = new Observer4('p1', {rules: 'closed'});
	closed.update(lines);
	const c = closed.observe(g.requestAndLegal('p1').request, {facts: null});
	assert.deepEqual(c.opp.filter(m => m.position === 0).map(m => m.name), ['Zoroark-Hisui']);
	assert.equal(c.opp.find(m => m.name === 'Zoroark-Hisui').ability, null, 'closed: the ability stays unrevealed');
});
