'use strict';
// TEST MACHINERY (not the fact path). The random differential generator of check 3.14 (and, from U9, of 3.4c and
// 3.16): it builds battle situations directly, each a real Showdown battle set up through the engine's own
// functions (engine/src/calc/gen/situation.js), runs the reference (Showdown's own damage function on a copy,
// engine/src/reference/damage.js) and the calculator through the production path (state reader -> pack ->
// napi-rs binding), and compares them exactly (engine/src/calc/compare.js).
//
// makeSituation({seed, index, mode = 'damage' | 'speed', plain = false}) -> situation
//   {battle, game, setup, attacker, target, move, hit, viewer, features, describe()}
//   Deterministic: the same (seed, index, mode, plain) gives the same setup and battle. The setup is the shared
//   scenario format, so a situation is kept as a named scenario exactly as generated
//   (node engine/tools/calc_scenarios.js add-situation ...).
//   What it varies (3.14): attacker and defender (the 100 pool Pokémon and their Mega forms, plus other Reg M-D
//   species), spreads and natures (usage spreads from the pinned stats, unusual ones [C17], extremes), the move,
//   item (held, used up, removed), ability (its own, changed, suppressed), HP, status, stat stages -6..+6,
//   weather, terrain, screens, Tailwind, Trick Room and the other rooms, Mega state, single or spread targeting
//   with one or two targets standing, ally effects (partner abilities and items, Helping Hand and other
//   volatiles), added and changed types, and whose view the calculator answers for.
//   Weighted towards rare effects: items, abilities and moves are drawn from the handler table's rows
//   (calc/data/handler-rows.json) uniformly by row, so every row comes up about equally often however rare it is
//   in real play.
//   plain = true: no item, ability, move or condition with a handler-table row anywhere on the field (the core
//   formula only); checked on the built battle, and a draw that has one is drawn again.
//   ported = true (development runs of the handler units, U5 on): items, abilities, moves, volatiles and statuses
//   are drawn only from those with no row or whose row the calculator already handles (status 'ported' or
//   'not_affecting' in calc/data/handler-table.json, or about speed only), so the rows ported so far are
//   exercised in computed situations instead of being hidden behind rows not ported yet. Weather, terrain,
//   rooms and side conditions are drawn as usual. A development aid: the formal run (3.14a) uses the full draw.
//
// run({n, seed, start = 0, mode = 'damage', plain = false, ported = false, calculator = 'verify', allGuesses = 0,
//      progressPath, progressEveryS = 60, check = '3.14a', onResult}) -> summary
//   {compared, mismatches, uncounted, errors, notComputed, passed, notComputedCauses, examples,
//    perHandler: {'kind:id': situations in which that row was active: its handler ran in the reference's
//      computation, or, for a row with no handler function (only 'data:' / 'code:' entries), it was present
//      (activeRows below; the rule 3.1b's coverage uses)},
//    perHandlerComputed: the same, counting only situations the calculator computed,
//    threePlusShare: share of situations with three or more active handler-table rows,
//    guessesCompared, otherRandom: situations in which Showdown drew other random numbers,
//    redraws, redrawReasons: draws that could not be built and were drawn again (with why; information),
//    path: 'production', dimensions: {feature: count}, n, seed, start, mode, plain, ported}
//   A computed answer whose reference ran a handler of a row the calculator does not handle (not ported and not
//   reviewed as not affecting) is counted as an error: the blocking rule (calc/core/src/rows.rs) should have
//   made it 'not computed', so a value given past it was never checked against a port (U5).
//   calculator: 'verify' (the built addon, loaded in verify mode) or an object with damage(input, request) (a stub,
//   3.13a; or the planted build, 3.13b). onResult(situationIndex, comparison, situation) is called for each one.
//   hit: a multi-hit move's hit is drawn from 1 to its most hits, Beat Up's from 1 to its allies (U8; drawHit).
//   allGuesses (3.14d, U11): the first allGuesses situations also compare every bucket representative of the
//   viewer's hidden opponent Pokémon with Showdown run with that spread (harness/calc_guesses.js); guessesCompared
//   counts them, guesses = {compared, mismatches, notComputed, noGuess, staleSpeed, examples}; their mismatches add to the
//   run's.
//
// mode 'speed' (U9, check 3.4c): makeSituation draws a speed situation instead (drawSpeed: four active Pokémon
//   weighted towards the speed and order rows: the weather and terrain speed abilities, Quick Feet, Slow Start,
//   Unburden, Prankster, Gale Wings, Stall, Quick Draw, Choice Scarf, Iron Ball, Quick Claw, paralysis, Tailwind,
//   Trick Room, Magic Room, Gastro Acid, Speed stages, Mega Evolution, priority moves, Grassy Glide, HP below
//   full; attacker, target and move are null) and run compares, for every active Pokémon, the calculator's
//   calc.speeds(input) with the reference (engine/src/reference/speed.js): the Speed, the action speed, each
//   move's priority and fractional priority, and the order. One comparison per situation (equal only if every
//   computed slot and the order are equal); a slot marked 'not computed' is counted with its cause (slots*
//   fields of the summary), a situation with every slot not computed is counted under notComputed.
//   allGuesses in speed mode (3.16a, merge of U9 and U11): the first allGuesses situations also compare every bucket
//   representative's Speed of the viewer's hidden opponents through the speed interface with Showdown's own speed
//   with that spread set (compareBucketSpeeds); summary.guessSpeeds {situations, compared, mismatches, notComputed,
//   noGuess, notComputedCauses, examples}; its mismatches add to the run's.

const fs = require('node:fs');
const path = require('node:path');
const {Dex} = require('pokemon-showdown');
const {Rng} = require('../../rng');
const {FORMAT_ID} = require('../../config');
const {buildSituation, slotMon} = require('./situation');
const {compareDamage, Tally} = require('../compare');
const {ProgressWriter} = require('../progress');

const ROOT = path.resolve(__dirname, '..', '..', '..', '..');
const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const SLOTS = ['p1a', 'p1b', 'p2a', 'p2b'];
const MAX_ATTEMPTS = 50;
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const inData = x => x && x.exists && !x.isNonstandard;

// ---------------------------------------------------------------------------------------------------------
// The pools to draw from (built once)

