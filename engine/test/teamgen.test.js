'use strict';
// Phase 4 team generator [C15, C17] (checks 4.1-4.6, 4.3a-h, 4.4a-b, 4.19), fast form: small counts on fixed seeds.
// Written before the code (loop step 3). The formal counts (100,000 teams, 10,000 unmodified-generator teams,
// 10,000 teams per reduced list, 1,000 seeds) are run by `python -m vespasian.verify phase-4`; share bands (70/30,
// 10%) are checked here only against a sanity band of about 5 standard errors (decisions.md, "Phase 4 fast tests
// and share bands"); every 100% rule is checked in full.
//
// Contract (docs/verification/phase-4.md, "Code layout", engine/src/teamgen/):
//   const {TeamGenerator, teamFromSeed, RANDOM_SHARE, UNUSUAL_SHARE, UNUSUAL_POINTS} = require('../src/teamgen');
//   const gen = new TeamGenerator({seed, pool = null});
//   gen.next() -> {team: [6 validated sets], source: 'random' | 'archetype', archetype: 0-99 | null, seed,
//                  mons: [{species, pool, row, spread: 'usage' | 'unusual', spreadText, attack}]}
//   gen.validator (TeamValidator for gen.formatId), gen.formatId, gen.archetypesUsable, gen.usesArchetypes, gen.stats
//   teamFromSeed(seed, opts) -> the same object for one team (pure in the seed)
//   require('../src/teamgen/random'): speciesPickPool() -> the pool entries the species pick draws from (once each);
//     unmodified(seed) -> Showdown's generator as it is (for 4.3g's rule)
// Oracles here are independent of the generator: the stats table, Showdown's Dex and validator, Phase 3's poolEntry
// (engine/src/calc/teams3.js) and the archetype file's loader (engine/src/archetypes.js).

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex, TeamValidator, toID} = require('pokemon-showdown');
const {FORMAT, mon, validated} = require('./helpers/showdown');

const DEX = Dex.mod('champions');
const N_TEAMS = 400;
const SEED = 4101;

let tableCache = null;
function table() {
	if (!tableCache) tableCache = require('../src/spreads').loadTable();
	return tableCache;
}

let batchCache = null;
function batch() {
	if (!batchCache) {
		const {TeamGenerator} = require('../src/teamgen');
		const gen = new TeamGenerator({seed: SEED});
		const teams = [];
		for (let i = 0; i < N_TEAMS; i++) teams.push(gen.next());
		batchCache = {gen, teams};
	}
	return batchCache;
}

/** Spread of a validated set as the stats table writes it: 'Nature:hp/atk/def/spa/spd/spe'. */
function spreadText(set) {
	const e = set.evs || {};
	return `${set.nature}:${['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(s => e[s] || 0).join('/')}`;
}

/** Oracle: the stats-table row a set's spread must come from (its Mega row if it holds its stone and the row exists). */
function oracleRow(set) {
	const {poolEntry} = require('../src/calc/teams3');
	const t = table();
	const item = DEX.items.get(set.item);
	const sp = DEX.species.get(set.species);
	if (item.exists && item.megaStone && typeof item.megaStone === 'object') {
		const mega = item.megaStone[sp.name];
		if (mega && t.entries[mega]) return mega;
	}
	return poolEntry(sp.name, t);
}

function sanity(share, expected, n) {
	const se = Math.sqrt(expected * (1 - expected) / n);
	return Math.abs(share - expected) <= 5 * se;
}

test('4.1b: constants and the validator are the decided ones (format id equals the engine\'s)', () => {
	const tg = require('../src/teamgen');
	assert.equal(tg.RANDOM_SHARE, 0.7);
	assert.equal(tg.UNUSUAL_SHARE, 0.1);
	assert.equal(tg.UNUSUAL_POINTS, 66);
	const {FORMAT_ID} = require('../src/config');
	const gen = new tg.TeamGenerator({seed: 1});
	assert.equal(gen.formatId, FORMAT_ID);
	assert.equal(FORMAT_ID, FORMAT);
	assert.equal(gen.validator.format.id, FORMAT_ID);
});

