// Phase 0 (throwaway): random LEGAL teams for a Champions VGC format, for measurement games only.
// Not the Phase 4 team generator. Every team passes Showdown's own TeamValidator for the format.
//
// Each team: 6 distinct species, distinct items (Item Clause), random legal ability and 4 random
// legal moves, random nature, 66 Stat Points spread at random (max 32 per stat), IVs 31.
// At least one member is a Mega-capable species holding its own Mega Stone (so the mechanic can be
// exercised); every other Mega-capable member also gets its stone with probability 0.5.
'use strict';

const {Dex, TeamValidator, PRNG} = require('pokemon-showdown');

const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];

function baseSet(species, ability, moves, item) {
	return {
		name: '', species, item: item || '', ability, moves, nature: 'Hardy', gender: '',
		evs: {hp: 32, atk: 32, def: 2, spa: 0, spd: 0, spe: 0},
		ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50,
	};
}

function clone(o) { return JSON.parse(JSON.stringify(o)); }

/** Builds (once per format) the pools of legal species, abilities, moves, items and Mega Stones. */
function buildPools(formatid) {
	const v = TeamValidator.get(formatid);
	const dex = v.dex;
	const ok = set => !v.validateSet(clone(set), {});
	const species = [];
	for (const sp of dex.species.all()) {
		if (!sp.exists || sp.battleOnly || sp.isNonstandard) continue;
		if (sp.tier === 'Illegal' || sp.tier === 'Unreleased') continue;
		const pool = [...dex.species.getMovePool(sp.id)];
		const abilities = Object.values(sp.abilities).filter(Boolean);
		// find one legal move to test abilities against, and one legal ability to test moves against
		let legalMoves = null;
		const legalAbilities = [];
		for (const ab of abilities) {
			if (legalMoves === null) {
				const lm = pool.filter(m => ok(baseSet(sp.name, ab, [m])));
				if (lm.length) legalMoves = lm;
				else continue;
			}
			if (ok(baseSet(sp.name, ab, [legalMoves[0]]))) legalAbilities.push(ab);
		}
		if (!legalMoves || !legalAbilities.length) continue;
		species.push({name: sp.name, id: sp.id, abilities: legalAbilities, moves: legalMoves});
	}
	// items: test on a species that can hold anything
	const probe = species[0];
	const items = [];
	const megaStones = {}; // species name -> [stone names]
	for (const it of dex.items.all()) {
		if (!it.exists || it.isNonstandard) continue;
		if (it.megaStone) {
			for (const holder of Object.keys(it.megaStone)) {
				const s = species.find(x => x.name === holder);
				if (!s) continue;
				if (ok(baseSet(s.name, s.abilities[0], [s.moves[0]], it.name))) {
					(megaStones[s.name] ||= []).push(it.name);
				}
			}
			continue;
		}
		if (ok(baseSet(probe.name, probe.abilities[0], [probe.moves[0]], it.name))) items.push(it.name);
	}
	return {formatid, dex, validator: v, species, items, megaStones};
}

function randomSP(prng) {
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	let left = 66;
	while (left > 0) {
		const s = STATS[prng.random(6)];
		if (evs[s] < 32) { evs[s]++; left--; }
	}
	return evs;
}

function sampleK(prng, arr, k) {
	const a = arr.slice();
	prng.shuffle(a);
	return a.slice(0, k);
}

/** One random legal team. Returns {team, attempts}. Throws if no valid team after maxAttempts. */
function randomTeam(pools, prng, maxAttempts = 200) {
	const {dex, validator, species, items, megaStones} = pools;
	const natures = dex.natures.all().map(n => n.name);
	const megaCapable = species.filter(s => megaStones[s.name]);
	for (let attempt = 1; attempt <= maxAttempts; attempt++) {
		const first = prng.sample(megaCapable);
		const chosen = [first];
		const usedBase = new Set([dex.species.get(first.name).num]);
		while (chosen.length < 6) {
			const s = prng.sample(species);
			const num = dex.species.get(s.name).num;
			if (usedBase.has(num)) continue;
			usedBase.add(num);
			chosen.push(s);
		}
		const usedItems = new Set();
		const team = chosen.map((s, i) => {
			let item;
			if (megaStones[s.name] && (i === 0 || prng.random() < 0.5)) {
				item = prng.sample(megaStones[s.name]);
				if (usedItems.has(item)) item = undefined;
			}
			while (!item) {
				const cand = prng.sample(items);
				if (!usedItems.has(cand)) item = cand;
			}
			usedItems.add(item);
			return {
				name: '', species: s.name, item, ability: prng.sample(s.abilities),
				moves: sampleK(prng, s.moves, Math.min(4, s.moves.length)).map(m => dex.moves.get(m).name),
				nature: prng.sample(natures), gender: '', evs: randomSP(prng),
				ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50,
			};
		});
		const copy = clone(team);
		const problems = validator.validateTeam(copy);
		if (!problems) return {team: copy, attempts: attempt};
	}
	throw new Error(`no valid team after ${maxAttempts} attempts`);
}

module.exports = {buildPools, randomTeam, STATS, PRNG, Dex};
