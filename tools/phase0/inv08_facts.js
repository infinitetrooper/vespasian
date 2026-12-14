#!/usr/bin/env node
// Phase 0, investigation 0.8 (throwaway measurement script, not product code): best fact code path (B7).
//
// Plays random-vs-random games of the format and, for every damaging hit of a move, compares the
// damage Showdown's battle log shows against the set of damage values each candidate predicts:
//
//   A "sim":  the simulator's own damage function on a COPIED battle. At the start of each move
//             action the live battle is serialized (Battle.toJSON) and a copy is rebuilt from it
//             (Battle.fromJSON). On the copy, the move is prepared the way useMoveInner prepares it
//             (ModifyType / ModifyMove events, spread flag from the real target count, PrepareHit),
//             then battle.actions.getDamage is called once per damage roll (the 16 rolls forced by
//             replacing the copy's randomizer) with the crit forced on or off, and the result goes
//             through the 'Damage' event (Focus Sash, Sturdy, ...) as in Battle.spreadDamage.
//   B "calc": Smogon's standalone damage calculator (@smogon/calc, gen 0 = Champions), with an
//             adapter that reads the same battle state (species/form, ability, item, nature, Stat
//             Points, boosts, status, HP, weather, terrain, screens, Helping Hand, Friend Guard,
//             ruin abilities, ...) into the calculator's Pokemon / Move / Field objects.
//
// Both predict from the state at the start of the move action (after everything earlier in the
// turn has happened). The only thing updated per hit is the target's HP just before that hit (from
// the log) and the hit number, for multi-hit moves. Both predictions are capped at that HP, because
// Showdown's Pokemon.damage caps damage at the remaining HP.
//
// "Actual damage" is read from Showdown's own battle log of the same game: the exact-HP lines
// (|split| secret lines) of every |-damage| without a [from] tag, attributed to the most recent
// |move| line. The crit flag of each hit comes from the |-crit| line before it.
//
// The live battle is also checked, at every move action, for being unchanged by a full fact call
// (A on a copy + B reading the live objects directly): JSON of Battle.toJSON() before and after,
// including the PRNG seed, must be identical.
//
// usage: inv08_facts.js '<json config>'
//   config: {formatid, teamsFile, nGames, seed, outFile, mismatchFile, timingStatesFile, maxTimingStates}
'use strict';

const fs = require('fs');
const {performance} = require('perf_hooks');
const {Teams, PRNG, toID} = require('pokemon-showdown');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {RandomPlayerAI} = require('pokemon-showdown/dist/sim/tools/random-player-ai');
const calc = require('@smogon/calc');
// calc.calculate(gen, ...) is a dispatcher that clones its inputs and calls the generation's
// mechanics function; Champions is gen 0. The adapter builds fresh objects for every call, so it
// calls the mechanics function directly: a clone would rebuild the species and drop the in-battle
// types set below (the calc's species overrides merge type arrays index by index).
const {calculateChampions} = require('@smogon/calc/dist/mechanics/champions');

const GEN0 = calc.Generations.get(0);

// ------------------------------------------------------------------ slots
function slotOf(p) { return p.side.id + 'abcdef'[p.position]; }
function slotMon(battle, slot) {
	const side = battle.sides[Number(slot[1]) - 1];
	return side.active['abcdef'.indexOf(slot[2])] || null;
}

// ------------------------------------------------------------------ candidate A: simulator on a copy
/** Cheap signature of the parts of a battle a damage call could change (to detect mutation). */
function sig(battle) {
	const parts = [battle.field.weather, battle.field.terrain, Object.keys(battle.field.pseudoWeather).join()];
	for (const side of battle.sides) {
		parts.push(Object.keys(side.sideConditions).join());
		for (const p of side.active) {
			if (!p) { parts.push('-'); continue; }
			parts.push(p.species.id, p.hp, p.item, p.ability, p.status, p.getTypes().join('/'),
				JSON.stringify(p.boosts), Object.keys(p.volatiles).join());
		}
	}
	return parts.join('|');
}

