'use strict';
// TEST ONLY. The team generator's verify harness (checks 4.1-4.6, 4.3a-h, 4.19 and the counts 4.27 needs), run by
// `python -m vespasian.verify phase-4` (vespasian/verify/phase4.py), one shard per process. Every check here reads
// its own oracle, independent of the generator's code where it can be: Showdown's Dex and a fresh validator, the
// stats table, Phase 3's pool mapping (engine/src/calc/teams3.js poolEntry) and the archetype file's loader.
//
//   node engine/src/harness/teamgen.js --job batch --seed S --start A --count N [--pool full | top25 | a,b,c]
//        [--progressPath P --check C --runSeed R --progressEveryS 60]
//     teams A .. A+N-1 of the generator stream with seed S (team i = teamFromSeed(derive(S, i))), so shards add
//     up to exactly the stream's first teams whatever the number of processes. Prints one JSON summary line.
//   --job repeat --seed S --count N           4.6: every team seed derive(S, i) built twice in this process; the
//                                              team's hash is returned so a second process can be compared
//   --job unmodified --seed S --start A --count N   4.3g: Mega Stone holders per team from Showdown's own generator
//   --job format                              4.1b: the generator's validator and format id; the 1.1 fixture team
//   --job frozen                              the frozen values this harness runs with (4.0a)
//
// The batch summary (all counts add across shards):
//   teams, bySource {random, archetype}, pairings {rr, mixed, aa} (teams 2k and 2k+1 paired, both in the shard)
//   valid / invalid (4.1a, 4.3c: a fresh Reg M-D validator), regmcRejected (information)
//   outsidePool (4.2, 4.3a), outsideList (4.19, the --pool list), rowMismatch
//   usage {mons, listed, notListed} (4.3b), unusual {mons, ok, bad} (4.4b), monsByPart, unusualByPart (4.4a)
//   archetype {used, exact, changed, indices} (4.3e), holders {random: {count: teams}, archetype: {...}} (4.3g)
//   speciesByPart {random: {entry: slots}, archetype: {...}} (4.3f), randomKeys [hash of teamKey] (4.5),
//   randomSpecies [[6 pool entries] per random-part team] (4.5's teammate affinity, information)
//   spreadRows {row: {draws, topText, topObserved, topWeightShare}} (information)
//   exposure {species, moves, items, abilities: {id: count}} (4.27), draws (redraw counts and reasons)
//   itemClause {randomMons, replaced, archetypeReplaced, fallbacks, bad, examples, from, to} (Reg M-D's item clause,
//     user decision 2026-12-16 "option C with the guard": every replaced item checked here against the stats table,
//     the Mega Stone rule, the user's Choice / Assault Vest rule and the earlier holder of the replaced item)

const crypto = require('node:crypto');
const path = require('node:path');
const {Dex, TeamValidator, toID} = require('pokemon-showdown');
const {FORMAT_ID, REGMC_FORMAT_ID, SHOWDOWN_COMMIT} = require('../config');
const {main} = require('./cli');
const {ProgressWriter} = require('../calc/progress');
const {poolEntry} = require('../calc/teams3');
const {loadTable} = require('../spreads');
const archetypes = require('../archetypes');
const teamgen = require('../teamgen');
const {unmodified, speciesPickPool} = require('../teamgen/random');
const {pointless} = require('../teamgen/items');

const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const FROZEN = {format_id: FORMAT_ID, showdown_commit: SHOWDOWN_COMMIT};

let T = null;
const table = () => (T || (T = loadTable()));

function poolList(spec) {
	if (!spec || spec === true || spec === 'full') return null;
	if (spec === 'top25') return table().pool.slice(0, 25);
	return String(spec).split(',').map(s => s.trim()).filter(Boolean);
}

function hash(text, n = 16) {
	return crypto.createHash('sha256').update(text).digest('hex').slice(0, n);
}

function spreadText(set) {
	const e = set.evs || {};
	return `${set.nature}:${STATS.map(s => e[s] || 0).join('/')}`;
}

/** Oracle: the row a set's usage spread must come from (Mega row for its own stone where the table has it). */
function oracleRow(set) {
	const t = table();
	const item = DEX.items.get(set.item);
	const sp = DEX.species.get(set.species);
	if (item.exists && item.megaStone && typeof item.megaStone === 'object') {
		const mega = item.megaStone[sp.name];
		if (mega && t.entries[mega]) return mega;
	}
	return poolEntry(sp.name, t);
}

const USER_RULE_ITEMS = new Set(['choicescarf', 'choiceband', 'choicespecs', 'assaultvest']);

