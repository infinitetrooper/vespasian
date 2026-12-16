'use strict';
// Track E2's scenario player for the history checks (4.25a), independent of the full observer and encoder:
//   node engine/tools/history4.js scenario <file.json>
// plays a scripted position (tests/phase4/positions/history/*.json; format in tests/phase4/scripted.py) through the
// engine's Game, feeds the view side's own view lines to History (engine/src/obs4/history.js) with the scenario's
// rules, and prints one JSON object:
//   {snapshot, tokens: [12 labels, '' for none], token_of: {'own:<key>' | 'opp:<key>': index}}
// tokens are the view side's sheet in team order, then the opponent's: the same labels Encoder4.explain uses
// ('own:Garchomp', 'opp:Rotom-Wash'). tests/phase4/test_history.py encodes the snapshot with
// vespasian/encoder/history.py and compares the expected values.
//
//   node engine/tools/history4.js oracle --games N --seed S [--turns T] [--require move1,move2]
// A test and development check: at every p1 decision of N random games, History's open-sheet counters and timers
// are compared with Showdown's own state (durations, Protect counter, choice lock, last move); this tool may read
// the battle object for that, History itself never does.
//
//   node engine/tools/history4.js pairs --games N --seed S [--rules closed|open] [--turns T]
// 4.25b at track level: N random games (random bots, teams from TeamSource) seen by p1. The pair of each p1
// decision is (a) History on p1's real view lines and (b) History on the same lines with the opponent's open sheet
// rewritten: every opponent set gets another item (one of the items History's timers and locks depend on), another
// ability and other moves. Under closed sheets that sheet is information p1 has not observed, so a and b must
// encode identically; under open sheets they may differ (the self-test that the comparison can fail). One JSON
// line per decision: {a: {snapshot, tokens, token_of}, b: {...}, meta: {game, turn, sheetDiffers}}.

const fs = require('node:fs');
const {Teams} = require('pokemon-showdown');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {Game} = require('../src/game');
const {History} = require('../src/obs4/history');

const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const baseKey = name => {
	const sp = DEX.species.get(name);
	return toID(sp.exists ? sp.baseSpecies : name);
};

function play(sc) {
	const teams = {p1: Teams.import(sc.teams.p1), p2: Teams.import(sc.teams.p2)};
	const g = new Game({gameId: sc.name, seed: sc.seed, teams});
	for (const [side, choice] of sc.choices) {
		const r = g.choose(side, choice);
		if (!r.ok) throw new Error(`${sc.name}: choice ${side} '${choice}' refused: ${r.message || r.kind}`);
	}
	const view = sc.view;
	const lines = g.viewLines(view, 0);
	const turns = lines.filter(l => l.startsWith('|turn|'));
	const turn = turns.length ? +turns[turns.length - 1].split('|')[2] : 0;
	const want = sc.at === 'preview' ? 0 : sc.at.turn;
	if (turn !== want || !g.waiting().includes(view)) {
		throw new Error(`${sc.name}: the script ends at turn ${turn} (waiting: ${g.waiting()}), not at turn ${want}`);
	}
	const h = new History(view, {rules: sc.rules || 'open'});
	h.update(lines);
	// as Observer4 does: the viewer's own active Pokémon from its request (Illusion)
	const req = g.requestAndLegal(view).request;
	if (req && req.side && !req.teamPreview) {
		h.ownActive(req.side.pokemon.map((p, i) => ({pos: i, species: String(p.details).split(',')[0], active: p.active}))
			.filter(x => x.pos < 2 && x.active));
	}
	const tokens = [];
	const tokenOf = {};
	const opp = view === 'p1' ? 'p2' : 'p1';
	for (const [rel, side] of [['own', view], ['opp', opp]]) {
		const sets = teams[side];
		for (let i = 0; i < 6; i++) {
			const set = sets[i];
			if (!set) {
				tokens.push('');
				continue;
			}
			tokenOf[`${rel}:${baseKey(set.species || set.name)}`] = tokens.length;
			tokens.push(`${rel}:${set.species || set.name}`);
		}
	}
	return {snapshot: h.snapshot(), tokens, token_of: tokenOf};
}

