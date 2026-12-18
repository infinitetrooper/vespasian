'use strict';
// Writes the Phase 8 team fixtures (docs/verification/phase-8.md, check 8.3; test machinery, run once by hand):
//   node engine/test/fixtures/bot-teams/make.js
// legal.json    10 teams from the Phase 4 generator (seed 81201's stream), each accepted by the Reg M-D validator
// illegal.json  10 teams, each one generator team with one rule broken; `message` = the validator's first problem
// offpool.json  5 legal teams with entries outside the pool or rarely / never seen in training; `entries` = exactly
//               what the warning must list (species outside the frozen pool, and any species, move, item or ability
//               the exposure table marks never or rare), in team order
// common.json   1 all-pool team with no never or rare entry (the "no warning" case)
// Every team is stored packed (Showdown's Teams.pack) with a short name.

const fs = require('node:fs');
const path = require('node:path');
const {Teams, Dex, TeamValidator} = require('pokemon-showdown');
const tg = require('../../../src/teamgen');
const exposure = require('../../../src/exposure');

const OUT = __dirname;
const FORMAT = 'gen9championsvgc2026regmd';
const SEED = 81201;
const validator = TeamValidator.get(FORMAT);
const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const pool = new Set(tg.context(null).list.map(toID));
const table = exposure.load();

const clone = team => JSON.parse(JSON.stringify(team));
const problems = team => validator.validateTeam(clone(team)) || null;
const pack = team => Teams.pack(team);

function teams(n, start = 0) {
	const out = [];
	for (let i = start; out.length < n; i++) out.push(tg.teamFromSeed(tg.derive(SEED, i)).team);
	return out;
}

// what the warning lists for a team: species outside the pool, then any never or rare entry (team order)
function flagged(team) {
	const out = [];
	const add = (name) => { if (!out.includes(name)) out.push(name); };
	const look = (cat, name) => {
		const e = table.categories[cat][toID(name)] || table.categories[cat][name];
		return e && (e.never || e.rare);
	};
	for (const s of team) {
		if (!pool.has(toID(s.species)) || look('species', s.species)) add(DEX.species.get(s.species).name);
		if (s.item && look('items', s.item)) add(DEX.items.get(s.item).name);
		if (look('abilities', s.ability)) add(DEX.abilities.get(s.ability).name);
		for (const m of s.moves) if (look('moves', m)) add(DEX.moves.get(m).name);
	}
	return out;
}

function main() {
	const base = teams(40);
	const legal = base.slice(0, 10).map((t, i) => {
		if (problems(t)) throw new Error(`generator team ${i} rejected`);
		return {name: `legal-${i + 1}`, team: pack(t)};
	});

	const breakers = [
		['duplicate-species', t => { t[1] = {...clone(t[0]), item: t[1].item}; }],
		['duplicate-item', t => { t[1].item = t[0].item; }],
		['unlearnable-move', t => { t[0].moves[0] = 'V-create'; }],
		['too-many-stat-points', t => { t[0].evs = {hp: 32, atk: 32, def: 32, spa: 0, spd: 0, spe: 0}; }],
		['stat-points-over-32', t => { t[0].evs = {hp: 40, atk: 0, def: 0, spa: 0, spd: 0, spe: 0}; }],
		['wrong-ability', t => { t[0].ability = 'Wonder Guard'; }],
		['seven-pokemon', t => { t.push({...clone(t[5]), species: 'Pikachu', name: 'Pikachu', item: '', ability: 'Static', moves: ['thunderbolt']}); }],
		['three-pokemon', t => { t.splice(3); }],
		['duplicate-move', t => { t[0].moves[1] = t[0].moves[0]; }],
		['species-not-in-format', t => { t[0] = {...t[0], species: 'Koraidon', name: 'Koraidon', ability: 'Orichalcum Pulse', item: '', moves: ['collisioncourse']}; }],
	];
	const illegal = breakers.map(([name, f], i) => {
		const t = clone(base[10 + i]);
		f(t);
		const p = problems(t);
		if (!p) throw new Error(`illegal fixture ${name} was accepted`);
		return {name, team: pack(t), message: p[0]};
	});

	// off-pool / rare: swap entries into otherwise legal teams, keep only legal results
	const offPoolSpecies = DEX.species.all().filter(s => !s.isNonstandard && !pool.has(toID(s.name)) && !s.battleOnly
		&& !s.isMega && s.num > 0).map(s => s.name);
	const offpool = [];
	let k = 0;
	for (const t0 of base.slice(20)) {
		if (offpool.length === 5) break;
		for (; k < offPoolSpecies.length && offpool.length < 5; k++) {
			const t = clone(t0);
			const sp = DEX.species.get(offPoolSpecies[k]);
			t[2] = {...t[2], species: sp.name, name: sp.name, ability: sp.abilities['0'], moves: ['protect']};
			if (problems(t)) continue;
			const entries = flagged(t);
			if (!entries.length) continue;
			offpool.push({name: `offpool-${offpool.length + 1}`, team: pack(t), entries});
			k++;
			break;
		}
	}
	if (offpool.length !== 5) throw new Error(`only ${offpool.length} off-pool teams`);

	const common = base.slice(30).find(t => flagged(t).length === 0);
	if (!common) throw new Error('no common team');

	const w = (f, v) => fs.writeFileSync(path.join(OUT, f), JSON.stringify(v, null, 1) + '\n');
	w('legal.json', legal);
	w('illegal.json', illegal);
	w('offpool.json', offpool);
	w('common.json', {name: 'common', team: pack(common)});
	console.log(JSON.stringify({legal: legal.length, illegal: illegal.map(x => [x.name, x.message]),
		offpool: offpool.map(x => x.entries)}, null, 1));
}

main();
