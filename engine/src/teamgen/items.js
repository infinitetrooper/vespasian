'use strict';
// Phase 4 team generator: Reg M-D's item clause in the random part. User decision 2026-12-16, "Yes, option C with the
// guard" (docs/verification/phase-4-QUESTION.md, answered; decisions.md, "Phase 4 G: Reg M-D's item clause").
//
// Showdown's random-doubles builder was made for a format with no item clause, so it often gives two Pokémon of one
// team the same item. The team is kept; the second (and any later) holder of a repeated item gets another item:
//   - drawn by usage weight from that Pokémon's own items in the pinned stats table (its pool entry's row);
//   - never an item already on the team (any teammate's item, or one given earlier in this pass);
//   - never a Mega Stone;
//   - never an item the format's validator refuses, or one the set makes pointless (the guard, `pointless` below).
// If no item survives, the caller drops the team and draws again (counted as an item-clause fallback). Moves,
// abilities and species are never changed. The first holder of each item keeps it.
//
//   pointless(item, set) -> reason (string) when the set makes the item pointless, else null
//   candidates(set)      -> [{id, name, weight}] the set's usage items: weight > 0, existing, not Mega Stones, allowed
//                           by the validator; sorted by id
//   applyItemClause(sets, rng) -> {ok: true, sets, replaced: [{index, from, to}]} | {ok: false, index, from}
//                           (the input is not changed; `rng` is an engine/src/rng.js Rng)
//
// The guard (logged in decisions.md). The user's rule: no Choice item or Assault Vest on a set with a status move
// (Protect is a status move). The same logic, "the item's own effect does nothing with this set", for:
//   - Choice Band / Muscle Band need a physical damaging move; Choice Specs / Wise Glasses a special one;
//   - Life Orb, Expert Belt, Shell Bell, King's Rock, Razor Claw, Scope Lens need a damaging move;
//   - type-boosting items (Charcoal, Mystic Water, plates, ...) and gems need a damaging move of their type, after
//     the type-changing abilities (Aerilate, Pixilate, Refrigerate, Galvanize, Normalize, Liquid Voice);
//   - Light Clay needs Reflect, Light Screen or Aurora Veil; Throat Spray a sound move; Power Herb a charge move;
//     Binding Band a trapping damaging move; Big Root a draining move, Leech Seed, Ingrain, Aqua Ring or Strength Sap;
//     Punching Glove a punching move; Loaded Dice a multi-hit move; Blunder Policy a move that can miss;
//   - weather rocks need their weather's move or setting ability; Terrain Extender a terrain move or setting ability;
//   - an item made for named species (Leek, Light Ball, Thick Club, the Orbs) needs one of them; Eviolite a
//     Pokémon that can still evolve; Air Balloon a Pokémon that is not Flying-type and lacks Levitate.
// Not guarded, because their use depends on teammates or on a plan the set cannot show: terrain seeds and Room
// Service (a teammate may set the terrain or Trick Room), Iron Ball and Lagging Tail (Trick Room, Trick, Fling), and
// every item whose effect works on any set (berries, Leftovers, Focus Sash, Rocky Helmet, Mental Herb, ...).

const {Dex, TeamValidator, toID} = require('pokemon-showdown');
const {FORMAT_ID} = require('../config');
const {table, poolEntry} = require('./spreads');

const DEX = Dex.mod('champions');

const STATUS_ITEMS = new Set(['choicescarf', 'choiceband', 'choicespecs', 'assaultvest']); // the user's rule
const NEEDS_PHYSICAL = new Set(['choiceband', 'muscleband']);
const NEEDS_SPECIAL = new Set(['choicespecs', 'wiseglasses']);
const NEEDS_DAMAGE = new Set(['lifeorb', 'expertbelt', 'shellbell', 'kingsrock', 'razorclaw', 'scopelens']);
const SCREENS = new Set(['reflect', 'lightscreen', 'auroraveil']);
const BIG_ROOT_MOVES = new Set(['leechseed', 'ingrain', 'aquaring', 'strengthsap']);
const WEATHER_ROCKS = {
	damprock: {moves: ['raindance'], abilities: ['drizzle']},
	heatrock: {moves: ['sunnyday'], abilities: ['drought', 'orichalcumpulse']},
	smoothrock: {moves: ['sandstorm'], abilities: ['sandstream']},
	icyrock: {moves: ['snowscape', 'hail', 'chillyreception'], abilities: ['snowwarning']},
};
const TERRAIN_ABILITIES = new Set(['electricsurge', 'grassysurge', 'psychicsurge', 'mistysurge', 'hadronengine', 'seedsower']);
const ATE = {aerilate: 'Flying', pixilate: 'Fairy', refrigerate: 'Ice', galvanize: 'Electric'};