/** Oracle for the item clause: problems with a replaced item (independent of items.js but for its guard list). */
function replacementProblems(team, i, from) {
	const set = team[i];
	const out = [];
	const to = DEX.items.get(set.item);
	if (!to.exists) out.push(`${set.item} is not an item`);
	if (to.megaStone) out.push(`${set.item} is a Mega Stone`);
	if (to.id === toID(from)) out.push('replaced by the same item');
	const row = poolEntry(set.species, table());
	const w = ((table().entries[row] || {}).items || {})[to.id];
	if (!(w > 0)) out.push(`${set.item} is not one of ${row}'s usage items`);
	if (USER_RULE_ITEMS.has(to.id) && set.moves.some(m => DEX.moves.get(m).category === 'Status')) out.push(`${set.item} with a status move`);
	if (!team.slice(0, i).some(s => toID(s.item) === toID(from))) out.push(`no earlier holder of ${from}`);
	if (team.some((s, j) => j !== i && toID(s.item) === to.id)) out.push(`${set.item} is held twice`);
	const why = pointless(to.id, set);
	if (why) out.push(`guard: ${why}`);
	return out;
}

/** Oracle for 4.4b: problems with an unusual spread (independent of the generator's spreads.js). */
function unusualProblems(set, attack) {
	const out = [];
	if (attack !== 'atk' && attack !== 'spa') return [`attacking stat ${attack}`];
	const e = set.evs || {};
	const total = STATS.reduce((a, s) => a + (e[s] || 0), 0);
	if (total !== 66) out.push(`${total} Stat Points`);
	for (const s of STATS) if ((e[s] || 0) > 32) out.push(`${e[s]} in ${s}`);
	const other = attack === 'atk' ? 'spa' : 'atk';
	if (e[other]) out.push(`${e[other]} points in ${other}, which its moves don't use`);
	if (DEX.natures.get(set.nature).minus === attack) out.push(`${set.nature} lowers ${attack}`);
	let phys = 0, spec = 0;
	for (const id of set.moves) {
		const mv = DEX.moves.get(id);
		if (!mv.exists || mv.category === 'Status' || mv.overrideOffensiveStat || mv.overrideOffensivePokemon) continue;
		if (mv.category === 'Physical') phys++; else spec++;
	}
	if (phys > spec && attack !== 'atk') out.push('moves mostly physical');
	if (spec > phys && attack !== 'spa') out.push('moves mostly special');
	return out;
}

function inc(obj, k, n = 1) {
	obj[k] = (obj[k] || 0) + n;
}

function progress(args, target) {
	if (!args.progressPath) return null;
	return new ProgressWriter(path.resolve(String(args.progressPath)), {
		check: String(args.check || 'teamgen'), runSeed: args.runSeed === undefined ? null : args.runSeed, target,
		buildHash: null, everyS: Number(args.progressEveryS || 60),
	});
}

