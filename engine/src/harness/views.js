'use strict';
// Checks 1.3a, 1.3b and 1.3c: each side receives only what it is allowed to see [B2].
//
// run({games, seed}) -> {games, natureAbsent, ownSheetUnchanged, sheetFieldsMatch, viewMatchesChannel,
//                        ownRequestOnly, decisions, examples, seed, seconds}
//   Plays random-vs-random games. A game counts for a field only if it holds for BOTH players:
//   natureAbsent        the opponent's open team sheet is in the player's view exactly once, and none of its
//                       sets carries a nature (1.3a)
//   ownSheetUnchanged   the player's own sheet in its view is byte-identical to the line Showdown wrote (1.3a)
//   sheetFieldsMatch    species, item, ability and moves on the opponent's sheet equal the opponent's true
//                       (validated) team, set by set (1.3c)
//   viewMatchesChannel  the view the game kept step by step equals Showdown's log cut for that player's
//                       channel at the end (the observation raw data is built only from the player's own view)
//   ownRequestOnly      every request the player received was its own side's (request.side.id)
// pairs({pairs, seed, plant?: 'nofilter'}) -> {pairs, identical, byKind: {nature, statpoints, both}, examples}
//   1.3b: two games identical except for p2's hidden spread (natures only, Stat Points only, or both, in
//   turn), same battle seed; p1's data at team preview (its request and its view) must be byte-identical.
//   plant 'nofilter' (control): p1's view is cut without the nature filter; pairs whose natures differ must
//   then differ.
// CLI: node engine/src/harness/views.js --games 1000 --seed 1
//      node engine/src/harness/views.js --pairs 200 --seed 1 [--plant nofilter]

const {Teams} = require('pokemon-showdown');
const {extractChannelMessages} = require('pokemon-showdown/dist/sim/battle');
const {Game} = require('../game');
const {TeamSource, validateTeam} = require('../teams');
const {RandomBot} = require('../bots/random');
const {decide} = require('../decide');
const {playerView} = require('../view');
const {Rng} = require('../rng');
const {main} = require('./cli');

const OPP = {p1: 'p2', p2: 'p1'};
const NATURES = ['Hardy', 'Lonely', 'Brave', 'Adamant', 'Naughty', 'Bold', 'Docile', 'Relaxed', 'Impish', 'Lax',
	'Timid', 'Hasty', 'Serious', 'Jolly', 'Naive', 'Modest', 'Mild', 'Quiet', 'Bashful', 'Rash', 'Calm', 'Gentle',
	'Sassy', 'Careful', 'Quirky'];
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const PAIR_KINDS = ['nature', 'statpoints', 'both'];

function sheetLines(text, side) {
	const prefix = `|showteam|${side}|`;
	return text.split('\n').filter(l => l.startsWith(prefix)).map(l => l.slice(prefix.length));
}

// Compared exactly as written (no case or spelling folding).
const id = s => String(s || '');

function checkGame(g, out, example) {
	let natureAbsent = true, ownUnchanged = true, fieldsMatch = true, channel = true;
	for (const side of ['p1', 'p2']) {
		const view = g.view(side);
		const opp = OPP[side];
		const oppSheets = sheetLines(view, opp);
		if (oppSheets.length !== 1) {
			natureAbsent = false;
			fieldsMatch = false;
			example({game: g.gameId, side, problem: `opponent sheet lines: ${oppSheets.length}`});
		} else {
			const sets = Teams.unpack(oppSheets[0]);
			if (sets.some(s => s.nature)) {
				natureAbsent = false;
				example({game: g.gameId, side, problem: 'opponent nature visible'});
			}
			const truth = Teams.unpack(g.packedTeams[opp]);
			const same = sets.length === truth.length && sets.every((s, i) =>
				id(s.species) === id(truth[i].species) && id(s.item) === id(truth[i].item) &&
				id(s.ability) === id(truth[i].ability) &&
				JSON.stringify(s.moves.map(id)) === JSON.stringify(truth[i].moves.map(id)));
			if (!same) {
				fieldsMatch = false;
				example({game: g.gameId, side, problem: 'opponent sheet differs from the true team'});
			}
		}
		const ownInView = sheetLines(view, side);
		const ownInLog = g.battle.log.filter(l => l.startsWith(`|showteam|${side}|`)).map(l => l.slice(`|showteam|${side}|`.length));
		if (ownInView.length !== 1 || JSON.stringify(ownInView) !== JSON.stringify(ownInLog)) {
			ownUnchanged = false;
			example({game: g.gameId, side, problem: 'own sheet changed'});
		}
		if (view !== playerView(g.battle.log, side)) {
			channel = false;
			example({game: g.gameId, side, problem: 'view differs from the channel cut of the whole log'});
		}
	}
	if (natureAbsent) out.natureAbsent++;
	if (ownUnchanged) out.ownSheetUnchanged++;
	if (fieldsMatch) out.sheetFieldsMatch++;
	if (channel) out.viewMatchesChannel++;
}