class SimCandidate {
	constructor(snapStr) {
		this.snapStr = snapStr;
		this.copy = null;
		this.pristine = null;
		this.copies = 0;
	}
	fresh() {
		this.copy = Battle.fromJSON(this.snapStr);
		this.copy.send = () => {};
		// The copy carries no log (it is dropped before copying); these two only edit log lines.
		this.copy.retargetLastMove = () => {};
		this.copy.attrLastMove = () => {};
		this.pristine = sig(this.copy);
		this.copies++;
		return this.copy;
	}
	get() {
		if (!this.copy) return this.fresh();
		if (sig(this.copy) !== this.pristine) return this.fresh();
		return this.copy;
	}
	/**
	 * Prepare the move on the copy the way Showdown does before damage: useMoveInner (ModifyType /
	 * ModifyMove), trySpreadMoveHit (spread flag from the real target count, PrepareHit),
	 * hitStepTryHitEvent (TryHit), spreadMoveHit's own singleEvent TryHit (Brick Break / Psychic
	 * Fangs break screens here) and its tryPrimaryHitEvent (TryPrimaryHit: Gems are used here).
	 */
	prepare(copy, att, tgt, moveId, hit) {
		let move = copy.dex.getActiveMove(moveId);
		copy.setActiveMove(move, att, tgt);
		copy.singleEvent('ModifyType', move, null, att, tgt, move, move);
		copy.singleEvent('ModifyMove', move, null, att, tgt, move, move);
		move = copy.runEvent('ModifyType', att, tgt, move, move);
		move = copy.runEvent('ModifyMove', att, tgt, move, move);
		const {targets} = att.getMoveTargets(move, tgt);
		if (targets.length > 1 && !move.smartTarget) move.spreadHit = true;
		const first = targets[0] || tgt;
		copy.singleEvent('PrepareHit', move, {}, first, att, move);
		copy.runEvent('PrepareHit', att, first, move);
		copy.runEvent('TryHit', [tgt], att, move);
		copy.singleEvent('TryHit', move, {}, tgt, att, move); // the move's own onTryHit (spreadMoveHit)
		copy.runEvent('TryPrimaryHit', tgt, att, move);
		move.hit = hit;
		// Beat Up keeps its per-hit attacker list on the move and consumes one entry per hit.
		if (move.allies) move.allies.splice(0, hit - 1);
		return move;
	}
	/**
	 * Returns {values: sorted unique damage values (capped at hpBefore), raw: same uncapped}
	 * for one (attacker slot, move, target slot, hit number, crit state).
	 */
	predict(attSlot, moveId, tgtSlot, hit, hpBefore, crit) {
		const out = new Set(), raw = new Set();
		let copy = this.get();
		let att = slotMon(copy, attSlot), tgt = slotMon(copy, tgtSlot);
		if (!att || !tgt) return {values: [], raw: [], error: 'slot empty on copy'};
		let savedHp = tgt.hp;
		tgt.hp = hpBefore;
		let move = null, afterPrep = null;
		// Some damage depends on a random chance other than the roll and the crit (Fickle Beam's
		// doubled power): both outcomes are enumerated when one is consulted.
		let chanceUsed = false;
		for (const forced of [false, true]) {
			if (forced && !chanceUsed) break;
			for (let r = 0; r < 16; r++) {
				// a fresh copy if an earlier roll changed it (a berry eaten, a Sash used)
				if (move && sig(copy) !== afterPrep) {
					tgt.hp = savedHp;
					copy = this.fresh();
					att = slotMon(copy, attSlot); tgt = slotMon(copy, tgtSlot);
					savedHp = tgt.hp; tgt.hp = hpBefore;
					move = null;
				}
				if (!move || move.allies || chanceUsed) { // Beat Up's list and random-power moves are per call
					move = this.prepare(copy, att, tgt, moveId, hit);
					afterPrep = sig(copy);
				}
				move.willCrit = crit;
				const tr = copy.trunc;
				copy.randomizer = bd => tr(tr(bd * (100 - r)) / 100);
				copy.randomChance = () => { chanceUsed = true; return forced; };
				let d = copy.actions.getDamage(att, tgt, move, true);
				delete copy.randomChance;
				if (typeof d === 'number') {
					raw.add(d);
					// as Battle.spreadDamage: clamp to >= 1 (and to an integer), 'Damage' event, clamp again
					if (d !== 0) d = copy.clampIntRange(d, 1);
					let d2 = copy.runEvent('Damage', tgt, att, move, d, true);
					if (typeof d2 === 'number') {
						if (d2 !== 0) d2 = copy.clampIntRange(d2, 1);
						out.add(Math.min(hpBefore, d2));
					}
				}
			}
		}
		tgt.hp = savedHp;
		delete copy.randomizer;
		copy.activeMove = null;
		return {values: [...out].sort((a, b) => a - b), raw: [...raw].sort((a, b) => a - b), chanceUsed};
	}
}

