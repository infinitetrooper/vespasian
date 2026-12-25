'use strict';
// Closed team sheets: what an opponent's hidden item, ability and moves most likely are (docs/v2-plan.md 1.6, 1.7, 2.5).
// The guesses come from the set odds of the team pack (vespasian/odds/sets.py) and from what the lines have shown.
//
//   loadSetOdds(file) -> odds                  the file must be the one its .sha256 names; cached by path
//   believe(odds, speciesId, shown, {teamShown, taken, ruledOut, wasActive, gasSeen}) -> belief
//       shown   = {item: id | '' (shown to hold none) | null (hidden), ability: id | null, moves: [id]}
//       belief  = {item, itemP, ability, abilityP, moves: [{id, p}], set: index | -1}     the p of a shown detail is 1
//       teamShown: items shown on teammates; taken: items already believed of teammates; ruledOut: abilities it cannot have
//       wasActive, gasSeen: it has been on the field; Neutralizing Gas has been shown (the abilities of announced.js that
//       need no condition are ruled out when it has been active and no gas was seen)
//   believeTeam(odds, entries) -> [belief]     entries = [{species, item, ability, moves, ruledOut}] in sheet order (Item Clause)
//   believeInput(input, viewer, beliefs) -> input     the calculator input of a ProtocolState with hidden details, filled in;
//       the given input is not changed
//   new Beliefs({odds, state, onChange})       the beliefs of one game
//     .now() -> [belief]      as the state stands; onChange(k) for each entry whose believed species, item or ability changed
//     .version                goes up when any belief changes
//     .forObserver(k) -> {item, itemP, ability, abilityP, moves}     the same as the Pokemon is now: it may have lost or
//                             swapped its item or ability
//
// The probabilities (Bayes over two kinds of cases):
//   - the Pokemon runs a listed set: one of the species' `sets` that agree with everything shown, each by its weight w;
//   - it runs a set that is not listed: `outside` is that chance before anything is shown. Its details are taken as
//     independent draws from what the species' lists hold beyond the listed sets (restOf), so the chance falls with each
//     shown detail by how likely that detail is. (The whole lists would count the listed sets twice: every guess was then
//     too sure, docs/verification/v2/w13.md.)
// The p of a guess is its share of the two together; before anything is shown it is the option's p in the lists. A reveal
// that rules listed sets out makes the rest less sure, and when no listed set is left, only a set like none before is.
// The guess itself is the heaviest listed set that agrees; without one, the likeliest options of the lists.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {ANNOUNCED} = require('./announced');

const DEX = Dex.mod('champions');
const FORMAT = 'vespasian-set-odds/2';
const LOW = 0.01, HIGH = 0.99;
const RARE = 1e-4; // the chance of an option that the lists do not have
const MOVES = 4;
const ALWAYS = Object.keys(ANNOUNCED).filter(id => ANNOUNCED[id] === 'always');
const clamp = p => Math.min(HIGH, Math.max(LOW, p));
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

const loaded = new Map();
function loadSetOdds(file) {
	const at = path.resolve(file);
	if (loaded.has(at)) return loaded.get(at);
	const raw = fs.readFileSync(at);
	const want = fs.readFileSync(`${at}.sha256`, 'utf8').trim().split(/\s+/)[0];
	const got = crypto.createHash('sha256').update(raw).digest('hex');
	if (got !== want) throw new Error(`${at} has sha256 ${got}, but its .sha256 file says ${want}`);
	const odds = JSON.parse(zlib.gunzipSync(raw).toString('utf8'));
	if (odds.format !== FORMAT) throw new Error(`${at} is ${JSON.stringify(odds.format)}, not ${FORMAT}`);
	odds.sha256 = got;
	loaded.set(at, odds);
	return odds;
}

const rowsOf = new WeakMap(); // odds -> Map(species id -> its lists as Maps)
function rowOf(odds, id) {
	let rows = rowsOf.get(odds);
	if (!rows) rowsOf.set(odds, rows = new Map());
	if (!rows.has(id)) {
		const s = odds.species[id] || odds.species[(odds.aliases || {})[id]];
		rows.set(id, s ? {sets: s.sets, outside: s.outside, items: new Map(s.items), abilities: new Map(s.abilities),
			moves: new Map(s.moves), rest: restOf(s)} : null);
	}
	return rows.get(id);
}

