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

// ---------------------------------------------------------------------------------------------------------------
// Reg M-D's item clause in the random part: user decision 2026-12-16, "Yes, option C with the guard"
// (docs/verification/phase-4-QUESTION.md, answered). Showdown's random-doubles builder ignores the item clause. The
// team is kept; the second (and any later) holder of a repeated item gets another item, drawn by usage weight from
// that Pokémon's own items in the pinned stats table (its pool entry's row): never an item already on the team,
// never a Mega Stone, never an item the set makes pointless (the guard: no Choice item or Assault Vest on a set with a
// status move or Protect, and the same logic for other items, engine/src/teamgen/items.js). If no item survives, the
// team is dropped and drawn again (counted). Moves, abilities and species stay as written. Archetype teams untouched.
//
// Contract: require('../src/teamgen/items'):
//   pointless(item, set) -> a reason string when the set makes the item pointless, else null
//   candidates(set) -> [{id, name, weight}] the set's usage items (pool row, weight > 0, existing, not Mega Stones)
//   applyItemClause(sets, rng) -> {ok: true, sets, replaced: [{index, from, to}]} | {ok: false, index, from}
//   mons[i].itemFrom: the builder's item when replaced, else null; t.draws.itemReplaced, t.draws.itemFallbacks

const SEED_ITEMS = 4301; // fixed test seed (read by verify's 4.0b register of fast-test seeds)
const STATUS_RULE = ['choicescarf', 'choiceband', 'choicespecs', 'assaultvest'];
function hasStatusMove(set) {
	return set.moves.some(m => DEX.moves.get(m).category === 'Status');
}
function usageItems(species) {
	const {poolEntry} = require('../src/calc/teams3');
	return (table().entries[poolEntry(species, table())] || {}).items || {};
}

test('item clause guard: items the set makes pointless are refused, useful ones allowed', () => {
	const {pointless} = require('../src/teamgen/items');
	const set = (species, ability, moves) => ({species, ability, moves});
	const chomp = set('Garchomp', 'Rough Skin', ['Earthquake', 'Dragon Claw', 'Rock Slide', 'Protect']);
	const chompAtk = set('Garchomp', 'Rough Skin', ['Earthquake', 'Dragon Claw', 'Rock Slide', 'Fire Fang']);
	// the user's rule: no Choice item or Assault Vest with a status move or Protect
	assert.ok(pointless('Choice Scarf', chomp));
	assert.ok(pointless('choicescarf', set('Whimsicott', 'Prankster', ['Tailwind', 'Moonblast', 'Energy Ball', 'Encore'])));
	assert.equal(pointless('Choice Scarf', chompAtk), null);
	assert.ok(pointless('Assault Vest', chomp));
	assert.equal(pointless('Assault Vest', chompAtk), null);
	// Choice Band needs a physical move, Choice Specs a special one
	assert.ok(pointless('Choice Specs', chompAtk));
	assert.equal(pointless('Choice Band', chompAtk), null);
	// type boosters and gems need a damaging move of their type (after -ate abilities)
	assert.ok(pointless('Charcoal', chompAtk) === null); // Fire Fang
	assert.ok(pointless('Charcoal', chomp));
	assert.ok(pointless('Mystic Water', chomp));
	assert.equal(pointless('Soft Sand', chomp), null);
	const sylveon = set('Sylveon', 'Pixilate', ['Hyper Voice', 'Protect', 'Quick Attack', 'Calm Mind']);
	assert.equal(pointless('Fairy Feather', sylveon), null);
	assert.ok(pointless('Silk Scarf', sylveon));
	assert.ok(pointless('Normal Gem', sylveon));
	// screens, sound, charge moves, weather and terrain setters, item users, Air Balloon on a Flying type
	assert.ok(pointless('Light Clay', chomp));
	assert.equal(pointless('Light Clay', set('Grimmsnarl', 'Prankster', ['Reflect', 'Light Screen', 'Spirit Break', 'Thunder Wave'])), null);
	assert.ok(pointless('Throat Spray', chomp));
	assert.equal(pointless('Throat Spray', sylveon), null);
	assert.ok(pointless('Power Herb', chomp));
	assert.equal(pointless('Power Herb', set('Venusaur', 'Chlorophyll', ['Solar Beam', 'Sludge Bomb', 'Protect', 'Sleep Powder'])), null);
	assert.ok(pointless('Damp Rock', chomp));
	assert.equal(pointless('Damp Rock', set('Pelipper', 'Drizzle', ['Hurricane', 'Weather Ball', 'Protect', 'Tailwind'])), null);
	assert.equal(pointless('Heat Rock', set('Charizard', 'Blaze', ['Sunny Day', 'Heat Wave', 'Protect', 'Air Slash'])), null);
	assert.ok(pointless('Terrain Extender', chomp));
	assert.equal(pointless('Terrain Extender', set('Indeedee-F', 'Psychic Surge', ['Follow Me', 'Psychic', 'Protect', 'Trick Room'])), null);
	assert.ok(pointless('Leek', chomp));
	assert.equal(pointless('Leek', set("Sirfetch'd", 'Scrappy', ['Close Combat', 'Brave Bird', 'Protect', 'Knock Off'])), null);
	assert.ok(pointless('Air Balloon', set('Corviknight', 'Pressure', ['Brave Bird', 'Iron Head', 'Tailwind', 'Protect'])));
	assert.equal(pointless('Air Balloon', chomp), null);
	assert.ok(pointless('Binding Band', chomp));
	assert.ok(pointless('Big Root', chomp));
	assert.equal(pointless('Big Root', set('Venusaur', 'Chlorophyll', ['Giga Drain', 'Sludge Bomb', 'Protect', 'Sleep Powder'])), null);
	assert.ok(pointless('Life Orb', set('Whimsicott', 'Prankster', ['Tailwind', 'Encore', 'Helping Hand', 'Protect'])));
	// items with no set-level condition stay allowed
	for (const it of ['Sitrus Berry', 'Leftovers', 'Focus Sash', 'Life Orb', 'Rocky Helmet', 'Mental Herb', 'Psychic Seed']) {
		assert.equal(pointless(it, chomp), null, it);
	}
});