let POOLS = null;
function pools() {
	if (POOLS) return POOLS;
	const rows = JSON.parse(fs.readFileSync(path.join(ROOT, 'calc/data/handler-rows.json'), 'utf8')).rows;
	const rowKeys = new Set(rows.map(r => `${r.kind}:${r.id}`));
	const isRow = (kind, id) => rowKeys.has(`${kind}:${id}`);
	const format = Dex.formats.get(FORMAT_ID, true);
	const rules = Dex.formats.getRuleTable(format);
	const fdex = Dex.forFormat(format);
	const species = fdex.species.all().filter(s => inData(s) && !rules.isBannedSpecies(s) && !s.battleOnly &&
		!s.isMega && !s.requiredItem && !s.requiredAbility && !s.requiredMove && !(s.requiredItems && s.requiredItems.length))
		.map(s => s.name).sort();
	const megas = fdex.species.all().filter(s => inData(s) && s.isMega && !rules.isBannedSpecies(s) && s.requiredItem)
		// U13: the holder is the form the Mega Evolves from (changesFrom), not the data's base species: Floette-Mega's
		// base species is Floette (not in Reg M-D, 'Past'; the pinned calculator data has no entry for it), while it
		// Mega Evolves from Floette-Eternal; likewise Meowstic-F-Mega from Meowstic-F and the Tatsugiri Megas from
		// their own forme (dev seed 1500: an error in 3.16a's bucket Speeds for a hidden 'Floette')
		.map(s => ({mega: s.name, base: DEX.species.get(s.changesFrom || s.baseSpecies).name, stone: s.requiredItem}))
		.sort((a, b) => (a.mega < b.mega ? -1 : 1));
	const {loadTable} = require('../../spreads');
	const t = loadTable();
	const pool = [...t.pool].sort().filter(n => species.includes(n));
	const items = DEX.items.all().filter(inData).map(i => i.id).sort();
	const abilities = DEX.abilities.all().filter(a => inData(a) && a.id !== 'noability').map(a => a.id).sort();
	const moves = DEX.moves.all().filter(m => inData(m) && !m.isZ && !m.isMax).sort((a, b) => (a.id < b.id ? -1 : 1));
	const damaging = moves.filter(m => m.category !== 'Status');
	const status = moves.filter(m => m.category === 'Status' && ['normal', 'any', 'adjacentFoe'].includes(m.target));
	const rowList = kind => rows.filter(r => r.kind === kind).map(r => r.id).sort();
	// rows whose every event is about speed or order only (they cannot change a damage computation); a damage
	// situation draws them less often (15%), a speed situation (U9) more often
	const SPEED_ONLY = new Set(['onModifySpe', 'onFractionalPriority', 'onModifyPriority', 'code:getActionSpeed']);
	// reviewed at the U6-U8 merge (calc/core/build.rs, SPEED_ONLY_REVIEWED): Unburden's onAfterUseItem only adds its
	// own speed volatile
	const SPEED_ONLY_REVIEWED = new Set(['ability:unburden:onAfterUseItem']);
	const speedOnly = r => r.events.every(e => SPEED_ONLY.has(e.replace(/^condition\./, '').replace(/^on(Ally|Foe|Source|Any)/, 'on')) ||
		SPEED_ONLY_REVIEWED.has(`${r.kind}:${r.id}:${e}`));
	const damageRows = kind => rows.filter(r => r.kind === kind && !speedOnly(r)).map(r => r.id).sort();
	const handlerless = new Set(rows.filter(r => r.events.every(e => e.startsWith('code:') || e.startsWith('data:')))
		.map(r => `${r.kind}:${r.id}`));
	const rowMoveSet = new Set(rowList('move'));
	// rows the calculator handles (development draws, `ported`): ported or reviewed not affecting, or speed only
	const tablePath = path.join(ROOT, 'calc/data/handler-table.json');
	const tableRows = fs.existsSync(tablePath) ? JSON.parse(fs.readFileSync(tablePath, 'utf8')).rows : [];
	const handled = new Set(tableRows.filter(r => r.status === 'ported' || r.status === 'not_affecting' || speedOnly(r))
		.map(r => `${r.kind}:${r.id}`));
	const okId = (kind, id) => !isRow(kind, id) || handled.has(`${kind}:${id}`);
	const okCondition = id => ['condition', 'move', 'ability', 'item'].every(k => okId(k, id));
	POOLS = {
		rowKeys, isRow, species, megas, pool, table: t,
		handlerless,
		items: {plain: items.filter(id => !isRow('item', id)), rows: rowList('item').filter(id => items.includes(id)),
			damageRows: damageRows('item').filter(id => items.includes(id))},
		abilities: {plain: abilities.filter(id => !isRow('ability', id)), rows: rowList('ability').filter(id => abilities.includes(id)),
			damageRows: damageRows('ability').filter(id => abilities.includes(id))},
		moves: {
			plainDamaging: damaging.filter(m => !rowMoveSet.has(m.id)).map(m => m.id),
			plainStatus: status.filter(m => !rowMoveSet.has(m.id)).map(m => m.id),
			rowDamaging: damaging.filter(m => rowMoveSet.has(m.id)).map(m => m.id),
			rowStatus: status.filter(m => rowMoveSet.has(m.id)).map(m => m.id),
			all: moves.map(m => m.id),
		},
		weathers: ['sunnyday', 'raindance', 'sandstorm', 'snowscape'],
		terrains: ['electricterrain', 'grassyterrain', 'mistyterrain', 'psychicterrain'],
		pseudo: ['trickroom', 'gravity', 'magicroom', 'wonderroom'],
		sideConds: ['reflect', 'lightscreen', 'auroraveil', 'tailwind', 'wideguard', 'quickguard'],
		volatiles: ['helpinghand', 'charge', 'focusenergy', 'magnetrise', 'gastroacid', 'roost', 'smackdown', 'minimize',
			'dragoncheer', 'glaiverush', 'electrify', 'throatchop', 'substitute', 'endure', 'curse', 'yawn', 'ingrain',
			'uproar', 'confusion', 'taunt', 'leechseed', 'destinybond', 'protect'],
		plainStatuses: ['psn', 'tox', 'slp'],
		statuses: ['brn', 'par', 'frz', 'psn', 'tox', 'slp'],
		natures: DEX.natures.all().map(n => n.name).sort(),
		handled,
	};
	// U13 (3.14b): rows whose every event is about speed or order (a damage computation never runs them; the speed
	// mode's situations do)
	POOLS.speedOnlyRows = rows.filter(speedOnly).map(r => `${r.kind}:${r.id}`).sort();
	POOLS.weathers.push('primordialsea', 'desolateland', 'deltastream');
	POOLS.volatiles.push('gem', 'commanding');
	// U8: move volatiles (semi-invulnerable turns, the Protect family, Stockpile, Lock-On)
	POOLS.volatiles.push('dig', 'dive', 'fly', 'bounce', 'kingsshield', 'spikyshield', 'banefulbunker', 'stockpile', 'lockon');
	// after formal run 2: Heal Block's volatile (Psychic Noise gives it; its row is new), so 3.14b can reach it and a
	// draining or healing move under it is drawn (the move pools hold Drain Punch, Giga Drain and the like)
	POOLS.volatiles.push('healblock');
	// moves with which a protection (Quick Guard: priority above 0; Wide Guard: a spread move) asks HitProtect and a
	// HitProtect ability lets a contact move through at 0.25x (U5): contact and protect flags
	POOLS.bypassMoves = damaging.filter(m => m.flags.contact && m.flags.protect &&
		(m.priority > 0 || ['allAdjacent', 'allAdjacentFoes'].includes(m.target))).map(m => m.id);
	POOLS.hitProtectAbilities = rows.filter(r => r.kind === 'ability' && r.events.some(e => /HitProtect$/.test(e))).map(r => r.id).sort();
	POOLS.ported = {
		items: items.filter(id => okId('item', id)),
		abilities: abilities.filter(id => okId('ability', id)),
		damaging: damaging.filter(m => okId('move', m.id)).map(m => m.id),
		status: status.filter(m => okId('move', m.id)).map(m => m.id),
		volatiles: POOLS.volatiles.filter(okCondition),
		statuses: POOLS.statuses.filter(okCondition),
		bypassMoves: POOLS.bypassMoves.filter(id => okId('move', id)),
		hitProtectAbilities: POOLS.hitProtectAbilities.filter(id => okId('ability', id)),
	};
	itemFocusPools(POOLS, items, damaging, okId);
	// U13 (3.14b): the rows the draw above never or almost never makes active (rowFocusPools)
	rowFocusPools(POOLS, rows, moves, abilities, okId);
	// U9: the speed and order rows (any event about speed or order), and moves whose priority is not 0
	const speedEvent = e => SPEED_ONLY.has(e.replace(/^condition\./, '').replace(/^on(Ally|Foe|Source|Any)/, 'on'));
	const speedRows = kind => rows.filter(r => r.kind === kind && r.events.some(speedEvent)).map(r => r.id).sort();
	POOLS.speed = {
		abilities: [...speedRows('ability').filter(id => abilities.includes(id)), 'cloudnine'].filter(id => abilities.includes(id)),
		items: speedRows('item').filter(id => items.includes(id)),
		moves: speedRows('move').filter(id => moves.some(m => m.id === id)).concat(['gyroball', 'electroball'].filter(id => moves.some(m => m.id === id))),
		priorityMoves: moves.filter(m => m.priority !== 0).map(m => m.id),
		flyingMoves: moves.filter(m => m.type === 'Flying').map(m => m.id),
		statusMoves: moves.filter(m => m.category === 'Status').map(m => m.id),
	};
	return POOLS;
}

// U6: the item rows that act only together with something else rare (a berry and a super-effective move of its
// type, Unnerve / Cheek Pouch / Cud Chew / Symbiosis around an eaten berry, a Normal Gem and a Normal move, Iron
// Ball on a Flying type hit by a Ground move, Light Ball on Pikachu), so they are active often enough for 3.14b.
const BERRY_TYPES = {
	babiriberry: 'Steel', chartiberry: 'Rock', chopleberry: 'Fighting', cobaberry: 'Flying', colburberry: 'Dark',
	habanberry: 'Dragon', kasibberry: 'Ghost', kebiaberry: 'Poison', occaberry: 'Fire', passhoberry: 'Water',
	payapaberry: 'Psychic', rindoberry: 'Grass', roseliberry: 'Fairy', shucaberry: 'Ground', tangaberry: 'Bug',
	wacanberry: 'Electric', yacheberry: 'Ice', chilanberry: 'Normal',
};