function run({games, seed} = {}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`views: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('views: a numeric seed is required');
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const out = {games: 0, natureAbsent: 0, ownSheetUnchanged: 0, sheetFieldsMatch: 0, viewMatchesChannel: 0,
		ownRequestOnly: 0, decisions: 0, examples: [], seed};
	const example = e => { if (out.examples.length < 10) out.examples.push(e); };
	for (let i = 0; i < games; i++) {
		const g = new Game({gameId: `v${i}`, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		let ownOnly = true;
		while (!g.ended) {
			for (const side of g.waiting()) {
				const req = g.request(side);
				if (!req || !req.side || req.side.id !== side) {
					ownOnly = false;
					example({game: g.gameId, side, problem: 'request not the player\'s own'});
				}
				decide(g, side, bots[side]);
				out.decisions++;
				if (g.ended) break;
			}
		}
		out.games++;
		if (ownOnly) out.ownRequestOnly++;
		checkGame(g, out, example);
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

/** p2's team with natures and/or Stat Points changed (66 Stat Points, at most 32 each); null if none valid. */
function variant(team, kind, rng) {
	for (let attempt = 0; attempt < 20; attempt++) {
		const copy = team.map(set => {
			const s = {...set};
			if (kind !== 'statpoints') {
				const natures = NATURES.filter(n => n !== set.nature);
				s.nature = natures[rng.int(natures.length)];
			}
			if (kind !== 'nature') {
				const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
				let left = 66;
				while (left > 0) {
					const open = STATS.filter(k => evs[k] < 32);
					const k = open[rng.int(open.length)];
					const add = Math.min(left, 32 - evs[k], 1 + rng.int(16));
					evs[k] += add;
					left -= add;
				}
				s.evs = evs;
			}
			return s;
		});
		const v = validateTeam(copy);
		if (v.ok && JSON.stringify(v.team) !== JSON.stringify(team)) return v.team;
	}
	return null;
}

/** p1's view without the nature filter (the 'nofilter' control only). */
function unfilteredView(game, side) {
	const ch = side === 'p1' ? 1 : 2;
	return extractChannelMessages(game.battle.log.join('\n'), [ch])[ch].filter(l => !l.startsWith('|t:|')).join('\n');
}

function pairs({pairs: n, seed, plant} = {}) {
	if (!(Number.isInteger(n) && n >= 1)) throw new Error(`views.pairs: bad pairs ${n}`);
	if (!Number.isFinite(seed)) throw new Error('views.pairs: a numeric seed is required');
	if (plant && plant !== 'nofilter') throw new Error(`views.pairs: unknown plant ${plant}`);
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const data = g => JSON.stringify(g.request('p1')) + '\n' + (plant === 'nofilter' ? unfilteredView(g, 'p1') : g.view('p1'));
	const out = {pairs: 0, identical: 0, byKind: {nature: 0, statpoints: 0, both: 0},
		identicalByKind: {nature: 0, statpoints: 0, both: 0}, examples: [], plant: plant || null, seed};
	while (out.pairs < n) {
		const kind = PAIR_KINDS[out.pairs % PAIR_KINDS.length];
		const t1 = src.next(), t2 = src.next();
		const t2b = variant(t2, kind, rng);
		if (!t2b) continue;
		const s = rng.u32();
		const a = new Game({gameId: `vp${out.pairs}a`, seed: s, teams: {p1: t1, p2: t2}});
		const b = new Game({gameId: `vp${out.pairs}b`, seed: s, teams: {p1: t1, p2: t2b}});
		if (!a.request('p1') || !a.request('p1').teamPreview) throw new Error('views.pairs: not at team preview');
		out.pairs++;
		out.byKind[kind]++;
		if (data(a) === data(b)) {
			out.identical++;
			out.identicalByKind[kind]++;
		} else if (out.examples.length < 5) {
			out.examples.push({pair: out.pairs - 1, kind});
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, pairs, variant};

if (require.main === module) {
	main(a => (a.pairs ? pairs({pairs: a.pairs, seed: a.seed === undefined ? 1 : a.seed, plant: a.plant}) :
		run({games: a.games || 1000, seed: a.seed === undefined ? 1 : a.seed})));
}