test('item clause: the second holder of a repeated item gets another of its usage items; nothing else changes', () => {
	const {applyItemClause, pointless} = require('../src/teamgen/items');
	const {makeGenerator} = require('../src/teamgen/random');
	const {Rng} = require('../src/rng');
	const g = makeGenerator(SEED_ITEMS);
	let clashing = 0, replaced = 0, failed = 0;
	for (let k = 0; k < 300; k++) {
		const raw = g.getTeam();
		const before = JSON.parse(JSON.stringify(raw));
		const ids = raw.map(s => toID(s.item));
		if (new Set(ids).size === 6) continue;
		clashing++;
		const r = applyItemClause(raw, new Rng(k));
		assert.deepEqual(raw, before, 'applyItemClause must not change its input');
		if (!r.ok) {
			failed++;
			// fallback only when the clashing Pokémon truly has no usable usage item
			const firstAt = ids.indexOf(ids[r.index]);
			assert.ok(firstAt < r.index, 'a fallback names a later holder');
			continue;
		}
		const after = r.sets.map(s => toID(s.item));
		assert.equal(new Set(after).size, 6, `items still repeat: ${after}`);
		const originals = new Set(ids);
		r.sets.forEach((s, i) => {
			assert.equal(s.species, before[i].species);
			assert.equal(s.ability, before[i].ability);
			assert.deepEqual(s.moves, before[i].moves);
			const rep = r.replaced.find(x => x.index === i);
			if (!rep) {
				assert.equal(s.item, before[i].item, `${s.species}: item changed without being listed`);
				return;
			}
			replaced++;
			assert.equal(rep.from, before[i].item);
			assert.equal(rep.to, s.item);
			assert.ok(ids.indexOf(toID(rep.from)) < i, `${s.species}: replaced but it was the first holder of ${rep.from}`);
			const to = DEX.items.get(s.item);
			assert.ok(to.exists && !to.megaStone, `${s.item} is not a usable non-Mega item`);
			assert.ok(!originals.has(to.id), `${s.item} was already on the team`);
			assert.ok(usageItems(s.species)[to.id] > 0, `${s.item} is not one of ${s.species}'s usage items`);
			assert.equal(pointless(to.id, s), null);
			if (STATUS_RULE.includes(to.id)) assert.ok(!hasStatusMove(s), `${s.species}: ${s.item} with a status move`);
		});
		// first holders keep their items
		const seen = new Set();
		r.sets.forEach((s, i) => {
			if (!seen.has(ids[i])) assert.equal(s.item, before[i].item);
			seen.add(ids[i]);
		});
	}
	assert.ok(clashing > 100, `only ${clashing} clashing raw teams`);
	assert.ok(replaced > clashing, `${replaced} replacements over ${clashing} teams`);
	assert.ok(failed < clashing * 0.2, `${failed} fallbacks of ${clashing}`);
});

