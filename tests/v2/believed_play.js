'use strict';
// Test machinery of package W7: closed-sheet positions with beliefs, until package W6's BotPlayer makes them itself
// (docs/v2-plan.md, 2.5). Never part of the decision path.
//
//   believe(odds, species, {item, ability, moves}) -> {item, itemP, ability, abilityP, moves: [{id, p}]}
//       a short form of the plan's rules 1, 2, 5 and 6 (no Item Clause, no list of announced abilities)
//   player({side, team, odds, calc, factPath, table, truth}) -> {feed(lines), decide(request, refused) -> {n, obs4, opts, facts}}
//       today's BotPlayer in a closed game (the lines it is fed hold no sheet), whose calculator input gets the
//       believed details and whose observation gets `belief` in every opponent entry, shown details left out.
//       truth (a packed team): the leak check's control, a player that is given the opponent's true sheet as its belief.
//       obs4, opts and facts are the three texts an encoder is given; n is 1 for a forced decision, without texts
//   ownPlayer({side, team, odds, calc, factPath, table})      the same, of the BotPlayer with its own beliefs (package W6)
//   loadOdds(file = TINY + 'sets.json.gz'), TINY
//
// Used by engine/tools/encoder_identity.js --rules believed --player tests/v2/believed_play.js; without --player that
// tool uses the BotPlayer's own beliefs.

const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const {Dex, Teams} = require('pokemon-showdown');
const {BotPlayer} = require('../../engine/src/bot/pipeline');

const DEX = Dex.mod('champions');
const TINY = path.join(__dirname, 'fixtures', 'tiny-pack');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const clamp = p => Math.max(0.01, Math.min(0.99, p));

function loadOdds(file = path.join(TINY, 'sets.json.gz')) {
	return JSON.parse(zlib.gunzipSync(fs.readFileSync(file)).toString('utf8'));
}

function believe(odds, species, shown) {
	const row = odds.species[species] || odds.species[odds.aliases[species]];
	const p = x => clamp(x);
	if (!row) {
		const all = Object.values(DEX.species.get(species).abilities || {}).map(toID);
		return {item: shown.item === null ? '' : shown.item, itemP: shown.item === null ? 0 : 1,
			ability: shown.ability === null ? all[0] : shown.ability, abilityP: shown.ability === null ? p(1 / all.length) : 1,
			moves: shown.moves.map(id => ({id, p: 1}))};
	}
	const fits = row.sets.filter(s => (shown.item === null || s.item === shown.item) &&
		(shown.ability === null || s.ability === shown.ability) && shown.moves.every(m => s.moves.includes(m)));
	if (fits.length) {
		const total = fits.reduce((a, s) => a + s.w, 0);
		const share = has => p(fits.filter(has).reduce((a, s) => a + s.w, 0) / total);
		const best = fits.reduce((a, s) => (s.w > a.w ? s : a));
		return {item: best.item, itemP: shown.item === null ? share(s => s.item === best.item) : 1,
			ability: best.ability, abilityP: shown.ability === null ? share(s => s.ability === best.ability) : 1,
			moves: best.moves.map(id => ({id, p: shown.moves.includes(id) ? 1 : share(s => s.moves.includes(id))}))};
	}
	const rest = row.moves.filter(([id]) => !shown.moves.includes(id)).slice(0, Math.max(0, 4 - shown.moves.length));
	const [item, itemP] = shown.item === null ? row.items[0] || ['', 0] : [shown.item, 1];
	const [ability, abilityP] = shown.ability === null ? row.abilities[0] : [shown.ability, 1];
	return {item, itemP: shown.item === null && itemP ? p(itemP) : itemP, ability, abilityP: abilityP === 1 && shown.ability !== null ? 1 : p(abilityP),
		moves: [...shown.moves.map(id => ({id, p: 1})), ...rest.map(([id, w]) => ({id, p: p(w)}))]};
}

/** The calculator input with the opponent's hidden details filled in, and what was believed of each entry. */
function fill(input, viewer, revealed, odds) {
	const sd = input.sides[viewer === 'p1' ? 'p2' : 'p1'];
	const beliefs = sd.mons.map((m, k) => {
		const e = revealed.get(k) || {moves: [], item: null, ability: null};
		const b = believe(odds, m.sheetSpecies, {item: e.item, ability: e.ability, moves: e.moves});
		if (e.item === null) {
			m.sheetItem = m.item = b.item;
			const stone = DEX.items.get(b.item);
			m.canMega = !sd.megaUsed && !m.fainted && stone.megaStone ? toID(stone.megaStone[DEX.species.get(m.sheetSpecies).name]) : '';
		}
		if (e.ability === null) m.sheetAbility = m.ability = m.baseAbility = b.ability;
		if (!m.transformed) m.moves = b.moves.map(x => x.id);
		return b;
	});
	return {input, beliefs};
}

/** The belief as the observation carries it: what the observation itself shows is left out. */
function withBeliefs(obs, beliefs) {
	for (const m of obs.opp) {
		const b = beliefs[m.sheet];
		const have = new Set(m.moves.map(x => x.id));
		m.belief = {item: m.item === null ? b.item : null, itemP: m.item === null ? Math.min(b.itemP, 0.99) : null,
			ability: m.ability === null ? b.ability : null, abilityP: m.ability === null ? Math.min(b.abilityP, 0.99) : null,
			moves: b.moves.filter(x => !have.has(x.id)).slice(0, 4 - have.size).map(x => ({id: x.id, p: Math.min(x.p, 0.99)}))};
	}
	return obs;
}

function player({side, team, odds, calc, factPath, table, truth = null}) {
	const all = truth && new Map(Teams.unpack(truth).map((s, k) => [k, {item: toID(s.item), ability: toID(s.ability),
		moves: s.moves.map(toID)}]));
	const bot = new BotPlayer({side, team, rules: 'closed', calc, factPath, table});
	let beliefs = null;
	bot.plant = input => {
		const f = fill(input, side, all || bot.revealed, odds);
		beliefs = f.beliefs;
		return f.input;
	};
	return {
		bot,
		feed: lines => bot.feed(lines),
		decide(request, refused = []) {
			const d = bot.decide(request, {refused});
			if (d.n <= 1) return {n: d.n};
			return {n: d.n, obs4: JSON.stringify(withBeliefs(d.obs4, beliefs)), opts: JSON.stringify(d.opts4), facts: d.facts};
		},
		chose: (choice, request) => bot.chose(choice, request),
	};
}

/** The BotPlayer with its own beliefs (package W6); odds from engine/src/belief loadSetOdds. */
function ownPlayer({side, team, odds, calc, factPath, table}) {
	const bot = new BotPlayer({side, team, rules: 'closed', calc, factPath, table, beliefs: {odds}});
	return {
		bot,
		feed: lines => bot.feed(lines),
		decide(request, refused = []) {
			const d = bot.decide(request, {refused});
			return d.n <= 1 ? {n: d.n} : {n: d.n, obs4: JSON.stringify(d.obs4), opts: JSON.stringify(d.opts4), facts: d.facts};
		},
		chose: (choice, request) => bot.chose(choice, request),
	};
}

module.exports = {believe, loadOdds, ownPlayer, player, TINY};
