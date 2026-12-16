'use strict';
// Check 4.26a (verify phase-4): over N game seeds (derived from --seed), the per-game shuffle (engine/src/shuffle.js,
// the one the worker uses) gives every one of the 720 team orders and, for every Pokémon with 4 moves, all 24 move
// orders. The team is the first team of the Phase 4 generator stream with --seed whose six sets all have 4 moves.
//   node engine/tools/shuffle_check.js --seed S --games N   -> one JSON line
//     {games, teamOrders, moveOrders: [per Pokémon], team: [species], permutationsOk, sameSeedSame}

const {Teams} = require('pokemon-showdown');
const {gameShuffle} = require('../src/shuffle');
const {TeamGenerator, derive} = require('../src/teamgen');
const {parseArgs} = require('../src/harness/cli');

function run({seed, games}) {
	const gen = new TeamGenerator({seed});
	let team = null;
	for (let i = 0; i < 1000 && !team; i++) {
		const t = gen.next().team;
		if (t.length === 6 && t.every(s => s.moves.length === 4)) team = t;
	}
	if (!team) throw new Error('no generator team with six 4-move sets in 1,000 draws');
	const packed = Teams.pack(team);
	const names = team.map(s => s.species);
	const key = s => [s.species, s.item, s.ability, [...s.moves].sort().join(',')].join('/');
	const base = Teams.unpack(packed).map(key).sort().join('\n');
	const teamOrders = new Set();
	const moveOrders = team.map(() => new Set());
	let permutationsOk = true, sameSeedSame = true;
	for (let i = 0; i < games; i++) {
		const s = derive(seed, i);
		const a = gameShuffle({p1: packed, p2: packed}, s);
		if (i < 100 && JSON.stringify(a) !== JSON.stringify(gameShuffle({p1: packed, p2: packed}, s))) sameSeedSame = false;
		const out = Teams.unpack(a.p1);
		if (out.map(key).sort().join('\n') !== base) permutationsOk = false;
		teamOrders.add(out.map(x => x.species).join('|'));
		for (const x of out) moveOrders[names.indexOf(x.species)].add(x.moves.join('|'));
	}
	return {games, team: names, teamOrders: teamOrders.size, moveOrders: moveOrders.map(m => m.size), permutationsOk,
		sameSeedSame};
}

if (require.main === module) {
	try {
		const a = parseArgs(process.argv.slice(2));
		if (!Number.isInteger(a.seed) || !Number.isInteger(a.games)) throw new Error('usage: shuffle_check.js --seed S --games N');
		process.stdout.write(JSON.stringify(run(a)) + '\n');
	} catch (e) {
		process.stderr.write(`${e.stack || e.message}\n`);
		process.exit(1);
	}
}

module.exports = {run};