function itemFocusPools(P, items, damaging, okId) {
	const build = ok => {
		const movesOf = t => damaging.filter(m => m.type === t && ok('move', m.id)).map(m => m.id);
		const has = (kind, id) => (kind === 'item' ? items.includes(id) : true) && ok(kind, id);
		const berries = Object.keys(BERRY_TYPES).filter(id => has('item', id) && movesOf(BERRY_TYPES[id]).length);
		return {
			berries, movesOf,
			berryAbilities: {foe: ['unnerve'].filter(id => has('ability', id)), holder: ['cheekpouch', 'cudchew'].filter(id => has('ability', id)),
				partner: ['symbiosis'].filter(id => has('ability', id))},
			gem: has('item', 'normalgem') && movesOf('Normal').length,
			ironball: has('item', 'ironball') && movesOf('Ground').length,
			lightball: has('item', 'lightball'),
		};
	};
	P.itemFocus = build(() => true);
	P.ported.itemFocus = build(okId);
}

/** One item focus (4% of non-plain draws): {move, attackerItem?, attackerSpecies?, targetItem?, targetTypes?, abilities}. */
function drawItemFocus(rng, plain) {
	const P = pools();
	const F = plain === 'ported' ? P.ported.itemFocus : P.itemFocus;
	const kinds = [];
	if (F.berries.length) kinds.push('berry', 'berry');
	if (F.gem) kinds.push('gem');
	if (F.ironball) kinds.push('ironball');
	if (F.lightball) kinds.push('lightball');
	if (!kinds.length) return null;
	const kind = rng.pick(kinds);
	if (kind === 'berry') {
		const berry = rng.pick(F.berries);
		const t = BERRY_TYPES[berry];
		const weakTo = DEX.types.names().filter(d => d !== 'Stellar' && DEX.getImmunity(t, d) && DEX.getEffectiveness(t, d) > 0);
		const out = {kind, move: rng.pick(F.movesOf(t)), targetItem: berry, abilities: {}};
		// Chilan Berry needs no super-effective hit (Normal is super effective on nothing)
		if (weakTo.length) out.targetTypes = [rng.pick(weakTo)];
		const r = rng.float();
		if (r < 0.35 && F.berryAbilities.foe.length) out.abilities.foe = rng.pick(F.berryAbilities.foe);
		else if (r < 0.65 && F.berryAbilities.holder.length) out.abilities.target = rng.pick(F.berryAbilities.holder);
		else if (r < 0.8 && F.berryAbilities.partner.length) out.abilities.targetPartner = rng.pick(F.berryAbilities.partner);
		return out;
	}
	if (kind === 'gem') return {kind, move: rng.pick(F.movesOf('Normal')), attackerItem: 'normalgem', abilities: {}};
	if (kind === 'ironball') {
		return {kind, move: rng.pick(F.movesOf('Ground')), targetItem: 'ironball', abilities: {},
			targetTypes: chance(rng, 0.5) ? ['Flying'] : ['Flying', rng.pick(['Steel', 'Fire', 'Electric', 'Rock', 'Poison'])]};
	}
	return {kind, move: null, attackerItem: 'lightball', attackerSpecies: 'Pikachu', abilities: {}};
}

// U13 (3.14b): the ported rows the draw above never or almost never makes active, so 3.14b's 2,000 situations per
// ported row cannot be reached by weighting alone:
//   - status moves that target their user (or the user's side, the field, the ally) and whose row has a handler on
//     the move itself (onPrepareHit, onTryHit, onModifyMove: Detect, Ally Switch, Clangorous Soul, Destiny Bond,
//     Growth, Healing Wish, Revival Blessing, Shed Tail, Helping Hand, the Protect family, Endure, Substitute). The
//     move pools hold only damaging moves and status moves aimed at a foe, so these are never the move used; they
//     are asked as the scenarios ask them (calc/scenarios/stat_dependent/status_*.json): target = the user itself
//     (the ally for an adjacentAlly move).
//   - abilities that act only through a Pokemon's weight (onModifyWeight: Heavy Metal, Light Metal), which run only
//     when a weight-based move is used (Low Kick, Grass Knot: the target's weight; Heavy Slam, Heat Crash: both).
// A row focus is drawn from its own random stream (makeSituation: rowFocusRng), so the main draw is unchanged
// when none is drawn; each focus row is picked equally often.
const WEIGHT_MOVES = ['lowkick', 'grassknot', 'heavyslam', 'heatcrash'];
const ROW_FOCUS_SHARE = 0.03;

function rowFocusPools(P, rows, moves, abilities, okId) {
	const rowOf = new Map(rows.map(r => [`${r.kind}:${r.id}`, r]));
	const moveLevel = e => !e.startsWith('condition.') && !e.startsWith('code:') && !e.startsWith('data:');
	const build = ok => {
		const selfMoves = moves.filter(m => m.category === 'Status' && !['normal', 'any', 'adjacentFoe'].includes(m.target) &&
			rowOf.has(`move:${m.id}`) && rowOf.get(`move:${m.id}`).events.some(moveLevel) && ok('move', m.id)).map(m => m.id);
		const weightMoves = WEIGHT_MOVES.filter(id => moves.some(m => m.id === id) && ok('move', id));
		const weightAbilities = weightMoves.length ? rows.filter(r => r.kind === 'ability' && r.events.includes('onModifyWeight') &&
			abilities.includes(r.id) && ok('ability', r.id)).map(r => r.id).sort() : [];
		const list = [...selfMoves.map(id => ({kind: 'selfMove', id})), ...weightAbilities.map(id => ({kind: 'weight', id}))];
		return {selfMoves, weightMoves, weightAbilities, list};
	};
	P.rowFocus = build(() => true);
	P.ported.rowFocus = build(okId);
}

/** One row focus (ROW_FOCUS_SHARE of the non-plain draws with no other focus), or null. */
function drawRowFocus(frng, plain) {
	if (plain === true || !frng) return null;
	const P = pools();
	const F = plain === 'ported' ? P.ported.rowFocus : P.rowFocus;
	if (!F.list.length || !chance(frng, ROW_FOCUS_SHARE)) return null;
	const pick = frng.pick(F.list);
	if (pick.kind === 'selfMove') return {kind: pick.kind, move: pick.id};
	const move = frng.pick(F.weightMoves);
	// Heavy Slam and Heat Crash read both weights; Low Kick and Grass Knot only the target's
	const onAttacker = ['heavyslam', 'heatcrash'].includes(move) && chance(frng, 0.5);
	return {kind: pick.kind, move, ability: pick.id, onAttacker};
}

// ---------------------------------------------------------------------------------------------------------
// One draw

function mix(...xs) {
	let h = 0x811c9dc5;
	for (const x of xs) {
		h = Math.imul(h ^ (x >>> 0), 0x01000193) >>> 0;
		h = (h ^ (h >>> 15)) >>> 0;
		h = Math.imul(h, 0x2c1b3c6d) >>> 0;
	}
	return h >>> 0;
}

function chance(rng, p) {
	return rng.float() < p;
}

/** Stat Points and nature: a usage spread (pool species), an unusual one [C17] or an extreme one. */
function drawSpread(rng, entry, f) {
	const P = pools();
	const r = rng.float();
	if (entry && r < 0.55) {
		const {usageSpreads} = require('../teams3');
		const u = usageSpreads(entry, P.table);
		if (u.list.length) {
			const x = rng.float() * u.total;
			const d = u.list.find(e => e.cum > x) || u.list[u.list.length - 1];
			f.spreadUsage++;
			return {nature: d.nature, evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...d.evs}};
		}
	}
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	if (r < 0.8) {
		for (let left = 66; left > 0; left--) {
			const open = STATS.filter(s => evs[s] < 32);
			evs[rng.pick(open)]++;
		}
		f.spreadUnusual++;
	} else {
		// extremes: two stats at 32 and the other two points anywhere, or nothing at all
		if (!chance(rng, 0.2)) {
			const a = rng.pick(STATS);
			const b = rng.pick(STATS.filter(s => s !== a));
			evs[a] = 32;
			evs[b] = 32;
			evs[rng.pick(STATS.filter(s => s !== a && s !== b))] = 2;
		}
		f.spreadExtreme++;
	}
	return {nature: rng.pick(P.natures), evs};
}

function drawMove(rng, plain, f) {
	const P = pools();
	if (plain === 'ported') {
		if (chance(rng, 0.06)) return rng.pick(P.ported.status);
		return rng.pick(P.ported.damaging);
	}
	if (plain) {
		if (chance(rng, 0.06)) return rng.pick(P.moves.plainStatus);
		return rng.pick(P.moves.plainDamaging);
	}
	const r = rng.float();
	if (r < 0.45) { f.moveRow++; return rng.pick(P.moves.rowDamaging); }
	if (r < 0.50) { f.moveRow++; return rng.pick(P.moves.rowStatus); }
	if (r < 0.54) return rng.pick(P.moves.plainStatus);
	return rng.pick(P.moves.plainDamaging);
}