// ------------------------------------------------------------------ candidate B: Smogon calc adapter
const WEATHER = {
	sunnyday: 'Sun', raindance: 'Rain', sandstorm: 'Sand', snowscape: 'Snow', snow: 'Snow', hail: 'Hail',
	desolateland: 'Harsh Sunshine', primordialsea: 'Heavy Rain', deltastream: 'Strong Winds',
};
const TERRAIN = {electricterrain: 'Electric', grassyterrain: 'Grassy', mistyterrain: 'Misty', psychicterrain: 'Psychic'};
const SPECIES_FALLBACK = {aegislash: 'Aegislash-Shield'};
const adapterNotes = new Map(); // note -> count
function note(s) { adapterNotes.set(s, (adapterNotes.get(s) || 0) + 1); }

function calcSpecies(p) {
	const name = p.species.name;
	if (GEN0.species.get(toID(name))) return name;
	if (SPECIES_FALLBACK[toID(name)]) { note(`species ${name} -> ${SPECIES_FALLBACK[toID(name)]}`); return SPECIES_FALLBACK[toID(name)]; }
	const base = p.species.baseSpecies;
	note(`species ${name} -> ${base} (form not in calc data)`);
	return base;
}
function activeAbility(p) {
	if (p.ignoringAbility()) return '';
	return p.getAbility().name;
}
function hasActive(battle, abilityId, except) {
	for (const side of battle.sides) {
		for (const q of side.active) {
			if (q && q !== except && !q.fainted && q.hp && toID(activeAbility(q)) === abilityId) return true;
		}
	}
	return false;
}
function allyOf(p) {
	return p.side.active.find(q => q && q !== p && !q.fainted && q.hp) || null;
}
/**
 * The Pokemon's current types WITHOUT running Showdown's 'Type' event: Pokemon.getTypes() runs it,
 * and Roost's handler writes effectState.typeWas, i.e. reading types through Showdown's getter
 * changes the battle. Roost is the only Type handler that applies in this format (the other two
 * are Arceus / Silvally), so it is reproduced here.
 */