const ALT_ITEMS = ['heatrock', 'damprock', 'smoothrock', 'icyrock', 'lightclay', 'terrainextender', 'choiceband',
	'choicescarf', 'choicespecs'];
const ALT_ABILITIES = ['pressure', 'intimidate', 'levitate'];
const ALT_MOVES = ['tailwind', 'trickroom', 'protect', 'encore'];

/** The opponent's |showteam| line with every set's item, ability and moves replaced by others. */
function rewriteSheet(line, oppSide, k) {
	const prefix = `|showteam|${oppSide}|`;
	if (!line.startsWith(prefix)) return line;
	const sets = Teams.unpack(line.slice(prefix.length));
	sets.forEach((set, i) => {
		const items = ALT_ITEMS.filter(x => x !== toID(set.item));
		set.item = items[(i + k) % items.length];
		set.ability = ALT_ABILITIES.filter(x => x !== toID(set.ability))[(i + k) % 2];
		set.moves = ALT_MOVES.filter(m => !set.moves.map(toID).includes(m)).slice(0, Math.max(1, set.moves.length));
	});
	return prefix + Teams.pack(sets);
}

function* pairs({games, seed, rules = 'closed', turns = 12}) {
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	for (let n = 0; n < games; n++) {
		const gseed = (seed + 7919 * n) >>> 0;
		const src = new TeamSource({seed: gseed});
		const teams = {p1: src.next(), p2: src.next()};
		const g = new Game({gameId: `pair${n}`, seed: gseed, teams});
		const bots = {p1: new RandomBot({seed: gseed ^ 0x11}), p2: new RandomBot({seed: gseed ^ 0x22})};
		const ha = new History('p1', {rules});
		const hb = new History('p1', {rules});
		const tokens = [];
		const tokenOf = {};
		for (const [rel, side] of [['own', 'p1'], ['opp', 'p2']]) {
			for (const set of teams[side]) {
				tokenOf[`${rel}:${baseKey(set.species || set.name)}`] = tokens.length;
				tokens.push(`${rel}:${set.species || set.name}`);
			}
		}
		let seen = 0;
		let sheetDiffers = false;
		let turn = 0;
		for (let guard = 0; !g.ended && guard < 5000; guard++) {
			const lines = g.viewLines('p1', seen);
			seen += lines.length;
			for (const l of lines) {
				const b = rewriteSheet(l, 'p2', n);
				if (b !== l) sheetDiffers = true;
				if (l.startsWith('|turn|')) turn = +l.split('|')[2];
				ha.line(l);
				hb.line(b);
			}
			if (turn > turns) break;
			const waiting = g.waiting();
			if (waiting.includes('p1')) {
				yield {a: {snapshot: ha.snapshot(), tokens, token_of: tokenOf},
					b: {snapshot: hb.snapshot(), tokens, token_of: tokenOf}, meta: {game: n, seed: gseed, turn, sheetDiffers}};
			}
			for (const side of waiting) decide(g, side, bots[side]);
		}
	}
}

