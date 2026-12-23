'use strict';
// The team builder's long-lived Node process (docs/team-builder-plan.md 3.5), driven by
// vespasian/teambuilder/nodeproc.py. One JSON request per stdin line, one JSON reply per stdout line, in order; the
// process ends when stdin closes. A reply whose header has `blocks` (a list of byte lengths) is followed at once by
// those raw bytes. A request that throws is answered with {id, error}.
//
//   {op: 'validate', id, teams: [team]}  -> {id, results: [{ok, packed, problems, outside_judge_pool}]}
//        team is the plain form of vespasian/teambuilder/team.py; packed is Teams.pack of the validator's output
//   {op: 'export', id, teams: [packed]}  -> {id, results: [Showdown export text]}
//   {op: 'import', id, texts: [text]}    -> {id, results: [{ok, packed, problems, team}]}
//        what a client makes of an export: Teams.import, the validator, and back to the plain form (check C4)

const readline = require('node:readline');
const {Dex, Teams} = require('pokemon-showdown');
const {FORMAT_ID} = require('../config');
const {validateTeam} = require('../teams');
const {poolEntry} = require('../teamgen/spreads');

const DEX = Dex.forFormat(FORMAT_ID);
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const LEVEL = 50;

/** The plain team as Showdown sets. */
function toSets(team) {
	return team.mons.map(m => {
		const species = DEX.species.get(m.species);
		return {
			name: species.baseSpecies, species: species.name, item: DEX.items.get(m.item).name,
			ability: DEX.abilities.get(m.ability).name, moves: m.moves.map(x => DEX.moves.get(x).name),
			nature: DEX.natures.get(m.nature).name, evs: Object.fromEntries(STATS.map((s, i) => [s, m.sp[i]])),
			ivs: Object.fromEntries(STATS.map(s => [s, 31])), level: LEVEL,
		};
	});
}

/** Showdown sets as the plain team, in canonical order. */
function toPlain(sets) {
	const mons = sets.map(s => ({
		species: DEX.species.get(s.species || s.name).id, item: DEX.items.get(s.item).id,
		ability: DEX.abilities.get(s.ability).id, moves: s.moves.map(m => DEX.moves.get(m).id).sort(),
		nature: DEX.natures.get(s.nature).id, sp: STATS.map(k => s.evs[k] || 0),
	}));
	return {mons: mons.sort((a, b) => (a.species < b.species ? -1 : 1))};
}

function check(sets) {
	const r = validateTeam(sets);
	return {ok: r.ok, packed: r.ok ? Teams.pack(r.team) : null, problems: r.problems || []};
}

const OPS = {
	validate: ({teams}) => ({results: teams.map(t => ({
		...check(toSets(t)), outside_judge_pool: t.mons.filter(m => poolEntry(m.species) === null).length,
	}))}),
	export: ({teams}) => ({results: teams.map(packed => Teams.export(Teams.unpack(packed)))}),
	import: ({texts}) => ({results: texts.map(text => {
		const sets = Teams.import(text);
		return {...check(sets), team: toPlain(sets)};
	})}),
};

/** The reply to one request; `bytes`, if any, is written after the header. */
function handle(request) {
	const op = OPS[request.op];
	if (!op) throw new Error(`unknown op ${request.op}`);
	return {id: request.id, ...op(request)};
}

function main() {
	readline.createInterface({input: process.stdin}).on('line', line => {
		const request = JSON.parse(line);
		let reply;
		try {
			reply = handle(request);
		} catch (e) {
			reply = {id: request.id, error: String(e.stack || e)};
		}
		const {bytes, ...header} = reply;
		process.stdout.write(JSON.stringify(header) + '\n');
		if (bytes) process.stdout.write(bytes);
	});
}

if (require.main === module) main();

module.exports = {handle, toSets, toPlain};