function drawItem(rng, plain, f) {
	const P = pools();
	if (chance(rng, 0.15)) return '';
	if (plain === 'ported') return rng.pick(P.ported.items);
	if (plain) return rng.pick(P.items.plain);
	if (chance(rng, 0.75)) { f.itemRow++; return rng.pick(chance(rng, 0.85) ? P.items.damageRows : P.items.rows); }
	return rng.pick(P.items.plain);
}

function drawAbility(rng, plain, speciesName, f) {
	const P = pools();
	if (plain === 'ported') return rng.pick(P.ported.abilities);
	if (plain) return rng.pick(P.abilities.plain);
	if (chance(rng, 0.75)) { f.abilityRow++; return rng.pick(chance(rng, 0.85) ? P.abilities.damageRows : P.abilities.rows); }
	const own = Object.values(DEX.species.get(speciesName).abilities).map(toID).filter(a => P.abilities.plain.includes(a) || P.abilities.rows.includes(a));
	return own.length ? rng.pick(own) : rng.pick(P.abilities.plain);
}

/** A set: species (a pool Pokémon or its Mega's base with the stone, or another Reg M-D species). */
function drawMon(rng, plain, f, {wantMega = false, move = null, ability = null} = {}) {
	const P = pools();
	let species, item, entry = null, mega = null;
	if (wantMega) {
		const m = rng.pick(P.megas);
		species = m.base;
		item = m.stone;
		mega = m.mega;
		const {poolEntry} = require('../teams3');
		entry = poolEntry(m.mega, P.table) || poolEntry(m.base, P.table);
	} else {
		species = chance(rng, 0.6) ? rng.pick(P.pool) : rng.pick(P.species);
		const {poolEntry} = require('../teams3');
		entry = poolEntry(species, P.table);
		item = drawItem(rng, plain, f);
	}
	if (entry) f.poolSpecies++;
	else f.otherSpecies++;
	const spread = drawSpread(rng, entry, f);
	const moves = [move || drawMove(rng, plain, f)];
	while (moves.length < 4) {
		const m = drawMove(rng, plain, f);
		if (!moves.includes(m)) moves.push(m);
	}
	return {
		set: {name: '', species, item: DEX.items.get(item).name || '',
			ability: DEX.abilities.get(ability || drawAbility(rng, plain, species, f)).name,
			moves: moves.map(m => DEX.moves.get(m).name), nature: spread.nature, gender: '', evs: spread.evs,
			ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50},
		mega,
	};
}

/** The target for a move from an attacker slot. */
function drawTarget(rng, attacker, moveId, f) {
	const m = DEX.moves.get(moveId);
	const side = attacker.slice(0, 2);
	const foeSide = side === 'p1' ? 'p2' : 'p1';
	const ally = `${side}${attacker[2] === 'a' ? 'b' : 'a'}`;
	const foe = `${foeSide}${rng.pick(['a', 'b'])}`;
	if (['normal', 'any'].includes(m.target) && chance(rng, 0.12)) { f.targetAlly++; return ally; }
	if (m.target === 'allAdjacent' && chance(rng, 0.3)) { f.targetAlly++; return ally; }
	return foe;
}

const FEATURE_KEYS = ['poolSpecies', 'otherSpecies', 'spreadUsage', 'spreadUnusual', 'spreadExtreme', 'moveRow', 'itemRow',
	'abilityRow', 'megaAttacker', 'megaTarget', 'megaHeldNotEvolved', 'itemRemoved', 'itemUsedUp', 'abilityChanged',
	'abilitySuppressed', 'hpChanged', 'status', 'boosts', 'weather', 'terrain', 'pseudoWeather', 'sideCondition',
	'tailwind', 'trickroom', 'screens', 'volatile', 'allyEffect', 'fainted', 'spreadMove', 'oneTargetStanding',
	'targetAlly', 'typeAdded', 'typesChanged', 'viewerIsTarget', 'statusMove', 'protectionBypass', 'itemFocus', 'rowFocus',
	// U9 (speed mode)
	'speedAbility', 'speedItem', 'priorityMove', 'paralysis', 'speedBoost', 'magicroom', 'weatherSuppressed'];

function draw(rng, mode, plain, frng = null) {
	const P = pools();
	const f = Object.fromEntries(FEATURE_KEYS.map(k => [k, 0]));
	const attacker = rng.pick(SLOTS);
	// 3% of non-plain situations: a protection the attacker's HitProtect ability can get through (Quick Guard or
	// Wide Guard on the target's side, a contact move that asks it, Unseen Fist or Piercing Drill), so the 0.25x
	// of the Champions modifyDamage and those rows are active often enough for 3.14b (U5)
	const bypassPools = plain === 'ported' ? P.ported : P;
	const bypass = plain !== true && bypassPools.bypassMoves.length && bypassPools.hitProtectAbilities.length && chance(rng, 0.03);
	// 4% of the other non-plain situations: an item focus (U6; drawItemFocus)
	const focus = plain !== true && !bypass && chance(rng, 0.04) ? drawItemFocus(rng, plain) : null;
	let move = bypass ? rng.pick(bypassPools.bypassMoves) : focus && focus.move ? focus.move : drawMove(rng, plain, f);
	let target = drawTarget(rng, attacker, move, f);
	// U13 (3.14b): a row focus from its own stream (drawRowFocus); the main stream is used exactly as without one
	const rowFocus = !bypass && !focus ? drawRowFocus(frng, plain) : null;
	if (rowFocus) {
		f.rowFocus++;
		move = rowFocus.move;
		if (rowFocus.kind === 'selfMove') {
			f.moveRow++;
			target = DEX.moves.get(move).target === 'adjacentAlly' ? `${attacker.slice(0, 2)}${attacker[2] === 'a' ? 'b' : 'a'}` : attacker;
		}
	}
	const megaSlot = chance(rng, 0.25) ? (chance(rng, 0.6) ? attacker : target) : null;
	const mons = {};
	for (const s of SLOTS) {
		mons[s] = drawMon(rng, plain, f, {wantMega: s === megaSlot, move: s === attacker ? move : null,
			ability: bypass && s === attacker ? rng.pick(bypassPools.hitProtectAbilities) : null});
	}
	const focusSteps = [];
	if (focus) {
		f.itemFocus++;
		const partnerOf = s => `${s.slice(0, 2)}${s[2] === 'a' ? 'b' : 'a'}`;
		if (focus.attackerItem && megaSlot !== attacker) {
			mons[attacker].set.item = DEX.items.get(focus.attackerItem).name;
			if (focus.attackerSpecies) mons[attacker].set.species = focus.attackerSpecies;
		}
		if (focus.targetItem && megaSlot !== target) mons[target].set.item = DEX.items.get(focus.targetItem).name;
		if (focus.targetTypes) focusSteps.push({op: 'types', slot: target, types: focus.targetTypes});
		const foeSide = target.startsWith('p1') ? 'p2' : 'p1';
		if (focus.abilities.foe) focusSteps.push({op: 'ability', slot: `${foeSide}${rng.pick(['a', 'b'])}`, ability: DEX.abilities.get(focus.abilities.foe).name});
		if (focus.abilities.target) focusSteps.push({op: 'ability', slot: target, ability: DEX.abilities.get(focus.abilities.target).name});
		if (focus.abilities.targetPartner) {
			focusSteps.push({op: 'ability', slot: partnerOf(target), ability: DEX.abilities.get(focus.abilities.targetPartner).name});
		}
	}
	if (rowFocus && rowFocus.kind === 'weight') {
		focusSteps.push({op: 'ability', slot: rowFocus.onAttacker ? attacker : target, ability: DEX.abilities.get(rowFocus.ability).name});
	}
	const teams = {p1: [mons.p1a.set, mons.p1b.set], p2: [mons.p2a.set, mons.p2b.set]};
	for (const s of ['p1', 'p2']) while (teams[s].length < 4) teams[s].push(drawMon(rng, plain, f).set);
	const steps = [];
	if (bypass) {
		const m = DEX.moves.get(move);
		steps.push({op: 'side', side: target.slice(0, 2), id: m.priority > 0 ? 'quickguard' : 'wideguard'});
		f.protectionBypass++;
	}
	const others = SLOTS.filter(s => s !== attacker && s !== target);
	if (megaSlot && chance(rng, 0.8)) {
		steps.push({op: 'mega', slot: megaSlot});
		if (plain === 'ported') {
			const own = toID(DEX.species.get(mons[megaSlot].mega).abilities[0]);
			if (!P.ported.abilities.includes(own)) {
				steps.push({op: 'ability', slot: megaSlot, ability: DEX.abilities.get(rng.pick(P.ported.abilities)).name});
			}
		} else if (plain) {
			steps.push({op: 'ability', slot: megaSlot, ability: DEX.abilities.get(rng.pick(P.abilities.plain)).name});
		}
		f[megaSlot === attacker ? 'megaAttacker' : 'megaTarget']++;
	} else if (megaSlot) {
		f.megaHeldNotEvolved++;
	}
	if (DEX.moves.get(move).category === 'Status') f.statusMove++;
	const mt = DEX.moves.get(move).target;
	if (mt === 'allAdjacentFoes' || mt === 'allAdjacent') f.spreadMove++;
	// fainted: one Pokémon that is neither attacker nor target
	let fainted = null;
	if (chance(rng, 0.15)) {
		fainted = rng.pick(others);
		steps.push({op: 'faint', slot: fainted});
		f.fainted++;
	}
	for (const s of [attacker, target]) {
		if (chance(rng, 0.35)) {
			steps.push({op: 'boosts', slot: s, boosts: Object.fromEntries(BOOSTS.filter(() => chance(rng, 0.35))
				.map(b => [b, rng.int(13) - 6]))});
			f.boosts++;
		}
		if (chance(rng, 0.15)) {
			const statuses = plain === 'ported' ? P.ported.statuses : plain ? P.plainStatuses : P.statuses;
			steps.push({op: 'status', slot: s, status: rng.pick(statuses)});
			f.status++;
		}
		if (chance(rng, 0.04)) {
			steps.push({op: 'addType', slot: s, type: rng.pick(DEX.types.names().filter(t => t !== 'Stellar'))});
			f.typeAdded++;
		} else if (chance(rng, 0.03)) {
			steps.push({op: 'types', slot: s, types: [rng.pick(DEX.types.names().filter(t => t !== 'Stellar'))]});
			f.typesChanged++;
		}
	}
	if (plain !== true) {
		for (const s of SLOTS) {
			if (chance(rng, 0.05)) { steps.push({op: 'item', slot: s, item: ''}); f.itemRemoved++; } else if (chance(rng, 0.04)) {
				steps.push({op: 'useItem', slot: s});
				f.itemUsedUp++;
			}
			if (chance(rng, 0.06)) {
				const pick = plain === 'ported' ? P.ported.abilities : P.abilities.rows;
				steps.push({op: 'ability', slot: s, ability: DEX.abilities.get(rng.pick(pick)).name});
				f.abilityChanged++;
			}
			if (chance(rng, 0.15)) {
				const v = rng.pick(plain === 'ported' ? P.ported.volatiles : P.volatiles);
				steps.push({op: 'volatile', slot: s, id: v});
				// Helping Hand from both allies (or an Instructed one): its multiplier becomes 1.5 x 1.5
				if (v === 'helpinghand' && chance(rng, 0.3)) steps.push({op: 'volatile', slot: s, id: v});
				f.volatile++;
				if (v === 'gastroacid') f.abilitySuppressed++;
				if (s !== attacker && s !== target) f.allyEffect++;
			}
		}
		if (chance(rng, 0.5)) { steps.push({op: 'weather', id: rng.pick(P.weathers)}); f.weather++; }
		if (chance(rng, 0.45)) { steps.push({op: 'terrain', id: rng.pick(P.terrains)}); f.terrain++; }
		if (chance(rng, 0.15)) {
			const id = rng.pick(P.pseudo);
			steps.push({op: 'pseudo', id});
			f.pseudoWeather++;
			if (id === 'trickroom') f.trickroom++;
		}
		for (const side of ['p1', 'p2']) {
			if (chance(rng, 0.4)) {
				const id = rng.pick(P.sideConds);
				steps.push({op: 'side', side, id});
				f.sideCondition++;
				if (id === 'tailwind') f.tailwind++;
				if (['reflect', 'lightscreen', 'auroraveil'].includes(id)) f.screens++;
			}
		}
	}
	steps.push(...focusSteps.filter(st => !st.slot || st.slot !== fainted));
	for (const s of SLOTS) if (chance(rng, 0.3) && s !== fainted) {
		steps.push({op: 'hpFraction', slot: s, fraction: rng.float()});
		f.hpChanged++;
	}
	const viewer = chance(rng, 0.25) ? target.slice(0, 2) : attacker.slice(0, 2);
	if (viewer !== attacker.slice(0, 2)) f.viewerIsTarget++;
	return {f, attacker, target, move, viewer, setup: {p1: teams.p1, p2: teams.p2, steps}};
}