/** The type an item boosts (type-boosting items and plates through onBasePower, gems), or null. Read from the item. */
const boostCache = new Map();
function boostedType(item) {
	if (boostCache.has(item.id)) return boostCache.get(item.id);
	let type = null;
	const src = item.isGem ? String(item.onSourceTryPrimaryHit || '') : String(item.onBasePower || '');
	const m = src.match(/move\??\.type === ["'](\w+)["']/);
	if (m) type = m[1];
	boostCache.set(item.id, type);
	return type;
}

/** The set's moves as they act: {id, category, type, move}. Type after the type-changing abilities. */
function movesOf(set) {
	const ability = toID(set.ability);
	return (set.moves || []).map(name => {
		const mv = DEX.moves.get(name);
		let type = mv.type;
		if (mv.category !== 'Status') {
			if (ability === 'normalize') type = 'Normal';
			else if (ATE[ability] && type === 'Normal') type = ATE[ability];
			else if (ability === 'liquidvoice' && mv.flags && mv.flags.sound) type = 'Water';
		}
		return {id: mv.id, category: mv.category, type, move: mv};
	});
}

function pointless(itemName, set) {
	const item = DEX.items.get(itemName);
	if (!item.exists) return `${itemName} is not an item`;
	const id = item.id;
	const moves = movesOf(set);
	const ability = toID(set.ability);
	const damaging = moves.filter(m => m.category !== 'Status');
	const has = pred => moves.some(pred);
	if (STATUS_ITEMS.has(id) && has(m => m.category === 'Status')) return `${item.name} with a status move`;
	if (NEEDS_PHYSICAL.has(id) && !damaging.some(m => m.category === 'Physical')) return `${item.name} with no physical move`;
	if (NEEDS_SPECIAL.has(id) && !damaging.some(m => m.category === 'Special')) return `${item.name} with no special move`;
	if (NEEDS_DAMAGE.has(id) && !damaging.length) return `${item.name} with no damaging move`;
	const type = boostedType(item);
	if (type && !damaging.some(m => m.type === type)) return `${item.name} with no damaging ${type} move`;
	if (id === 'lightclay' && !has(m => SCREENS.has(m.id))) return 'Light Clay with no screen';
	if (id === 'throatspray' && !has(m => m.move.flags && m.move.flags.sound)) return 'Throat Spray with no sound move';
	if (id === 'powerherb' && !has(m => m.move.flags && m.move.flags.charge)) return 'Power Herb with no charge move';
	if (id === 'bindingband' && !damaging.some(m => m.move.volatileStatus === 'partiallytrapped')) return 'Binding Band with no trapping move';
	if (id === 'bigroot' && !has(m => m.move.drain || BIG_ROOT_MOVES.has(m.id))) return 'Big Root with no draining move';
	if (id === 'punchingglove' && !has(m => m.move.flags && m.move.flags.punch)) return 'Punching Glove with no punching move';
	if (id === 'loadeddice' && !damaging.some(m => m.move.multihit)) return 'Loaded Dice with no multi-hit move';
	if (id === 'blunderpolicy' && !has(m => m.move.accuracy !== true && m.move.accuracy < 100)) return 'Blunder Policy with no move that can miss';
	const rock = WEATHER_ROCKS[id];
	if (rock && !rock.abilities.includes(ability) && !has(m => rock.moves.includes(m.id))) return `${item.name} with no way to set its weather`;
	if (id === 'terrainextender' && !TERRAIN_ABILITIES.has(ability) && !has(m => m.move.terrain)) return 'Terrain Extender with no way to set a terrain';
	const species = DEX.species.get(set.species);
	if (item.itemUser && item.itemUser.length && !item.itemUser.includes(species.name) &&
		!item.itemUser.includes(species.baseSpecies)) return `${item.name} is for ${item.itemUser.join(', ')}`;
	if (id === 'eviolite' && !species.nfe) return 'Eviolite on a Pokémon that cannot evolve';
	if (id === 'airballoon' && (species.types.includes('Flying') || ability === 'levitate')) return 'Air Balloon on a Pokémon already immune to Ground';
	return null;
}

// Items the format's validator accepts at all (checked once per item on a plain set; a team the validator still
// rejects is drawn again by the caller, counted with the validator's reason).
const allowedCache = new Map();
function allowed(id) {
	if (allowedCache.has(id)) return allowedCache.get(id);
	const v = TeamValidator.get(FORMAT_ID);
	const set = {species: 'Garchomp', ability: 'Rough Skin', item: DEX.items.get(id).name, level: 50, nature: 'Jolly',
		moves: ['Earthquake', 'Dragon Claw', 'Rock Slide', 'Protect'], evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32},
		ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, name: '', gender: ''};
	const problems = v.validateTeam([set]) || [];
	const ok = !problems.some(p => /item|Item/.test(p));
	allowedCache.set(id, ok);
	return ok;
}

const candidateCache = new Map();
function candidates(set) {
	const row = poolEntry(set.species);
	let c = candidateCache.get(row);
	if (!c) {
		const items = ((table().entries[row] || {}).items) || {};
		c = [];
		for (const id of Object.keys(items).sort()) {
			const w = items[id];
			const it = DEX.items.get(id);
			if (!(w > 0) || !it.exists || it.megaStone || !allowed(it.id)) continue;
			c.push({id: it.id, name: it.name, weight: w});
		}
		candidateCache.set(row, c);
	}
	return c;
}

function applyItemClause(sets, rng) {
	const out = sets.map(s => ({...s}));
	const onTeam = new Set(out.map(s => toID(s.item)).filter(Boolean));
	const seen = new Set();
	const replaced = [];
	for (let i = 0; i < out.length; i++) {
		const id = toID(out[i].item);
		if (!id) continue;
		if (!seen.has(id)) {
			seen.add(id);
			continue;
		}
		const options = candidates(out[i]).filter(c => !onTeam.has(c.id) && pointless(c.id, out[i]) === null);
		if (!options.length) return {ok: false, index: i, from: out[i].item};
		const total = options.reduce((a, c) => a + c.weight, 0);
		let x = rng.float() * total, pick = options[options.length - 1];
		for (const c of options) {
			if (x < c.weight) {
				pick = c;
				break;
			}
			x -= c.weight;
		}
		replaced.push({index: i, from: out[i].item, to: pick.name});
		out[i].item = pick.name;
		onTeam.add(pick.id);
		seen.add(pick.id);
	}
	return {ok: true, sets: out, replaced};
}

module.exports = {pointless, candidates, applyItemClause, boostedType, STATUS_ITEMS};