/** Test and dev-run oracle: History (open sheets, p1) against Showdown's own state at every p1 decision. */
function oracle({games, seed, turns = 25, require: need = null}) {
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const out = [];
	const occurs = {weather: 0, terrain: 0, trickroom: 0, tailwind: 0, screens: 0, encore: 0, disable: 0, taunt: 0,
		choice: 0, rampage: 0, streak: 0, firstTurn: 0};
	let decisions = 0;
	for (let n = 0; n < games; n++) {
		const gseed = (seed + 104729 * n) >>> 0;
		const src = new TeamSource({seed: gseed});
		const teams = {p1: src.next(), p2: src.next()};
		if (need) {
			// --require: keep only games where some set has one of these moves (to exercise a rare counter)
			const has = [...teams.p1, ...teams.p2].some(set => set.moves.some(mv => need.includes(toID(mv))));
			if (!has) continue;
		}
		const g = new Game({gameId: `oracle${n}`, seed: gseed, teams});
		const bots = {p1: new RandomBot({seed: gseed ^ 1}), p2: new RandomBot({seed: gseed ^ 2})};
		const h = new History('p1', {rules: 'open'});
		let seen = 0;
		for (let guard = 0; !g.ended && guard < 5000 && g.battle.turn <= turns; guard++) {
			const lines = g.viewLines('p1', seen);
			seen += lines.length;
			h.update(lines);
			const waiting = g.waiting();
			if (waiting.includes('p1') && g.battle.turn >= 1) {
				decisions++;
				// the observer passes the viewer's own active Pokémon from its request (Illusion), as Observer4 does
				const req = g.requestAndLegal('p1').request;
				if (req && req.side && !req.teamPreview) {
					h.ownActive(req.side.pokemon.map((p, i) => ({pos: i, species: String(p.details).split(',')[0],
						active: p.active})).filter(x => x.pos < 2 && x.active));
				}
				const s = h.snapshot();
				const b = g.battle;
				// Illusion: while an opponent's disguise is up the view lines name the disguise, so that Pokémon's
				// counters follow what is shown, not the hidden truth; those mismatches (and only those) are counted
				// apart (illusion: true) and do not fail the comparison. The viewer's own side and an opponent whose
				// Illusion has broken must match.
				// (the disguised Pokémon's own record, and the record of the Pokémon it is disguised as)
				const disguised = new Set();
				for (const p of b.p2.active) {
					if (!p || !p.illusion) continue;
					disguised.add(`opp:${toID(p.baseSpecies.baseSpecies)}`);
					disguised.add(`opp:${toID(p.illusion.baseSpecies.baseSpecies)}`);
				}
				const bad = (what, got, want) => out.push({game: n, seed: gseed, turn: b.turn, what, got, want,
					illusion: [...disguised].some(k => what.startsWith(k + ' ') || what === k)});
				if (b.field.weather) occurs.weather++;
				if (b.field.terrain) occurs.terrain++;
				if (b.field.pseudoWeather.trickroom) occurs.trickroom++;
				for (const side of [b.p1, b.p2]) {
					if (side.sideConditions.tailwind) occurs.tailwind++;
					if (side.sideConditions.reflect || side.sideConditions.lightscreen || side.sideConditions.auroraveil) occurs.screens++;
					for (const p of side.active) {
						if (!p || p.fainted) continue;
						for (const k of ['encore', 'disable', 'taunt', 'lockedmove']) if (p.volatiles[k]) occurs[k === 'lockedmove' ? 'rampage' : k]++;
						if (p.volatiles.choicelock && p.getItem().isChoice) occurs.choice++;
						if (p.volatiles.stall) occurs.streak++;
						if (p.activeMoveActions === 0) occurs.firstTurn++;
					}
				}
				const W = s.field.weather;
				const wantW = b.field.weather ? b.field.weatherState.duration || 0 : 0;
				if (W.id !== toID(b.field.weather) || (W.turnsLeft || 0) !== wantW || !W.known) {
					bad('weather', W, [b.field.weather, wantW]);
				}
				const T = s.field.terrain;
				const wantT = b.field.terrain ? b.field.terrainState.duration || 0 : 0;
				if (T.id !== toID(b.field.terrain) || (T.turnsLeft || 0) !== wantT || !T.known) bad('terrain', T, wantT);
				const tr = b.field.pseudoWeather.trickroom;
				if (s.field.trickRoom.turnsLeft !== (tr ? tr.duration : 0)) bad('trickroom', s.field.trickRoom, tr && tr.duration);
				for (const [rel, side] of [['own', b.p1], ['opp', b.p2]]) {
					const tw = side.sideConditions.tailwind;
					if (s.field.tailwind[rel].turnsLeft !== (tw ? tw.duration : 0)) bad(`${rel} tailwind`, s.field.tailwind[rel], tw && tw.duration);
					for (const sc of ['reflect', 'lightscreen', 'auroraveil']) {
						const c = side.sideConditions[sc];
						const got = s.field.screens[rel][sc];
						if (got.turnsLeft !== (c ? c.duration : 0) || !got.known) bad(`${rel} ${sc}`, got, c && c.duration);
					}
					for (const p of side.pokemon) {
						const key = `${rel}:${toID(p.baseSpecies.baseSpecies)}`;
						const M = s.mons[key];
						if (!M) { bad('missing mon', key, null); continue; }
						if (!p.isActive || p.fainted) continue;
						const v = p.volatiles;
						const streak = v.stall ? Math.round(Math.log(v.stall.counter) / Math.log(3)) : 0;
						if (M.protectStreak !== streak) bad(`${key} protectStreak`, M.protectStreak, streak);
						if (M.firstTurn !== (p.activeMoveActions === 0)) bad(`${key} firstTurn`, M.firstTurn, p.activeMoveActions);
						const lm = p.lastMove ? p.lastMove.id : '';
						if (M.lastMove !== lm) bad(`${key} lastMove`, M.lastMove, lm);
						const L = M.locks;
						for (const k of ['encore', 'disable', 'taunt']) {
							const got = L[k] ? L[k].turnsLeft : 0;
							const want = v[k] ? v[k].duration : 0;
							if (got !== want || (k !== 'taunt' && v[k] && L[k].move !== v[k].move)) bad(`${key} ${k}`, L[k], v[k] && [v[k].duration, v[k].move]);
						}
						const cl = v.choicelock && p.getItem().isChoice ? v.choicelock.move : null;
						if ((L.choice ? L.choice.move : null) !== cl || !L.choiceKnown) bad(`${key} choice`, L.choice, cl);
						const lk = v.lockedmove ? v.lockedmove.move : null;
						if ((L.rampage ? L.rampage.move : null) !== lk) bad(`${key} rampage`, L.rampage, lk);
					}
				}
			}
			for (const side of waiting) decide(g, side, bots[side]);
		}
	}
	return {decisions, mismatches: out, seen: occurs};
}