/** hpFraction steps are resolved to exact HP once the battle exists (the setup keeps the exact 'hp' step). */
function resolveSteps(battle, steps) {
	return steps.map(st => {
		if (st.op !== 'hpFraction') return st;
		const p = slotMon(battle, st.slot);
		return {op: 'hp', slot: st.slot, hp: 1 + Math.floor(st.fraction * p.maxhp)};
	});
}

/** The first handler-table row present on the field ('kind:id'), or null. */
function rowPresent(battle) {
	const P = pools();
	const has = (kind, id) => (id && P.isRow(kind, id) ? `${kind}:${id}` : null);
	const anyKind = id => ['condition', 'move', 'ability', 'item'].map(k => has(k, id)).find(Boolean) || null;
	const ids = [];
	for (const p of battle.getAllActive()) {
		const found = has('ability', p.ability) || has('item', p.item) || anyKind(p.status) || anyKind(p.species.id) ||
			anyKind(toID(p.baseSpecies.name));
		if (found) return found;
		ids.push(...Object.keys(p.volatiles));
	}
	ids.push(battle.field.weather, battle.field.terrain, ...Object.keys(battle.field.pseudoWeather));
	for (const side of battle.sides) ids.push(...Object.keys(side.sideConditions));
	for (const id of ids) {
		const found = anyKind(id);
		if (found) return found;
	}
	return null;
}

function describeBattle(battle, sit) {
	const mon = p => p && {
		slot: p.side.id + 'ab'[p.position], species: p.species.name, baseSpecies: p.baseSpecies.name, item: p.item,
		lastItem: p.lastItem || undefined,
		ability: p.ability, suppressed: !!p.volatiles.gastroacid, hp: p.hp, maxhp: p.maxhp, status: p.status, fainted: p.fainted,
		boosts: Object.fromEntries(Object.entries(p.boosts).filter(([, v]) => v)), types: p.getTypes(),
		addedType: p.addedType || undefined, volatiles: Object.keys(p.volatiles).sort(), mega: !!p.species.isMega,
		nature: p.set.nature, evs: p.set.evs,
	};
	return {
		attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit, viewer: sit.viewer,
		mons: SLOTS.map(s => mon(slotMon(battle, s))),
		weather: battle.field.weather, terrain: battle.field.terrain, pseudoWeather: Object.keys(battle.field.pseudoWeather).sort(),
		sides: Object.fromEntries(battle.sides.map(s => [s.id, Object.keys(s.sideConditions).sort()])),
		targetsStanding: battle.sides.map(s => s.active.filter(p => p && !p.fainted && p.hp > 0).length),
	};
}

/**
 * Which hit of a multi-hit move the situation asks for (move.hit, U8): 1 to the move's most hits (Beat Up: 1 to the
 * number of Pokémon that can join, Showdown's move.allies: the user and every ally neither fainted nor statused),
 * drawn from its own stream so the rest of the draw is unchanged; 1 for other moves.
 */
function drawHit(moveId, seed, index, attempt, user) {
	const m = DEX.moves.get(moveId);
	const most = m.id === 'beatup' ? user.side.pokemon.filter(a => a === user || !a.fainted && !a.status).length :
		Array.isArray(m.multihit) ? m.multihit[1] : (m.multihit || 1);
	if (most <= 1) return 1;
	return 1 + (mix(seed, index, attempt, 0x48495420) % most);
}