function batch(args) {
	const seed = Number(args.seed), start = Number(args.start || 0), count = Number(args.count);
	if (!Number.isInteger(seed) || !Number.isInteger(count) || count < 1) throw new Error('batch needs --seed and --count');
	const list = poolList(args.pool);
	const gen = new teamgen.TeamGenerator({seed, pool: list});
	gen.i = start;
	const listed = new Set(gen.pool);
	const pool = new Set(table().pool);
	const fresh = new TeamValidator(FORMAT_ID);
	const regmc = new TeamValidator(REGMC_FORMAT_ID);
	const file = archetypes.load(); // checksum checked
	const r = {
		job: 'batch', frozen: FROZEN, seed, start, count, pool: list ? list : 'full', listSize: gen.pool.length,
		archetypesUsable: gen.archetypesUsable, usesArchetypes: gen.usesArchetypes,
		teams: 0, bySource: {random: 0, archetype: 0}, pairings: {rr: 0, mixed: 0, aa: 0},
		valid: 0, invalid: 0, invalidExamples: [], regmcRejected: 0, notSix: 0,
		outsidePool: 0, outsideList: 0, outsideExamples: [], rowMismatch: 0, rowExamples: [], poolMismatch: 0,
		usage: {mons: 0, listed: 0, notListed: 0, examples: []},
		unusual: {mons: 0, ok: 0, bad: 0, examples: []},
		monsByPart: {random: 0, archetype: 0}, unusualByPart: {random: 0, archetype: 0},
		archetype: {used: 0, exact: 0, changed: 0, examples: [], indices: {}},
		holders: {random: {}, archetype: {}}, holdersOverOne: 0,
		speciesByPart: {random: {}, archetype: {}}, randomKeys: [], randomSpecies: [],
		spreadRows: {}, exposure: {species: {}, moves: {}, items: {}, abilities: {}},
		draws: {teams: 0, spreadRedraws: 0, teamRedraws: 0, reasons: {}},
		itemClause: {randomMons: 0, replaced: 0, archetypeReplaced: 0, fallbacks: 0, bad: 0, examples: [], from: {}, to: {}},
		fileTeams: file.teams.length,
	};
	const w = progress(args, count);
	let prev = null;
	for (let k = 0; k < count; k++) {
		const t = gen.next();
		r.teams++;
		r.bySource[t.source]++;
		if ((start + k) % 2 === 1 && prev) {
			const a = prev.source === 'archetype', b = t.source === 'archetype';
			r.pairings[a && b ? 'aa' : a || b ? 'mixed' : 'rr']++;
		}
		prev = t;
		r.draws.teams += t.draws.teams;
		r.draws.spreadRedraws += t.draws.spreadRedraws;
		r.draws.teamRedraws += t.draws.teamRedraws;
		for (const [q, n] of Object.entries(t.draws.reasons)) inc(r.draws.reasons, q, n);
		r.itemClause.fallbacks += t.draws.itemFallbacks;
		if (t.team.length !== 6) r.notSix++;
		// 4.1a / 4.3c: an independent validator on a copy
		const problems = fresh.validateTeam(JSON.parse(JSON.stringify(t.team)));
		if (!problems || !problems.length) r.valid++;
		else {
			r.invalid++;
			if (r.invalidExamples.length < 10) r.invalidExamples.push({seed: t.seed, problems: problems.slice(0, 3)});
		}
		const mc = regmc.validateTeam(JSON.parse(JSON.stringify(t.team)));
		if (mc && mc.length) r.regmcRejected++;
		let holders = 0;
		t.team.forEach((set, i) => {
			const m = t.mons[i];
			const entry = poolEntry(set.species, table());
			if (!entry || !pool.has(entry)) {
				r.outsidePool++;
				if (r.outsideExamples.length < 10) r.outsideExamples.push({seed: t.seed, species: set.species});
			}
			if (!entry || !listed.has(entry)) r.outsideList++;
			if (m.pool !== entry) r.poolMismatch++;
			const row = oracleRow(set);
			if (m.row !== row) {
				r.rowMismatch++;
				if (r.rowExamples.length < 10) r.rowExamples.push({seed: t.seed, species: set.species, item: set.item, gen: m.row, oracle: row});
			}
			r.monsByPart[t.source]++;
			if (t.source === 'random') r.itemClause.randomMons++;
			if (m.itemFrom) {
				if (t.source === 'archetype') r.itemClause.archetypeReplaced++;
				else r.itemClause.replaced++;
				inc(r.itemClause.from, toID(m.itemFrom));
				inc(r.itemClause.to, toID(set.item));
				const bad = replacementProblems(t.team, i, m.itemFrom);
				if (bad.length) {
					r.itemClause.bad++;
					if (r.itemClause.examples.length < 10) r.itemClause.examples.push({seed: t.seed, species: set.species, from: m.itemFrom, to: set.item, problems: bad});
				}
			}
			inc(r.speciesByPart[t.source], entry || `?${set.species}`);
			const text = spreadText(set);
			if (m.spread === 'usage') {
				r.usage.mons++;
				const listedSpreads = (table().entries[row] || {}).spreads || {};
				if (Object.hasOwn(listedSpreads, text) && listedSpreads[text] > 0 && m.spreadText === text) r.usage.listed++;
				else {
					r.usage.notListed++;
					if (r.usage.examples.length < 10) r.usage.examples.push({seed: t.seed, row, text, gen: m.spreadText});
				}
				const s = r.spreadRows[row] || (r.spreadRows[row] = {draws: 0, texts: {}});
				s.draws++;
				inc(s.texts, text);
			} else {
				r.unusual.mons++;
				r.unusualByPart[t.source]++;
				const bad = unusualProblems(set, m.attack);
				if (bad.length) {
					r.unusual.bad++;
					if (r.unusual.examples.length < 10) r.unusual.examples.push({seed: t.seed, species: set.species, problems: bad});
				} else r.unusual.ok++;
			}
			if (DEX.items.get(set.item).megaStone) holders++;
			inc(r.exposure.species, toID(set.species));
			inc(r.exposure.items, toID(set.item));
			inc(r.exposure.abilities, toID(set.ability));
			for (const mv of set.moves) inc(r.exposure.moves, toID(mv));
		});
		inc(r.holders[t.source], holders);
		if (holders > 1 && t.source === 'random') r.holdersOverOne++;
		if (t.source === 'archetype') {
			r.archetype.used++;
			inc(r.archetype.indices, t.archetype);
			if (archetypes.teamKey(t.team) === archetypes.teamKey(file.teams[t.archetype].sets)) r.archetype.exact++;
			else {
				r.archetype.changed++;
				if (r.archetype.examples.length < 10) r.archetype.examples.push({seed: t.seed, archetype: t.archetype});
			}
		} else {
			r.randomKeys.push(hash(archetypes.teamKey(t.team)));
			r.randomSpecies.push(t.team.map(s => poolEntry(s.species, table())));
		}
		if (w) w.update(k + 1, {mismatches: r.invalid + r.outsidePool + r.usage.notListed + r.unusual.bad + r.archetype.changed + r.itemClause.bad});
	}
	// spread rows: only the most common text per row is kept (information: observed share vs weight share)
	for (const [row, s] of Object.entries(r.spreadRows)) {
		const spreads = (table().entries[row] || {}).spreads || {};
		const totalW = Object.values(spreads).reduce((a, b) => a + (b > 0 ? b : 0), 0);
		let top = null;
		for (const [text, wt] of Object.entries(spreads)) if (!top || wt > spreads[top]) top = text;
		r.spreadRows[row] = {draws: s.draws, topText: top, topObserved: s.texts[top] || 0,
			topWeightShare: totalW > 0 && top ? spreads[top] / totalW : null};
	}
	if (w) w.close(count, {mismatches: r.invalid + r.outsidePool + r.usage.notListed + r.unusual.bad + r.archetype.changed + r.itemClause.bad});
	return r;
}