function readTypes(p) {
	let types = p.types.slice();
	if (p.volatiles['roost']) types = types.filter(t => t !== 'Flying');
	if (!types.length) types = ['Normal'];
	if (p.addedType) types.push(p.addedType);
	return types;
}
function toCalcMon(battle, p, curHP) {
	const ability = activeAbility(p);
	const opts = {
		level: p.level,
		gender: p.gender || 'N',
		ability: ability || undefined,
		item: p.item && !p.ignoringItem() ? battle.dex.items.get(p.item).name : undefined,
		nature: p.set.nature || 'Serious',
		evs: {...p.set.evs},
		boosts: {atk: p.boosts.atk, def: p.boosts.def, spa: p.boosts.spa, spd: p.boosts.spd, spe: p.boosts.spe},
		status: p.status || '',
		curHP,
		toxicCounter: p.status === 'tox' ? (p.statusState.stage || 0) : 0,
		alliesFainted: p.side.totalFainted,
	};
	const id = toID(ability);
	if (id === 'flashfire' && p.volatiles['flashfire']) opts.abilityOn = true;
	if (id === 'slowstart' && p.volatiles['slowstart']) opts.abilityOn = true;
	if (id === 'unburden' && p.volatiles['unburden']) opts.abilityOn = true;
	if ((id === 'protosynthesis' || id === 'quarkdrive') && p.volatiles[id]) opts.boostedStat = p.volatiles[id].bestStat;
	if ((id === 'plus' || id === 'minus')) {
		const ally = allyOf(p);
		if (ally && ['plus', 'minus'].includes(toID(activeAbility(ally)))) opts.abilityOn = true;
	}
	const mon = new calc.Pokemon(GEN0, calcSpecies(p), opts);
	// Types can change in battle (Soak, Protean, Burn Up ...): use the battle's current types.
	const types = readTypes(p);
	if (types.join('/') !== mon.types.join('/')) {
		mon.types = types.slice(0, 2);
		mon.species = {...mon.species, types: mon.types};
		note(`types overridden from battle: ${p.species.name} ${mon.types.join('/')}`);
	}
	return mon;
}
function sideFlags(battle, side, forPokemon) {
	const s = side.sideConditions;
	const ally = forPokemon ? allyOf(forPokemon) : null;
	const allyAb = ally ? toID(activeAbility(ally)) : '';
	return {
		isReflect: !!s.reflect, isLightScreen: !!s.lightscreen, isAuroraVeil: !!s.auroraveil,
		isTailwind: !!s.tailwind,
		isHelpingHand: !!(forPokemon && forPokemon.volatiles['helpinghand']),
		isCharge: !!(forPokemon && forPokemon.volatiles['charge']),
		isFriendGuard: allyAb === 'friendguard',
		isBattery: allyAb === 'battery',
		isPowerSpot: allyAb === 'powerspot',
		isSteelySpirit: allyAb === 'steelyspirit',
		isFlowerGift: allyAb === 'flowergift' && ['sunnyday', 'desolateland'].includes(battle.field.effectiveWeather()),
	};
}
function buildField(battle, att, tgt) {
	const pw = battle.field.pseudoWeather;
	return new calc.Field({
		gameType: 'Doubles',
		weather: WEATHER[battle.field.effectiveWeather()] || undefined,
		terrain: TERRAIN[battle.field.terrain] || undefined,
		isGravity: !!pw.gravity, isMagicRoom: !!pw.magicroom, isWonderRoom: !!pw.wonderroom,
		isBeadsOfRuin: hasActive(battle, 'beadsofruin', null), isSwordOfRuin: hasActive(battle, 'swordofruin', null),
		isTabletsOfRuin: hasActive(battle, 'tabletsofruin', null), isVesselOfRuin: hasActive(battle, 'vesselofruin', null),
		isFairyAura: hasActive(battle, 'fairyaura', null), isDarkAura: hasActive(battle, 'darkaura', null),
		isAuraBreak: hasActive(battle, 'aurabreak', null),
		attackerSide: sideFlags(battle, att.side, att),
		defenderSide: {...sideFlags(battle, tgt.side, null), isFriendGuard: sideFlags(battle, tgt.side, tgt).isFriendGuard},
	});
}
function liveTargetCount(battle, att, dexMove) {
	if (dexMove.target === 'allAdjacentFoes') return att.side.foe.active.filter(q => q && !q.fainted && q.hp).length;
	if (dexMove.target === 'allAdjacent') {
		return att.side.foe.active.filter(q => q && !q.fainted && q.hp).length + (allyOf(att) ? 1 : 0);
	}
	return 1;
}
function calcPredict(battle, attSlot, moveId, tgtSlot, hit, hpBefore, crit) {
	const att = slotMon(battle, attSlot), tgt = slotMon(battle, tgtSlot);
	if (!att || !tgt) return {values: [], raw: [], error: 'slot empty'};
	const dexMove = battle.dex.moves.get(moveId);
	const A = toCalcMon(battle, att, att.hp);
	const D = toCalcMon(battle, tgt, hpBefore);
	const field = buildField(battle, att, tgt);
	const opts = {isCrit: crit, ability: A.ability, item: A.item, species: A.name};
	if (dexMove.multihit) opts.hits = Math.max(hit, 1);
	if (['allAdjacent', 'allAdjacentFoes'].includes(dexMove.target) && liveTargetCount(battle, att, dexMove) < 2) {
		opts.overrides = {target: 'normal'}; // the calc applies the spread modifier by target type alone
	}
	const move = new calc.Move(GEN0, dexMove.name, opts);
	const res = calculateChampions(GEN0, A, D, move, field);
	let dmg = res.damage;
	let row;
	if (typeof dmg === 'number') row = [dmg];
	else if (Array.isArray(dmg[0])) row = dmg[Math.min(hit, dmg.length) - 1];
	else row = dmg;
	const raw = [...new Set(row)].sort((a, b) => a - b);
	const values = [...new Set(row.map(d => Math.min(hpBefore, d)))].sort((a, b) => a - b);
	return {values, raw};
}