function makeSituation({seed, index, mode = 'damage', plain = false, ported = false} = {}) {
	if (plain && ported) throw new Error('makeSituation: plain and ported are exclusive');
	if (!Number.isInteger(seed) || !Number.isInteger(index)) throw new Error('makeSituation: integer seed and index are required');
	if (mode !== 'damage' && mode !== 'speed') throw new Error(`makeSituation: unknown mode ${mode}`);
	if (mode === 'speed' && plain) throw new Error('makeSituation: plain is a damage-mode draw');
	let lastErr = null;
	const redrawReasons = [];
	for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
		const rng = new Rng(mix(seed, index, mode === 'speed' ? 2 : 1, plain ? 1 : ported ? 2 : 0, attempt));
		// U13 (3.14b): the row focus's own stream (drawRowFocus)
		const frng = new Rng(mix(seed, index, 0x524f5746, plain ? 1 : ported ? 2 : 0, attempt));
		const d = mode === 'speed' ? drawSpeed(rng) : draw(rng, mode, ported ? 'ported' : plain, frng);
		const battleSeed = rng.u32();
		try {
			// pass 1 resolves HP fractions against real max HP; pass 2 is the exact setup kept for the record
			const first = buildSituation({seed: battleSeed, p1: d.setup.p1, p2: d.setup.p2,
				steps: d.setup.steps.filter(s => s.op !== 'hpFraction')});
			const steps = resolveSteps(first.battle, d.setup.steps);
			const setup = {seed: battleSeed, p1: d.setup.p1, p2: d.setup.p2, steps};
			const {game, battle} = buildSituation(setup);
			if (mode === 'speed') {
				const sit = {battle, game, setup, attacker: null, target: null, move: null, hit: 1, viewer: d.viewer,
					features: d.f, attempts: attempt + 1, redrawReasons, seed, index, mode, plain, ported};
				sit.describe = () => describeBattle(battle, sit);
				return sit;
			}
			const atk = slotMon(battle, d.attacker);
			if (atk.fainted || !atk.hp) throw new Error('the attacker is not standing');
			const tgt = slotMon(battle, d.target);
			if (tgt.fainted || !tgt.hp) throw new Error('the target is not standing');
			const row = plain ? rowPresent(battle) : null;
			if (row) throw new Error(`a handler-table row is present in a plain situation (${row})`);
			const foes = battle[d.attacker.slice(0, 2) === 'p1' ? 'p2' : 'p1'].active.filter(p => p && !p.fainted && p.hp > 0).length;
			if (foes === 1) d.f.oneTargetStanding++;
			const sit = {battle, game, setup, attacker: d.attacker, target: d.target, move: d.move, hit: drawHit(d.move, seed, index, attempt, atk),
				viewer: d.viewer,
				features: d.f, attempts: attempt + 1, redrawReasons, seed, index, mode, plain, ported};
			sit.describe = () => describeBattle(battle, sit);
			return sit;
		} catch (e) {
			lastErr = e;
			redrawReasons.push(String(e.message).replace(/[0-9]+/g, 'N').slice(0, 100));
		}
	}
	throw new Error(`makeSituation(seed ${seed}, index ${index}): no situation built in ${MAX_ATTEMPTS} attempts; last: ${lastErr && lastErr.message}`);
}

// ---------------------------------------------------------------------------------------------------------
// The run

/**
 * The handler-table rows active in one computation: every row whose handler ran in the reference's computation,
 * plus every row with no handler function at all (only 'data:' / 'code:' entries, e.g. a move's critRatio or
 * Levitate in isGrounded) that is present (engine/src/harness/calc_coverage.js presentEntities: the attacker's
 * and target's ability, item, status and volatiles, the move, side conditions, weather, terrain and
 * pseudo-weathers). The same rule 3.1b's coverage uses for a scenario.
 */
function activeRows(ref, sit) {
	const P = pools();
	const {presentEntities, rowKeyOf} = require('../../harness/calc_coverage');
	const out = new Set(ref.handlers.map(rowKeyOf).filter(h => P.rowKeys.has(h)));
	const input = sit.game.factInput(sit.attacker.slice(0, 2), {trueSpreads: true});
	for (const key of presentEntities(input, {attacker: sit.attacker, target: sit.target, move: sit.move})) {
		if (P.handlerless.has(key)) out.add(key);
	}
	return [...out].sort();
}

function loadCalculator(calculator) {
	if (calculator && typeof calculator === 'object') return calculator;
	if (calculator === 'verify') return require('../binding').load({mode: 'verify'});
	if (calculator === 'planted') return require('../binding').load({mode: 'verify', planted: true});
	throw new Error(`run: unknown calculator ${JSON.stringify(calculator)}`);
}

function run({n, seed, start = 0, mode = 'damage', plain = false, ported = false, calculator = 'verify', allGuesses = 0, progressPath = null,
	progressEveryS = 60, check = '3.14a', onResult = null} = {}) {
	if (!Number.isInteger(n) || n < 1) throw new Error('run: n must be a positive integer');
	if (!Number.isInteger(seed)) throw new Error('run: an integer seed is required');
	// allGuesses needs the real calculator: 'verify', or the verify-mode addon handle itself (not a stub or a plant)
	const real = calculator === 'verify' || (calculator && typeof calculator === 'object' && calculator.binding === 'napi-rs' &&
		calculator.mode === 'verify' && !calculator.planted);
	if (allGuesses > 0 && !real) throw new Error('run: allGuesses (3.14d, 3.16a) needs the real calculator');
	if (mode === 'speed') return runSpeed({n, seed, start, ported, calculator, allGuesses, progressPath, progressEveryS, check, onResult});
	const {Reference} = require('../../reference/damage');
	const {rowKeyOf} = require('../../harness/calc_coverage');
	const calc = loadCalculator(calculator);
	const P = pools();
	const tally = new Tally();
	const perHandler = {};
	const perHandlerComputed = {};
	const dimensions = Object.fromEntries(FEATURE_KEYS.map(k => [k, 0]));
	let threePlus = 0, otherRandom = 0, situations = 0, redraws = 0;
	// 3.14d (U11): every batched spread guess, in the first allGuesses situations (harness/calc_guesses.js)
	const guesses = {compared: 0, mismatches: 0, notComputed: 0, noGuess: 0, staleSpeed: 0, examples: []};
	const guessTable = allGuesses > 0 ? require('../odds').loadTable() : null;
	const redrawReasons = {};
	const buildHash = calc.buildHash ? calc.buildHash() : null;
	const progress = progressPath ? new ProgressWriter(progressPath, {check, runSeed: seed, target: n, buildHash, everyS: progressEveryS}) : null;
	let ran = n; // situations run (fewer when stopped early)
	for (let k = 0; k < n; k++) {
		const index = start + k;
		let sit = null;
		try {
			sit = makeSituation({seed, index, mode, plain, ported});
			situations++;
			redraws += sit.attempts - 1;
			for (const why of sit.redrawReasons) redrawReasons[why] = (redrawReasons[why] || 0) + 1;
			for (const [key, v] of Object.entries(sit.features)) if (v) dimensions[key]++;
			const ref = new Reference(sit.battle).damage({attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit});
			if (ref.otherRandom) otherRandom++;
			const rows = activeRows(ref, sit);
			for (const h of rows) perHandler[h] = (perHandler[h] || 0) + 1;
			if (rows.length >= 3) threePlus++;
			const input = sit.game.factInput(sit.viewer, {trueSpreads: true});
			const out = calc.damage(input, {attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit});
			const cmp = compareDamage(ref, out);
			if (!cmp.notComputed) {
				const unhandled = ref.handlers.map(rowKeyOf).filter(h => P.rowKeys.has(h) && !P.handled.has(h));
				if (unhandled.length) {
					throw new Error(`a value was given although the reference ran handlers of rows not handled: ${[...new Set(unhandled)].join(', ')}`);
				}
			}
			if (!cmp.notComputed) for (const h of rows) perHandlerComputed[h] = (perHandlerComputed[h] || 0) + 1;
			tally.add(cmp, cmp.counted && cmp.equal ? null : {seed, index, mode, plain, ported, describe: sit.describe()});
			if (k < allGuesses) {
				const {compareGuesses} = require('../../harness/calc_guesses');
				const g = compareGuesses({calc, table: guessTable, battle: sit.battle, input: sit.game.factInput(sit.viewer),
					request: {attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit}, anyRow: true});
				for (const key of ['compared', 'mismatches', 'notComputed', 'noGuess', 'staleSpeed']) guesses[key] += g[key];
				for (const e of g.examples) if (guesses.examples.length < 20) guesses.examples.push({seed, index, ...e});
			}
			if (onResult) onResult(index, cmp, sit);
		} catch (e) {
			tally.error(e, {seed, index, mode, plain, ported, describe: sit ? sit.describe() : null});
		}
		if (progress) {
			const s = tally.summary;
			// a batched spread guess that differs (3.14d) counts in the progress line too
			progress.update(k + 1, {mismatches: s.mismatches + guesses.mismatches, errors: s.errors + s.uncounted});
			if (progress.stopped) { ran = k + 1; break; } // checkpoint stop (formal calls and hunt slices; progress.js)
		}
	}
	const s0 = tally.summary;
	// 3.14d: a guess that differs from the reference is a mismatch of the run like any other
	const s = {...s0, mismatches: s0.mismatches + guesses.mismatches, passed: s0.passed && guesses.mismatches === 0};
	if (progress) progress.close(ran, {mismatches: s.mismatches, errors: s.errors + s.uncounted});
	return {
		...s, perHandler, perHandlerComputed, threePlusShare: situations ? threePlus / situations : 0,
		guessesCompared: guesses.compared, guesses,
		otherRandom, redraws, redrawReasons, path: 'production', dimensions, n: ran, seed, start, mode, plain, ported,
	};
}