/** The chance of each option in a set that is not listed: what is left of its p when the listed sets are taken away. */
function restOf(s) {
	const listed = {items: new Map(), abilities: new Map(), moves: new Map()};
	const add = (map, id, w) => map.set(id, (map.get(id) || 0) + w);
	for (const {item, ability, moves, w} of s.sets) {
		add(listed.items, item, w);
		add(listed.abilities, ability, w);
		for (const m of moves) add(listed.moves, m, w);
	}
	const left = kind => new Map(s[kind].map(([id, p]) => [id,
		Math.max(RARE, (p - (listed[kind].get(id) || 0)) / Math.max(s.outside, RARE))]));
	return {items: left('items'), abilities: left('abilities'), moves: left('moves')};
}

const legal = new Map(); // species id -> its legal abilities
function abilitiesOf(id) {
	if (!legal.has(id)) legal.set(id, Object.values(DEX.species.get(id).abilities || {}).map(toID));
	return legal.get(id);
}

/** The first option of a Map (they are in order of weight) that `ok` accepts, or null. */
function first(options, ok) {
	for (const id of options.keys()) if (ok(id)) return id;
	return null;
}

function believe(odds, speciesId, shown, {teamShown = [], taken = [], ruledOut = [], wasActive = false, gasSeen = false} = {}) {
	const row = rowOf(odds, speciesId);
	const cannot = new Set(shown.ability ? [] : wasActive && !gasSeen ? [...ruledOut, ...ALWAYS] : ruledOut);
	const banned = new Set(shown.item ? [] : teamShown);
	const moves = shown.moves.slice(0, MOVES);
	const known = moves.map(id => ({id, p: 1}));
	if (!row) {
		const can = abilitiesOf(speciesId);
		const ability = shown.ability || can.find(a => !cannot.has(a)) || can[0] || '';
		return {item: shown.item || '', itemP: shown.item === null ? 0 : 1, ability,
			abilityP: shown.ability || can.length === 1 ? 1 : can.length ? 1 / can.length : 0, moves: known, set: -1};
	}
	const itemHidden = shown.item === null, abilityHidden = !shown.ability;
	const onlyAbility = row.abilities.size === 1 && [...row.abilities.values()][0] === 1;
	if (onlyAbility) cannot.clear();
	else if ([...row.abilities.keys()].every(a => cannot.has(a))) cannot.clear();
	const agree = row.sets.map((s, i) => ({s, i})).filter(({s}) => (itemHidden ? !banned.has(s.item) : !shown.item || s.item === shown.item) &&
		(abilityHidden ? !cannot.has(s.ability) : s.ability === shown.ability) && moves.every(m => s.moves.includes(m)));

	// the chance of what is shown for a set that is not listed
	const left = (options, out) => 1 - [...out].reduce((x, id) => x + (options.get(id) || 0), 0);
	const items = Math.max(RARE, left(row.rest.items, banned)), abilities = Math.max(RARE, left(row.rest.abilities, cannot));
	let seen = itemHidden ? items : shown.item ? row.rest.items.get(shown.item) || RARE : 1;
	seen *= abilityHidden ? abilities : row.rest.abilities.get(shown.ability) || RARE;
	for (const m of moves) seen *= row.rest.moves.get(m) || RARE;
	const other = Math.max(row.outside, RARE) * seen;
	const all = agree.reduce((x, {s}) => x + s.w, 0) + other;
	const share = (has, alone) => clamp((agree.reduce((x, {s}) => x + (has(s) ? s.w : 0), 0) + other * alone) / all);

	const free = id => !banned.has(id) && !taken.includes(id);
	const best = agree.find(({s}) => !itemHidden || free(s.item)) || agree[0] || null;
	const out = {item: shown.item, itemP: 1, ability: shown.ability, abilityP: 1, moves: known, set: best ? best.i : -1};
	if (itemHidden) {
		out.item = best && free(best.s.item) ? best.s.item : first(row.items, free) || '';
		out.itemP = out.item ? share(s => s.item === out.item, (row.rest.items.get(out.item) || 0) / items) : 0;
	}
	if (abilityHidden) {
		out.ability = best ? best.s.ability : first(row.abilities, a => !cannot.has(a));
		out.abilityP = onlyAbility ? 1 : share(s => s.ability === out.ability, (row.rest.abilities.get(out.ability) || 0) / abilities);
	}
	const rest = best ? best.s.moves.filter(m => !moves.includes(m)) : [];
	for (const id of row.moves.keys()) {
		if (rest.length >= MOVES - moves.length) break;
		if (!best && !moves.includes(id)) rest.push(id);
	}
	out.moves = [...known, ...rest.map(id => ({id, p: share(s => s.moves.includes(id), row.rest.moves.get(id) || 0)}))
		.sort((a, b) => b.p - a.p || (a.id < b.id ? -1 : 1))];
	return out;
}