// ------------------------------------------------------------------ random players (as in 0.5 / 0.6)
function seedFrom(prng) {
	let hex = '';
	for (let i = 0; i < 8; i++) hex += prng.random(65536).toString(16).padStart(4, '0');
	return `sodium,${hex}`;
}
function applyTrueLegality(req, battle, sideIdx) {
	if (!req.active) return req;
	const side = battle.sides[sideIdx];
	let out = req;
	req.active.forEach((a, i) => {
		const pokemon = side.active[i];
		if (!pokemon) return;
		let na = null;
		if (pokemon.trapped && !a.trapped) { na = {...a, trapped: true}; delete na.maybeTrapped; }
		if (a.moves && !a.maxMoves) {
			const truly = a.moves.map(m => {
				if (m.disabled) return true;
				const slot = pokemon.moveSlots.find(ms => ms.id === m.id);
				return !!(slot && slot.disabled);
			});
			const newly = truly.some((d, j) => d && !a.moves[j].disabled);
			if (newly && truly.some(d => !d)) {
				na = na || {...a};
				na.moves = a.moves.map((m, j) => (truly[j] && !m.disabled ? {...m, disabled: true} : m));
			}
		}
		if (na) { if (out === req) out = {...req, active: req.active.slice()}; out.active[i] = na; }
	});
	return out;
}
class CapturingRandomAI extends RandomPlayerAI {
	choose(choice) { this.captured = choice; }
	chooseTeamPreview(team) {
		const order = team.map((_, i) => i + 1);
		this.prng.shuffle(order);
		return `team ${order.join(',')}`;
	}
}
class RandomDecider {
	constructor(seed) { this.ai = new CapturingRandomAI(null, {move: 0.9, mega: 0.5, seed}); }
	decide(req, battle, sideIdx) {
		req = applyTrueLegality(req, battle, sideIdx);
		this.ai.captured = null;
		this.ai.receiveRequest(req);
		return this.ai.captured;
	}
}

// ------------------------------------------------------------------ log parsing
/** Exact-HP view of battle.log lines from index `from`: drops the public copy after each |split|. */
function exactLines(log, from) {
	const out = [];
	for (let i = from; i < log.length; i++) {
		const line = log[i];
		if (line.startsWith('|split|')) { out.push(log[i + 1]); i += 2; continue; }
		out.push(line);
	}
	return out;
}
function parseHP(s) { // "123/200 brn" | "0 fnt"
	const m = /^(\d+)(?:\/(\d+))?/.exec(s);
	return m ? {hp: Number(m[1]), maxhp: m[2] ? Number(m[2]) : null} : null;
}
function identSlot(ident) { return ident.slice(0, 3); } // "p2a: Name" -> "p2a"

module.exports = {SimCandidate, calcPredict, toCalcMon, buildField, slotMon, slotOf, readTypes, GEN0, calculateChampions};
if (require.main === module) main();