// ---------------------------------------------------------------------------------------------------------
// Speed mode (U9, check 3.4c)

/** One speed situation: four Pokémon and the field, weighted towards the speed and order rows. */
function drawSpeed(rng) {
	const P = pools();
	const S = P.speed;
	const f = Object.fromEntries(FEATURE_KEYS.map(k => [k, 0]));
	const megaSlot = chance(rng, 0.3) ? rng.pick(SLOTS) : null;
	const speedMove = () => {
		const r = rng.float();
		if (r < 0.2) return rng.pick(S.moves);
		if (r < 0.4) { f.priorityMove++; return rng.pick(S.priorityMoves); }
		if (r < 0.55) return rng.pick(S.statusMoves);
		if (r < 0.65) return rng.pick(S.flyingMoves);
		return drawMove(rng, false, f);
	};
	const mons = {};
	for (const s of SLOTS) {
		const m = drawMon(rng, false, f, {wantMega: s === megaSlot,
			ability: chance(rng, 0.5) ? (f.speedAbility++, rng.pick(S.abilities)) : null});
		const moves = [];
		for (let tries = 0; moves.length < 4 && tries < 20; tries++) {
			const mv = DEX.moves.get(speedMove()).name;
			if (!moves.includes(mv)) moves.push(mv);
		}
		m.set.moves = moves;
		if (s !== megaSlot && chance(rng, 0.35)) { m.set.item = DEX.items.get(rng.pick(S.items)).name; f.speedItem++; }
		mons[s] = m;
	}
	const teams = {p1: [mons.p1a.set, mons.p1b.set], p2: [mons.p2a.set, mons.p2b.set]};
	for (const side of ['p1', 'p2']) while (teams[side].length < 4) teams[side].push(drawMon(rng, false, f).set);
	const steps = [];
	if (megaSlot && chance(rng, 0.75)) { steps.push({op: 'mega', slot: megaSlot}); f.megaAttacker++; } else if (megaSlot) f.megaHeldNotEvolved++;
	let fainted = null;
	if (chance(rng, 0.1)) { fainted = rng.pick(SLOTS); steps.push({op: 'faint', slot: fainted}); f.fainted++; }
	for (const s of SLOTS) {
		if (s === fainted) continue;
		if (chance(rng, 0.4)) { steps.push({op: 'boosts', slot: s, boosts: {spe: rng.int(13) - 6}}); f.speedBoost++; }
		if (chance(rng, 0.25)) {
			const st = chance(rng, 0.5) ? 'par' : rng.pick(P.statuses);
			steps.push({op: 'status', slot: s, status: st});
			f.status++;
			if (st === 'par') f.paralysis++;
		}
		if (chance(rng, 0.06)) { steps.push({op: 'item', slot: s, item: ''}); f.itemRemoved++; } else if (chance(rng, 0.06)) {
			steps.push({op: 'useItem', slot: s});
			f.itemUsedUp++;
		}
		if (chance(rng, 0.06)) {
			steps.push({op: 'ability', slot: s, ability: DEX.abilities.get(rng.pick(chance(rng, 0.6) ? S.abilities : P.abilities.rows)).name});
			f.abilityChanged++;
		}
		if (chance(rng, 0.2)) {
			const v = rng.pick(['unburden', 'gastroacid', 'gastroacid', 'roost', 'smackdown', 'magnetrise', 'ingrain', 'substitute']);
			steps.push({op: 'volatile', slot: s, id: v});
			f.volatile++;
			if (v === 'gastroacid') f.abilitySuppressed++;
		}
		if (chance(rng, 0.04)) {
			steps.push({op: 'types', slot: s, types: [rng.pick(DEX.types.names().filter(t => t !== 'Stellar'))]});
			f.typesChanged++;
		}
		if (chance(rng, 0.3)) { steps.push({op: 'hpFraction', slot: s, fraction: rng.float()}); f.hpChanged++; }
	}
	if (chance(rng, 0.6)) { steps.push({op: 'weather', id: rng.pick(P.weathers)}); f.weather++; }
	if (chance(rng, 0.45)) { steps.push({op: 'terrain', id: rng.pick(P.terrains)}); f.terrain++; }
	if (chance(rng, 0.35)) { steps.push({op: 'pseudo', id: 'trickroom'}); f.pseudoWeather++; f.trickroom++; }
	if (chance(rng, 0.08)) { steps.push({op: 'pseudo', id: 'magicroom'}); f.pseudoWeather++; f.magicroom++; }
	for (const side of ['p1', 'p2']) {
		if (chance(rng, 0.35)) { steps.push({op: 'side', side, id: 'tailwind'}); f.sideCondition++; f.tailwind++; }
	}
	const viewer = rng.pick(['p1', 'p2']);
	if (viewer === 'p2') f.viewerIsTarget++;
	return {f, attacker: null, target: null, move: null, viewer, setup: {p1: teams.p1, p2: teams.p2, steps}};
}

/**
 * One speed comparison: the reference's {speeds, order, priority} against the calculator's for every slot the
 * calculator computed. -> {counted, equal, diffs, notComputed?, slots: {compared, notComputed, causes}}
 */
function compareSpeeds(ref, out) {
	const diffs = [];
	const slots = {compared: 0, notComputed: 0, causes: {}};
	if (!out || typeof out !== 'object' || !out.speeds || !out.priority || !Array.isArray(out.order)) {
		return {counted: false, equal: false, diffs, reason: 'incomplete speed answer', slots};
	}
	const computed = [];
	for (const slot of Object.keys(ref.speeds)) {
		const c = out.speeds[slot];
		if (c && c.notComputed) {
			slots.notComputed++;
			const cause = c.notComputed.cause || 'no cause given';
			slots.causes[cause] = (slots.causes[cause] || 0) + 1;
			continue;
		}
		slots.compared++;
		computed.push(slot);
		const same = (a, b) => !!a && !!b && a.priority === b.priority && a.fractional === b.fractional &&
			Object.keys(a).length === 2 && Object.keys(b).length === 2;
		if (!c || c.stat !== ref.speeds[slot].stat || c.actionSpeed !== ref.speeds[slot].actionSpeed) {
			diffs.push({field: 'speed', slot, ref: ref.speeds[slot], calc: c || null});
		}
		const pc = out.priority[slot];
		if (pc && pc.notComputed) {
			diffs.push({field: 'priority', slot, ref: ref.priority[slot], calc: pc, reason: 'speed computed, priority not'});
		} else {
			const keys = new Set([...Object.keys(ref.priority[slot] || {}), ...Object.keys(pc || {})]);
			for (const k of keys) {
				if (!pc || !same(pc[k], ref.priority[slot][k])) diffs.push({field: 'priority', slot, move: k, ref: ref.priority[slot][k], calc: pc ? pc[k] : null});
			}
		}
	}
	for (const slot of Object.keys(out.speeds)) if (!(slot in ref.speeds)) diffs.push({field: 'speed', slot, ref: null, calc: out.speeds[slot]});
	const refOrder = ref.order.filter(s => computed.includes(s));
	if (JSON.stringify(refOrder) !== JSON.stringify(out.order)) diffs.push({field: 'order', ref: refOrder, calc: out.order});
	if (!computed.length && !diffs.length) {
		return {counted: true, equal: true, diffs, notComputed: Object.keys(slots.causes)[0] || 'no slot computed', slots};
	}
	return {counted: true, equal: diffs.length === 0, diffs, slots};
}

/**
 * 3.16a on generated situations (merge of U9 and U11): every bucket representative of each of the viewer's hidden
 * opponents, set as a guess, gives the same Speed and action speed for every slot the calculator computes (through
 * the speed interface, U9's port, from the viewer's own view) as Showdown's own speed on a copy of the battle with
 * that bucket's spread set (ReferenceSpeedSource, the spread applied by Showdown's own arithmetic). A species with
 * no usage row is guessed with a pool row's representatives (as calc_guesses.js does for 3.14d).
 */