function believeTeam(odds, entries, {gasSeen = false} = {}) {
	const shownItems = entries.map(e => e.item).filter(Boolean);
	const taken = [];
	return entries.map(e => {
		const b = believe(odds, e.species, e, {teamShown: shownItems.filter(i => i !== e.item), taken, ruledOut: e.ruledOut || [], gasSeen});
		if (e.item === null && b.item) taken.push(b.item);
		return b;
	});
}

const megas = new Map();
/** The species a Pokemon holding this item would Mega Evolve into, or ''. */
function megaOf(speciesId, itemId) {
	const key = `${speciesId}|${itemId}`;
	if (!megas.has(key)) {
		const item = DEX.items.get(itemId || '');
		megas.set(key, toID((item.megaStone && item.megaStone[DEX.species.get(speciesId).name]) || ''));
	}
	return megas.get(key);
}

function believeMon(m, b, megaUsed) {
	const {hidden, ...out} = m;
	if (out.sheetItem === null) out.sheetItem = b.item;
	if (out.item === null) out.item = b.item;
	if (out.sheetAbility === null) out.sheetAbility = b.ability;
	if (out.baseAbility === null) out.baseAbility = b.ability;
	if (out.ability === null) out.ability = b.ability;
	if (!out.transformed) {
		const have = new Set(out.moves);
		for (const {id} of b.moves) if (out.moves.length < MOVES && !have.has(id)) out.moves = [...out.moves, id];
	}
	out.canMega = megaUsed ? '' : megaOf(out.sheetSpecies, out.item);
	const more = [];
	if (hidden.lostItem && out.ability === 'unburden') more.push({id: 'unburden', layers: null, stat: '', move: '', count: null, multiplier: null});
	if (hidden.metronome && out.item === 'metronome') more.push(hidden.metronome);
	if (more.length) out.volatiles = [...out.volatiles, ...more].sort((x, y) => (x.id < y.id ? -1 : x.id > y.id ? 1 : 0));
	return out;
}

function believeInput(input, viewer, beliefs) {
	const foe = viewer === 'p1' ? 'p2' : 'p1';
	const sd = input.sides[foe];
	return {...input, sides: {...input.sides, [foe]: {...sd, mons: sd.mons.map((m, k) => believeMon(m, beliefs[k], sd.megaUsed))}}};
}

class Beliefs {
	constructor({odds, state, onChange = null}) {
		if (!state.hidden) throw new Error('Beliefs: the state must be made with {hidden: true} and closed rules');
		this.odds = odds;
		this.state = state;
		this.onChange = onChange;
		this.version = 0;
		this.readAt = -1;
		this.list = [];
		this.key = '';
	}

	now() {
		const st = this.state;
		if (this.readAt === st.shownVersion) return this.list;
		this.readAt = st.shownVersion;
		const n = (st.sides[st.foe].sheet || []).length;
		const entries = Array.from({length: n}, (_, k) => st.shown(k));
		const list = believeTeam(this.odds, entries);
		const old = this.list, species = this.species || [];
		this.list = list;
		this.species = entries.map(e => e.species);
		const key = JSON.stringify([list, this.species]);
		if (key !== this.key) {
			this.key = key;
			this.version++;
		}
		if (this.onChange) {
			list.forEach((b, k) => {
				if (old[k] && (old[k].item !== b.item || old[k].ability !== b.ability || species[k] !== this.species[k])) this.onChange(k);
			});
		}
		return list;
	}

	forObserver(k) {
		const b = this.now()[k], is = this.state.now(k);
		return {item: is.item === null ? b.item : is.item, itemP: is.item === null ? b.itemP : 1,
			ability: is.ability === null ? b.ability : is.ability, abilityP: is.ability === null ? b.abilityP : 1,
			moves: b.moves};
	}
}

module.exports = {FORMAT, loadSetOdds, believe, believeTeam, believeInput, Beliefs, megaOf};