test('item clause: no usable usage item left means the team is dropped (fallback), never a made-up item', () => {
	const {applyItemClause} = require('../src/teamgen/items');
	const {Rng} = require('../src/rng');
	// Mawile's usage row holds only its Mega Stone, so a non-Mega Mawile that repeats an item has nothing to take
	const team = [
		{species: 'Garchomp', item: 'Life Orb', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Rock Slide', 'Protect']},
		{species: 'Mawile', item: 'Life Orb', ability: 'Intimidate', moves: ['Play Rough', 'Iron Head', 'Sucker Punch', 'Protect']},
		{species: 'Incineroar', item: 'Sitrus Berry', ability: 'Intimidate', moves: ['Fake Out', 'Flare Blitz', 'Protect', 'Parting Shot']},
		{species: 'Sylveon', item: 'Leftovers', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']},
		{species: 'Farigiraf', item: 'Focus Sash', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']},
		{species: 'Kingambit', item: 'Lum Berry', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']},
	];
	const r = applyItemClause(team, new Rng(1));
	assert.equal(r.ok, false);
	assert.equal(r.index, 1);
	assert.equal(r.from, 'Life Orb');
	// with no clash nothing changes
	const fine = applyItemClause(team.map((s, i) => (i === 1 ? {...s, item: 'Mawilite'} : s)), new Rng(1));
	assert.equal(fine.ok, true);
	assert.deepEqual(fine.replaced, []);
});

test('item clause in generated teams: replacements recorded, archetype teams untouched, about one draw per team', () => {
	const {teams, gen} = batch();
	let randomTeams = 0, randomDraws = 0, rep = 0, mons = 0;
	for (const t of teams) {
		assert.equal(new Set(t.team.map(s => toID(s.item))).size, 6, `team seed ${t.seed}: repeated item`);
		t.mons.forEach((m, i) => {
			assert.ok(Object.hasOwn(m, 'itemFrom'), 'mons carry itemFrom');
			if (t.source === 'archetype') {
				assert.equal(m.itemFrom, null);
				return;
			}
			mons++;
			if (m.itemFrom === null) return;
			rep++;
			const set = t.team[i];
			const to = DEX.items.get(set.item);
			assert.notEqual(toID(m.itemFrom), to.id);
			assert.ok(!to.megaStone);
			assert.ok(usageItems(set.species)[to.id] > 0, `${set.species}: ${set.item} not a usage item`);
			if (STATUS_RULE.includes(to.id)) assert.ok(!hasStatusMove(set));
			// the item it replaced is still held by an earlier teammate (it was the later holder)
			assert.ok(t.team.slice(0, i).some(s => toID(s.item) === toID(m.itemFrom)), `${set.species}: from ${m.itemFrom}`);
		});
		if (t.source === 'random') {
			randomTeams++;
			randomDraws += t.draws.teams;
			assert.ok(Number.isInteger(t.draws.itemReplaced) && Number.isInteger(t.draws.itemFallbacks));
		}
	}
	assert.ok(rep > 0 && rep < mons * 0.5, `${rep} replaced of ${mons}`);
	assert.ok(randomDraws / randomTeams < 1.5, `${randomDraws / randomTeams} draws per random-part team`);
	assert.ok(Number.isInteger(gen.stats.itemReplaced) && Number.isInteger(gen.stats.itemFallbacks));
});