function compareBucketSpeeds({calc, table, battle, input}) {
	const odds = require('../odds');
	const {CalcSpeedSource} = require('../speedsource');
	const {ReferenceSpeedSource} = require('../../reference/spread');
	const src = new CalcSpeedSource(calc);
	// A constructed situation may hold an out-of-date Pokemon.speed (boosts or a status set after Showdown's last
	// updateSpeed); a guess cannot be set on such a Pokémon (reference/spread.js setSpread). Showdown runs
	// updateSpeed before every action, so the reference copy is first brought up to date with Showdown's own
	// updateSpeed (on a copy: the situation's battle is not touched); `refreshed` counts the situations where that
	// changed anything (a real game's move action is always up to date).
	const {Battle} = require('pokemon-showdown/dist/sim/battle');
	const {snapshotString} = require('../../reference/damage');
	const copy = Battle.fromJSON(snapshotString(battle));
	copy.send = () => {};
	const stale = copy.getAllActive().some(p => p.speed !== p.getActionSpeed());
	copy.updateSpeed();
	const ref = new ReferenceSpeedSource(copy);
	const out = {compared: 0, mismatches: 0, notComputed: 0, noGuess: 0, notComputedCauses: {}, noGuessCauses: {}, examples: [],
		refreshed: stale ? 1 : 0};
	const opp = input.side === 'p1' ? 'p2' : 'p1';
	const sideIn = input.sides[opp];
	sideIn.active.forEach((index, pos) => {
		if (index === null || index === undefined || index < 0) return;
		const mon = sideIn.mons[index];
		if (!mon || mon.fainted || mon.stats) return;
		const slot = opp + 'abcdef'[pos];
		const species = mon.sheetSpecies;
		let row = odds.rowOf(species, table);
		if (!row) {
			let h = 0;
			for (const ch of species) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
			row = table.pool[h % table.pool.length];
		}
		const members = calc.bucketMemberStats(row, mon.speciesId);
		table.rows[row].forEach((bucket, b) => {
			const [nature, rest] = bucket.rep.split(':');
			const v = rest.split('/').map(Number);
			const evs = {hp: v[0], atk: v[1], def: v[2], spa: v[3], spd: v[4], spe: v[5]};
			const c = src.speeds(input, {side: opp, index, slot, stats: members[b].rep});
			if (c.notComputed) {
				out.notComputed++;
				const k = String(c.notComputed.cause);
				out.notComputedCauses[k] = (out.notComputedCauses[k] || 0) + 1;
				return;
			}
			let r;
			try {
				r = ref.speeds(null, {slot, nature, evs});
			} catch (e) {
				// the reference refuses the guess (a transformed Pokémon, Power Trick or Power Shift: its stored stats
				// are not its spread's); counted apart with the cause
				out.noGuess++;
				const k = String(e && e.message || e);
				out.noGuessCauses[k] = (out.noGuessCauses[k] || 0) + 1;
				return;
			}
			for (const [s, x] of Object.entries(c.speeds)) {
				if (s.startsWith(opp) && s !== slot) continue; // the other hidden opponent: not this guess's slot
				if (x.notComputed) {
					out.notComputed++;
					const k = String(x.notComputed.cause);
					out.notComputedCauses[k] = (out.notComputedCauses[k] || 0) + 1;
					continue;
				}
				out.compared++;
				const y = r.speeds[s];
				if (!y || y.stat !== x.stat || y.actionSpeed !== x.actionSpeed || c.trickRoom !== r.trickRoom) {
					out.mismatches++;
					if (out.examples.length < 10) out.examples.push({guessed: slot, slot: s, row, bucket: b, rep: bucket.rep, calc: x, ref: y || null});
				}
			}
		});
	});
	return out;
}

function runSpeed({n, seed, start, ported, calculator, allGuesses = 0, progressPath, progressEveryS, check, onResult}) {
	const {referenceSpeedsTraced} = require('../../reference/speed');
	const {rowKeyOf, presentEntities} = require('../../harness/calc_coverage');
	const calc = loadCalculator(calculator);
	const P = pools();
	const tally = new Tally();
	const perHandler = {};
	const perHandlerComputed = {};
	const dimensions = Object.fromEntries(FEATURE_KEYS.map(k => [k, 0]));
	const slotTotals = {compared: 0, notComputed: 0, causes: {}};
	let threePlus = 0, situations = 0, redraws = 0, orderCompared = 0;
	const redrawReasons = {};
	// 3.16a on generated situations: bucket Speeds in the first allGuesses situations (compareBucketSpeeds)
	const guessSpeeds = {situations: 0, compared: 0, mismatches: 0, notComputed: 0, noGuess: 0, refreshed: 0, notComputedCauses: {},
		noGuessCauses: {}, examples: []};
	const guessTable = allGuesses > 0 ? require('../odds').loadTable() : null;
	if (guessTable) require('../odds').attach(calc, guessTable);
	const buildHash = calc.buildHash ? calc.buildHash() : null;
	const progress = progressPath ? new ProgressWriter(progressPath, {check: check === '3.14a' ? '3.4c' : check, runSeed: seed,
		target: n, buildHash, everyS: progressEveryS}) : null;
	let ran = n; // situations run (fewer when stopped early)
	for (let k = 0; k < n; k++) {
		const index = start + k;
		let sit = null;
		try {
			sit = makeSituation({seed, index, mode: 'speed', ported});
			situations++;
			redraws += sit.attempts - 1;
			for (const why of sit.redrawReasons) redrawReasons[why] = (redrawReasons[why] || 0) + 1;
			for (const [key, v] of Object.entries(sit.features)) if (v) dimensions[key]++;
			const before = JSON.stringify(sit.battle.toJSON());
			const ref = referenceSpeedsTraced(sit.battle);
			const input = sit.game.factInput(sit.viewer, {trueSpreads: true});
			if (JSON.stringify(sit.battle.toJSON()) !== before) throw new Error('the battle changed while it was read');
			const rows = new Set(ref.handlers.map(rowKeyOf).filter(h => P.rowKeys.has(h)));
			for (const key of presentEntities(input, null)) if (P.handlerless.has(key)) rows.add(key);
			for (const h of rows) perHandler[h] = (perHandler[h] || 0) + 1;
			if (rows.size >= 3) threePlus++;
			const out = calc.speeds(input);
			const cmp = compareSpeeds(ref, out);
			slotTotals.compared += cmp.slots.compared;
			slotTotals.notComputed += cmp.slots.notComputed;
			for (const [c, v] of Object.entries(cmp.slots.causes)) slotTotals.causes[c] = (slotTotals.causes[c] || 0) + v;
			if (!cmp.notComputed) {
				for (const h of rows) perHandlerComputed[h] = (perHandlerComputed[h] || 0) + 1;
				if (cmp.slots.compared >= 2) orderCompared++;
			}
			tally.add(cmp, cmp.counted && cmp.equal ? null : {seed, index, mode: 'speed', describe: sit.describe()});
			if (k < allGuesses) {
				const g = compareBucketSpeeds({calc, table: guessTable, battle: sit.battle, input: sit.game.factInput(sit.viewer)});
				guessSpeeds.situations++;
				for (const key of ['compared', 'mismatches', 'notComputed', 'noGuess', 'refreshed']) guessSpeeds[key] += g[key];
				for (const [c, v] of Object.entries(g.notComputedCauses)) guessSpeeds.notComputedCauses[c] = (guessSpeeds.notComputedCauses[c] || 0) + v;
				for (const [c, v] of Object.entries(g.noGuessCauses)) guessSpeeds.noGuessCauses[c] = (guessSpeeds.noGuessCauses[c] || 0) + v;
				for (const e of g.examples) if (guessSpeeds.examples.length < 20) guessSpeeds.examples.push({seed, index, ...e});
			}
			if (onResult) onResult(index, cmp, sit);
		} catch (e) {
			tally.error(e, {seed, index, mode: 'speed', describe: sit ? sit.describe() : null});
		}
		if (progress) {
			const s = tally.summary;
			progress.update(k + 1, {mismatches: s.mismatches + guessSpeeds.mismatches, errors: s.errors + s.uncounted});
			if (progress.stopped) { ran = k + 1; break; } // checkpoint stop (formal calls and hunt slices; progress.js)
		}
	}
	const s0 = tally.summary;
	const s = {...s0, mismatches: s0.mismatches + guessSpeeds.mismatches, passed: s0.passed && guessSpeeds.mismatches === 0};
	if (progress) progress.close(ran, {mismatches: s.mismatches, errors: s.errors + s.uncounted});
	return {
		...s, perHandler, perHandlerComputed, threePlusShare: situations ? threePlus / situations : 0,
		guessesCompared: guessSpeeds.compared, guessSpeeds,
		slotsCompared: slotTotals.compared, slotsNotComputed: slotTotals.notComputed, slotsNotComputedCauses: slotTotals.causes,
		orderCompared, otherRandom: 0, redraws, redrawReasons, path: 'production', dimensions, n: ran, seed, start, mode: 'speed',
		plain: false, ported,
	};
}

module.exports = {makeSituation, run, FEATURE_KEYS, pools, compareSpeeds, drawSpeed, compareBucketSpeeds};