function repeat(args) {
	const seed = Number(args.seed), count = Number(args.count);
	const r = {job: 'repeat', frozen: FROZEN, seed, count, same: 0, different: [], hashes: []};
	const w = progress(args, count);
	for (let i = 0; i < count; i++) {
		const s = teamgen.derive(seed, i);
		const a = JSON.stringify(teamgen.teamFromSeed(s));
		const b = JSON.stringify(teamgen.teamFromSeed(s));
		if (a === b) r.same++;
		else if (r.different.length < 10) r.different.push(s);
		r.hashes.push(hash(a, 32));
		if (w) w.update(i + 1, {mismatches: i + 1 - r.same});
	}
	if (w) w.close(count, {mismatches: count - r.same});
	return r;
}

function unmodifiedJob(args) {
	const seed = Number(args.seed), start = Number(args.start || 0), count = Number(args.count);
	const r = {job: 'unmodified', frozen: FROZEN, seed, start, count, holders: {}};
	const w = progress(args, count);
	for (let k = 0; k < count; k++) {
		const team = unmodified(teamgen.derive(seed, start + k)).getTeam();
		inc(r.holders, team.filter(s => DEX.items.get(s.item).megaStone).length);
		if (w) w.update(k + 1);
	}
	if (w) w.close(count);
	return r;
}

function formatJob() {
	const {regmdOnlyItems} = require('../format');
	const gen = new teamgen.TeamGenerator({seed: 1});
	const item = regmdOnlyItems().find(i => !i.megaStone);
	const mon = (species, o) => ({name: '', species, item: o.item, ability: o.ability, moves: o.moves, nature: 'Serious',
		gender: '', evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
	// the 1.1 fixture team (engine/test/format.test.js, 1.1d): the first non-Mega-Stone item M-C bans and M-D allows
	const team = item ? [
		mon('Garchomp', {item: item.name, ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
		mon('Incineroar', {item: 'Sitrus Berry', ability: 'Intimidate', moves: ['Fake Out', 'Flare Blitz', 'Protect', 'Parting Shot']}),
		mon('Sylveon', {item: 'Leftovers', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
		mon('Farigiraf', {item: 'Focus Sash', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
		mon('Kingambit', {item: 'Lum Berry', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
		mon('Whimsicott', {item: 'Mental Herb', ability: 'Prankster', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
	] : null;
	const md = team ? gen.validator.validateTeam(JSON.parse(JSON.stringify(team))) : ['no M-D-only item'];
	const mc = team ? TeamValidator.get(REGMC_FORMAT_ID).validateTeam(JSON.parse(JSON.stringify(team))) : null;
	return {job: 'format', frozen: FROZEN, generatorFormatId: gen.formatId, validatorFormatId: gen.validator.format.id,
		engineFormatId: FORMAT_ID, fixtureItem: item ? item.name : null,
		fixtureAcceptedMD: !md || md.length === 0, fixtureProblemsMD: md || [],
		fixtureRejectedMC: !!(mc && mc.length), pickList: speciesPickPool(),
		archetypeEntries: [...new Set(archetypes.load().teams.flatMap(t => t.sets.map(s => poolEntry(s.species, table()))))]};
}

const JOBS = {batch, repeat, unmodified: unmodifiedJob, format: formatJob, frozen: () => ({job: 'frozen', frozen: FROZEN})};

if (require.main === module) {
	main(args => {
		const f = JOBS[args.job];
		if (!f) throw new Error(`unknown job ${args.job} (${Object.keys(JOBS).join(', ')})`);
		return f(args);
	});
}

module.exports = {JOBS, oracleRow, unusualProblems};