if (require.main === module) {
	const [cmd, ...rest] = process.argv.slice(2);
	const opt = name => {
		const i = rest.indexOf(`--${name}`);
		return i >= 0 ? rest[i + 1] : undefined;
	};
	if (cmd === 'scenario' && rest[0]) {
		process.stdout.write(JSON.stringify(play(JSON.parse(fs.readFileSync(rest[0], 'utf8')))) + '\n');
	} else if (cmd === 'oracle') {
		const r = oracle({games: +(opt('games') || 1), seed: +(opt('seed') || 0), turns: +(opt('turns') || 25),
			require: opt('require') ? opt('require').split(',') : null});
		const other = r.mismatches.filter(m => !m.illusion);
		process.stdout.write(JSON.stringify({decisions: r.decisions, seen: r.seen, mismatches: other.length,
			illusionMismatches: r.mismatches.length - other.length, first: other.slice(0, 20),
			illusionGames: [...new Set(r.mismatches.filter(m => m.illusion).map(m => m.game))]}) + '\n');
	} else if (cmd === 'pairs') {
		for (const p of pairs({games: +(opt('games') || 1), seed: +(opt('seed') || 0), rules: opt('rules') || 'closed',
			turns: +(opt('turns') || 12)})) process.stdout.write(JSON.stringify(p) + '\n');
	} else {
		process.stderr.write('usage: node engine/tools/history4.js scenario <file.json> | pairs --games N --seed S ' +
			'[--rules closed|open] [--turns T]\n');
		process.exit(2);
	}
}

module.exports = {play, pairs, rewriteSheet, oracle};