// ------------------------------------------------------------------ main
function main() {
const cfg = JSON.parse(process.argv[2]);
const teams = JSON.parse(fs.readFileSync(cfg.teamsFile, 'utf8')).teams;
const master = new PRNG(cfg.seed);
const attacks = [];
const results = [];
const stateChecks = {statusMoveActions: 0, simCalls: 0, calcCalls: 0, checked: 0, unchanged: 0, changed: 0, prngUnchanged: 0, examples: []};
const counters = {
	games: 0, turns: 0, moveActions: 0, damageLines: 0, attacks: 0, skipped: {}, crashes: 0,
	copies: 0, liveRecords: 0,
};
function skip(why) { counters.skipped[why] = (counters.skipped[why] || 0) + 1; }
const timingStates = []; // serialized battles at decision points, for the timing benchmark
const maxTiming = cfg.maxTimingStates || 400;

for (let gi = 0; gi < cfg.nGames; gi++) {
	const a = master.random(teams.length);
	let b = master.random(teams.length - 1);
	if (b >= a) b++;
	const battleSeed = seedFrom(master);
	const deciders = [new RandomDecider(seedFrom(master)), new RandomDecider(seedFrom(master))];
	const battle = new Battle({formatid: cfg.formatid, seed: battleSeed, send: () => {}});
	if (battle.format.id !== cfg.formatid) throw new Error('format mismatch');
	battle.setPlayer('p1', {name: 'Bot 1', team: teams[a]});
	battle.setPlayer('p2', {name: 'Bot 2', team: teams[b]});

	// passive recorder of what the live engine computed (diagnosis only; never used as a prediction)
	let liveRec = [];
	const origGetDamage = battle.actions.getDamage;
	battle.actions.getDamage = function (source, target, move, suppress) {
		const r = origGetDamage.call(this, source, target, move, suppress);
		if (typeof move === 'object' && move) {
			const hd = target.getMoveHitData ? target.getMoveHitData(move) : {};
			liveRec.push({src: slotOf(source), tgt: slotOf(target), move: move.id, type: move.type,
				category: move.category, spreadHit: !!move.spreadHit, hit: move.hit, crit: !!hd.crit,
				typeMod: hd.typeMod, result: r});
		}
		return r;
	};

	const origRunAction = battle.runAction;
	battle.runAction = function (action) {
		if (action.choice !== 'move' || !action.pokemon || action.pokemon.fainted) return origRunAction.call(this, action);
		counters.moveActions++;
		const snap = this.toJSON();
		const snapStr = JSON.stringify({...snap, log: []});
		const beforeStr = JSON.stringify(snap);
		const beforeSeed = this.prng.getSeed().toString();
		// ---- live-state check: a full fact call for this attacker's move against every target
		const attSlot = slotOf(action.pokemon);
		const sim = new SimCandidate(snapStr);
		const tgtSlots = [];
		for (const side of this.sides) for (const q of side.active) if (q && !q.fainted && q !== action.pokemon) tgtSlots.push(slotOf(q));
		if (action.move.category === 'Status') {
			stateChecks.statusMoveActions++; // damage facts exist only for damaging moves: no call to check
		} else {
			for (const ts of tgtSlots) {
				const t = slotMon(this, ts);
				for (const crit of [false, true]) {
					try { sim.predict(attSlot, action.move.id, ts, 1, t.hp, crit); stateChecks.simCalls++; } catch (e) { skip('state-check sim error'); }
					try { calcPredict(this, attSlot, action.move.id, ts, 1, t.hp, crit); stateChecks.calcCalls++; } catch (e) { skip('state-check calc error'); }
				}
			}
			const afterStr = JSON.stringify(this.toJSON());
			const afterSeed = this.prng.getSeed().toString();
			stateChecks.checked++;
			if (afterStr === beforeStr) stateChecks.unchanged++;
			else { stateChecks.changed++; if (stateChecks.examples.length < 5) stateChecks.examples.push({game: gi, turn: this.turn}); }
			if (afterSeed === beforeSeed) stateChecks.prngUnchanged++;
		}

		// HP of every active Pokemon at the start of the action
		const hp = {};
		for (const side of this.sides) for (const q of side.active) if (q) hp[slotOf(q)] = q.hp;
		const logStart = this.log.length;
		liveRec = [];
		const ret = origRunAction.call(this, action);
		const lines = exactLines(this.log, logStart);
		const rec = liveRec;

		// ---- attribute damage lines
		let mover = null, moveName = null, moveFrom = null;
		const crits = new Set();
		const hitCount = {};
		let anyHits = 0;
		let switched = new Set();
		const actionLines = [];
		for (const line of lines) {
			const parts = line.split('|');
			const tag = parts[1];
			actionLines.push(line);
			if (tag === 'move') {
				mover = identSlot(parts[2]); moveName = parts[3];
				moveFrom = parts.slice(5).find(x => x.startsWith('[from]')) || null;
				crits.clear();
				for (const k in hitCount) delete hitCount[k];
				anyHits = 0;
			} else if (tag === '-crit') {
				crits.add(identSlot(parts[2]));
			} else if (tag === 'switch' || tag === 'drag') { // ('replace' = Illusion ending: same Pokemon)
				const s = identSlot(parts[2]);
				switched.add(s);
				const h = parseHP(parts[4] || '');
				if (h) hp[s] = h.hp;
			} else if (tag === '-heal' || tag === '-sethp') {
				const s = identSlot(parts[2]);
				const h = parseHP(parts[3] || '');
				if (h) hp[s] = h.hp;
			} else if (tag === '-damage') {
				const s = identSlot(parts[2]);
				const h = parseHP(parts[3] || '');
				counters.damageLines++;
				const tags = parts.slice(4);
				const from = tags.find(x => x.startsWith('[from]'));
				const before = hp[s];
				if (h) hp[s] = h.hp;
				if (from) { skip('damage with [from] (not a move hit)'); continue; }
				if (!mover) { skip('damage before any |move| line'); continue; }
				if (s === mover) { skip('move damaging its own user (HP cost)'); continue; }
				if (!h || before === undefined) { skip('HP unknown'); continue; }
				if (switched.has(s) || switched.has(mover)) { skip('slot occupant changed earlier in the action'); continue; }
				const moveId = toID(moveName);
				const dexMove = this.dex.moves.get(moveId);
				const isSmart = !!dexMove.smartTarget;
				anyHits++;
				hitCount[s] = (hitCount[s] || 0) + 1;
				const hit = isSmart ? anyHits : hitCount[s];
				const crit = crits.has(s);
				crits.delete(s);
				attacks.push({
					game: gi, turn: this.turn, attSlot: mover, tgtSlot: s, move: moveId, moveFrom,
					hit, crit, hpBefore: before, hpAfter: h.hp, actual: before - h.hp, maxhp: h.maxhp,
					snapStr, lineIdx: actionLines.length - 1, actionLines, rec, actionMove: action.move.id,
					actionAttSlot: attSlot,
				});
			}
		}
		counters.copies += sim.copies;
		return ret;
	};

	let consecutiveRejects = 0;
	let decisions = 0;
	try {
		while (!battle.ended) {
			let acted = false;
			for (let s = 0; s < 2; s++) {
				const side = battle.sides[s];
				const req = side.activeRequest;
				if (!req || req.wait || side.isChoiceDone()) continue;
				if (s === 0 && req.active && !req.forceSwitch && timingStates.length < maxTiming && master.random(4) === 0) {
					timingStates.push(JSON.stringify({...battle.toJSON(), log: []}));
				}
				const choice = deciders[s].decide(req, battle, s);
				decisions++;
				if (!battle.choose(side.id, choice)) {
					if (++consecutiveRejects > 5) throw new Error('stuck: repeated rejected choices');
				} else consecutiveRejects = 0;
				acted = true;
				break;
			}
			if (!acted) throw new Error('stalled');
			if (decisions > 5000) throw new Error('hang');
		}
		counters.games++;
		counters.turns += battle.turn;
	} catch (e) {
		counters.crashes++;
		process.stderr.write(`game ${gi}: ${e.stack}\n`);
	}
	// ---- evaluate this game's attacks now (so snapshots can be dropped)
	evaluatePending();
}

function evaluatePending() {
	let cur = null, curStr = null;
	for (const at of pending()) {
		if (at.snapStr !== curStr) { curStr = at.snapStr; cur = {sim: new SimCandidate(curStr), battle: null}; }
		if (!cur.battle) { cur.battle = Battle.fromJSON(curStr); cur.battle.send = () => {}; }
		const res = {sim: {}, calc: {}};
		for (const crit of [false, true]) {
			try { res.sim[crit] = cur.sim.predict(at.attSlot, at.move, at.tgtSlot, at.hit, at.hpBefore, crit); } catch (e) { res.sim[crit] = {values: [], raw: [], error: String(e.message || e)}; }
			try { res.calc[crit] = calcPredict(cur.battle, at.attSlot, at.move, at.tgtSlot, at.hit, at.hpBefore, crit); } catch (e) { res.calc[crit] = {values: [], raw: [], error: String(e.message || e)}; }
		}
		const att = slotMon(cur.battle, at.attSlot), tgt = slotMon(cur.battle, at.tgtSlot);
		const ctx = {
			att: att && {species: att.species.name, ability: att.getAbility().name, item: att.item, boosts: att.boosts, status: att.status, types: readTypes(att), volatiles: Object.keys(att.volatiles)},
			tgt: tgt && {species: tgt.species.name, ability: tgt.getAbility().name, item: tgt.item, boosts: tgt.boosts, status: tgt.status, types: readTypes(tgt), volatiles: Object.keys(tgt.volatiles), maxhp: tgt.maxhp},
			weather: cur.battle.field.weather, terrain: cur.battle.field.terrain,
			pseudo: Object.keys(cur.battle.field.pseudoWeather),
			sideConds: cur.battle.sides.map(s => Object.keys(s.sideConditions)),
		};
		const recHit = at.rec.filter(r => r.tgt === at.tgtSlot && r.move === at.move);
		const out = {
			game: at.game, turn: at.turn, att: at.attSlot, tgt: at.tgtSlot, move: at.move, moveFrom: at.moveFrom,
			actionMove: at.actionMove, hit: at.hit, crit: at.crit, hpBefore: at.hpBefore, actual: at.actual,
			maxhp: at.maxhp,
			sim: {values: res.sim[at.crit].values, other: res.sim[!at.crit].values, raw: res.sim[at.crit].raw, error: res.sim[at.crit].error},
			calc: {values: res.calc[at.crit].values, other: res.calc[!at.crit].values, raw: res.calc[at.crit].raw, error: res.calc[at.crit].error},
			ctx, live: recHit,
		};
		out.sim.match = out.sim.values.includes(at.actual);
		out.calc.match = out.calc.values.includes(at.actual);
		out.sim.matchEitherCrit = out.sim.match || out.sim.other.includes(at.actual);
		out.calc.matchEitherCrit = out.calc.match || out.calc.other.includes(at.actual);
		if (!out.sim.match || !out.calc.match) { out.actionLines = at.actionLines; out.lineIdx = at.lineIdx; out.snap = at.snapStr; }
		counters.attacks++;
		results.push(out);
	}
	attacks.length = 0;
}
function pending() { return attacks; }

// write results
fs.writeFileSync(cfg.outFile, results.map(r => JSON.stringify(r)).join('\n') + '\n');
if (cfg.timingStatesFile) fs.writeFileSync(cfg.timingStatesFile, JSON.stringify(timingStates));
const summary = {
	cfg, counters, stateChecks,
	adapterNotes: Object.fromEntries(adapterNotes),
	sim: {compared: results.length, match: results.filter(r => r.sim.match).length, matchEitherCrit: results.filter(r => r.sim.matchEitherCrit).length},
	calc: {compared: results.length, match: results.filter(r => r.calc.match).length, matchEitherCrit: results.filter(r => r.calc.matchEitherCrit).length},
};
process.stdout.write(JSON.stringify(summary, null, 1) + '\n');
}