test('4.1b: the 1.1 fixture team holding an item banned only in Reg M-C is accepted by the generator\'s validator', () => {
	const {regmdOnlyItems} = require('../src/format');
	const item = regmdOnlyItems().find(i => !i.megaStone);
	assert.ok(item, 'need a non-Mega-Stone M-D-only item');
	const team = [
		mon('Garchomp', {item: item.name, ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
		mon('Incineroar', {item: 'Sitrus Berry', ability: 'Intimidate', moves: ['Fake Out', 'Flare Blitz', 'Protect', 'Parting Shot']}),
		mon('Sylveon', {item: 'Leftovers', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
		mon('Farigiraf', {item: 'Focus Sash', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
		mon('Kingambit', {item: 'Lum Berry', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
		mon('Whimsicott', {item: 'Mental Herb', ability: 'Prankster', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
	];
	validated(team, FORMAT); // the helper's own check
	const {TeamGenerator} = require('../src/teamgen');
	const gen = new TeamGenerator({seed: 2});
	const problems = gen.validator.validateTeam(JSON.parse(JSON.stringify(team)));
	assert.ok(!problems || problems.length === 0, `generator's validator rejected the M-D fixture: ${problems}`);
});

test('4.1a / 4.3c: every generated team passes Showdown\'s Reg M-D validator (re-validated independently)', () => {
	const {teams} = batch();
	const v = TeamValidator.get(FORMAT);
	assert.equal(teams.length, N_TEAMS);
	for (const t of teams) {
		assert.equal(t.team.length, 6);
		const problems = v.validateTeam(JSON.parse(JSON.stringify(t.team)));
		assert.ok(!problems || problems.length === 0, `team seed ${t.seed}: ${problems}`);
	}
});

test('4.2 / 4.3a: 0 Pokémon outside the frozen pool list', () => {
	const {poolEntry} = require('../src/calc/teams3');
	const pool = new Set(table().pool);
	assert.equal(pool.size, 100);
	for (const t of batch().teams) {
		for (let i = 0; i < 6; i++) {
			const entry = poolEntry(t.team[i].species, table());
			assert.ok(entry && pool.has(entry), `${t.team[i].species} (team seed ${t.seed}) is outside the pool`);
			assert.equal(t.mons[i].pool, entry);
		}
	}
});

test('4.3b: every non-unusual spread is a listed spread of its row (Mega row for a stone holder where it exists)', () => {
	let megaRows = 0;
	for (const t of batch().teams) {
		t.team.forEach((set, i) => {
			const m = t.mons[i];
			const row = oracleRow(set);
			assert.equal(m.row, row, `${set.species} @ ${set.item}: row`);
			if (row !== m.pool) megaRows++;
			if (m.spread !== 'usage') return;
			const text = spreadText(set);
			const listed = (table().entries[row] || {}).spreads || {};
			assert.ok(Object.hasOwn(listed, text) && listed[text] > 0, `${set.species}: ${text} is not a listed spread of ${row}`);
			assert.equal(m.spreadText, text);
		});
	}
	assert.ok(megaRows > 0, 'no Mega Stone holder drew from a Mega row in the sample');
});

test('4.3d (sanity band; the formal ± 1 point runs at 100,000): the 70/30 split per team', () => {
	const {teams} = batch();
	const random = teams.filter(t => t.source === 'random').length;
	const arche = teams.filter(t => t.source === 'archetype').length;
	assert.equal(random + arche, teams.length);
	assert.ok(sanity(random / teams.length, 0.7, teams.length), `random share ${random / teams.length}`);
	for (const t of teams) {
		if (t.source === 'archetype') assert.ok(Number.isInteger(t.archetype) && t.archetype >= 0 && t.archetype < 100);
		else assert.equal(t.archetype, null);
	}
});

test('4.3e: archetype teams carry exactly the file\'s species, items, abilities and moves; only spreads differ', () => {
	const arch = require('../src/archetypes');
	const file = arch.load();
	assert.equal(file.teams.length, 100);
	let used = 0;
	for (const t of batch().teams) {
		if (t.source !== 'archetype') continue;
		used++;
		const written = file.teams[t.archetype].sets;
		assert.equal(arch.teamKey(t.team), arch.teamKey(written), `archetype ${t.archetype} changed`);
	}
	assert.ok(used > 0, 'no archetype team in the sample');
});

test('4.3f: the species pick draws each of the 100 pool entries exactly once (equally likely)', () => {
	const {speciesPickPool} = require('../src/teamgen/random');
	const pick = speciesPickPool();
	assert.equal(pick.length, 100);
	assert.deepEqual([...pick].sort(), [...table().pool].sort());
});

test('4.3g: random-part teams hold at most one Mega Stone; the unmodified generator is available for the rule', () => {
	const {unmodified} = require('../src/teamgen/random');
	for (const t of batch().teams) {
		if (t.source !== 'random') continue;
		const holders = t.team.filter(s => DEX.items.get(s.item).megaStone).length;
		assert.ok(holders <= 1, `team seed ${t.seed} holds ${holders} Mega Stones`);
	}
	const g = unmodified(7);
	const team = g.getTeam();
	assert.equal(team.length, 6);
});

test('4.3h: every pool species can appear in at least one part (random-doubles set or an archetype team)', () => {
	const {speciesPickPool} = require('../src/teamgen/random');
	const arch = require('../src/archetypes').load();
	const {poolEntry} = require('../src/calc/teams3');
	const can = new Set(speciesPickPool());
	for (const team of arch.teams) for (const s of team.sets) can.add(poolEntry(s.species, table()));
	const missing = table().pool.filter(p => !can.has(p));
	assert.deepEqual(missing, [], `STOP AND ASK: pool species that can appear in neither part: ${missing}`);
});

test('4.4b: every unusual spread has 66 Stat Points in the allowed stats and a nature that spares the attacking stat', () => {
	let unusual = 0;
	for (const t of batch().teams) {
		t.team.forEach((set, i) => {
			const m = t.mons[i];
			if (m.spread !== 'unusual') return;
			unusual++;
			assert.ok(m.attack === 'atk' || m.attack === 'spa');
			const other = m.attack === 'atk' ? 'spa' : 'atk';
			const e = set.evs;
			const total = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'].reduce((a, s) => a + (e[s] || 0), 0);
			assert.equal(total, 66, `${set.species}: ${total} Stat Points`);
			assert.equal(e[other] || 0, 0, `${set.species}: points in ${other}, which its moves don't use`);
			for (const s of ['hp', 'atk', 'def', 'spa', 'spd', 'spe']) assert.ok((e[s] || 0) <= 32);
			assert.notEqual(DEX.natures.get(set.nature).minus, m.attack, `${set.species}: ${set.nature} lowers ${m.attack}`);
			// the attacking stat follows the moves when they decide it (Body Press and Foul Play not counted)
			let phys = 0, spec = 0;
			for (const id of set.moves) {
				const mv = DEX.moves.get(id);
				if (!mv.exists || mv.category === 'Status' || mv.overrideOffensiveStat || mv.overrideOffensivePokemon) continue;
				if (mv.category === 'Physical') phys++; else spec++;
			}
			if (phys > spec) assert.equal(m.attack, 'atk');
			if (spec > phys) assert.equal(m.attack, 'spa');
		});
	}
	assert.ok(unusual > 0);
});

test('4.4a (sanity band; the formal ± 1 point runs at 100,000): unusual share in each part', () => {
	for (const part of ['random', 'archetype']) {
		const mons = batch().teams.filter(t => t.source === part).flatMap(t => t.mons);
		const u = mons.filter(m => m.spread === 'unusual').length;
		assert.ok(mons.length > 0);
		assert.ok(sanity(u / mons.length, 0.1, mons.length), `${part}: unusual share ${u / mons.length} over ${mons.length}`);
	}
});

test('4.5: ≥ 99% of random-part teams are distinct by their sets', () => {
	const {teamKey} = require('../src/archetypes');
	const random = batch().teams.filter(t => t.source === 'random');
	const keys = new Set(random.map(t => teamKey(t.team)));
	assert.ok(keys.size / random.length >= 0.99, `${keys.size} distinct of ${random.length}`);
});

test('4.6: same seed, same team (single teams and generator streams)', () => {
	const {teamFromSeed, TeamGenerator} = require('../src/teamgen');
	for (let s = 0; s < 50; s++) {
		const seed = 460000 + s;
		assert.deepEqual(teamFromSeed(seed), teamFromSeed(seed), `seed ${seed}`);
	}
	const a = new TeamGenerator({seed: 4602});
	const b = new TeamGenerator({seed: 4602});
	for (let i = 0; i < 20; i++) assert.deepEqual(a.next(), b.next());
	const c = new TeamGenerator({seed: 4603});
	assert.notDeepEqual(new TeamGenerator({seed: 4602}).next().team, c.next().team);
});

test('4.19: reduced-pool mode keeps to the list and uses only archetype teams that fit (fewer than 10 → random only)', () => {
	const {TeamGenerator} = require('../src/teamgen');
	const arch = require('../src/archetypes').load();
	const {poolEntry} = require('../src/calc/teams3');
	const fitCount = list => {
		const set = new Set(list);
		return arch.teams.filter(t => t.sets.every(s => set.has(poolEntry(s.species, table())))).length;
	};
	const top25 = table().pool.slice(0, 25);
	const gen = new TeamGenerator({seed: 4190, pool: top25});
	assert.equal(gen.archetypesUsable, fitCount(top25));
	assert.equal(gen.usesArchetypes, fitCount(top25) >= 10);
	const listed = new Set(top25);
	for (let i = 0; i < 150; i++) {
		const t = gen.next();
		if (!gen.usesArchetypes) assert.equal(t.source, 'random');
		for (const s of t.team) assert.ok(listed.has(poolEntry(s.species, table())), `${s.species} outside the reduced list`);
		if (t.source === 'archetype') {
			assert.ok(arch.teams[t.archetype].sets.every(s => listed.has(poolEntry(s.species, table()))));
		}
	}
	const full = new TeamGenerator({seed: 4191, pool: table().pool.slice()});
	assert.equal(full.archetypesUsable, 100);
	assert.equal(full.usesArchetypes, true);
	assert.throws(() => new TeamGenerator({seed: 4192, pool: ['Pikachu']}), /pool/);
});
