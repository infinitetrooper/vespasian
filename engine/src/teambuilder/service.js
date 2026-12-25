'use strict';
// The team builder's long-lived Node process (docs/team-builder-plan.md 3.5), driven by
// vespasian/teambuilder/nodeproc.py. One JSON request per stdin line, one JSON reply per stdout line, in order; the
// process ends when stdin closes. A reply whose header has `blocks` (a list of byte lengths) is followed at once by
// those raw bytes. A request that throws is answered with {id, error}.
//
//   {op: 'validate', id, teams: [team]}  -> {id, results: [{ok, packed, problems, outside_judge_pool}]}
//        team is the plain form of vespasian/teambuilder/team.py; packed is Teams.pack of the validator's output
//   {op: 'export', id, teams: [packed]}  -> {id, results: [Showdown export text]}
//   {op: 'preview', id, pairs: [{a, b, shuffle}], seed, sides, repeats, causes}  -> {id, n: [90, ...], blocks: [bytes, ...], not_computed}
//        the team-preview decision of packed team a (as p1) against b (as p2): two wire blocks a pair, a's view then
//        b's, made exactly as engine/src/worker.js makes them in a real evaluation game (open sheets, names never
//        hidden). shuffle: null (teams as given) or a battle seed (team and move order as that game would have
//        them); seed: the battle seed of the pairs without a shuffle (default 0). sides: whose views are wanted
//        (default both). repeats: a "team" may hold a Pokemon twice (fast.py asks about sets, not teams), so
//        each gets a name of its own. not_computed: facts per block; with causes, every value the
//        calculator left out of the block, also one part of a fact.
//        The fact calculator and the Rust encoder load at the first preview; without them the process exits with
//        code 4.
//   {op: 'import', id, texts: [text]}    -> {id, results: [{ok, packed, problems, team}]}
//        what a client makes of an export: Teams.import, the validator, and back to the plain form (check C4)

const fs = require('node:fs');
const path = require('node:path');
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

let engine = null;

function loadEngine() {
	try {
		const {FactSession} = require('../calc/session');
		const manifest = path.join(__dirname, '../../../calc/manifest.json');
		const calc = require('../calc/binding').load({mode: fs.existsSync(manifest) ? 'production' : 'verify'});
		return {encoder: require('../encoder4').load(), session: new FactSession({calc, costCounters: false}),
			Game: require('../game').Game, gameShuffle: require('../shuffle').gameShuffle, ...require('../obs4')};
	} catch (e) {
		process.stderr.write(`the fact calculator or the Rust encoder could not be loaded: ${e.message}\n`);
		process.exit(4);
	}
}

function preview({pairs, seed, sides = ['p1', 'p2'], repeats = false, causes = false}) {
	engine ||= loadEngine();
	const {encoder, session, Game, gameShuffle, Observer4, options4} = engine;
	const n = [], blocks = [], notComputed = [];
	for (const {a, b, shuffle} of pairs) {
		const teams = shuffle === null ? {p1: a, p2: b} : gameShuffle({p1: a, p2: b}, shuffle);
		const g = new Game({gameId: 'preview', seed: shuffle === null ? seed || 0 : shuffle, teams});
		session.startGame(g);
		for (const side of sides) {
			const {request, legal} = g.requestAndLegal(side);
			if (legal.kind !== 'preview') throw new Error(`a ${legal.kind} decision at team preview`);
			const facts = session.decide(g, side);
			const ob = new Observer4(side, {rules: 'open'});
			ob.update(g.viewLines(side, 0));
			const seen = ob.observe(request, {facts: null});
			if (repeats) {
				for (const team of [seen.own, seen.opp]) team.forEach((m, i) => Object.assign(m, {name: `${m.name}#${i}`, sheet: i}));
			}
			blocks.push(encoder.encodeText(JSON.stringify(seen),
				JSON.stringify(options4(legal)), facts.text, false));
			n.push(legal.actions.length);
			notComputed.push(causes ? facts.text.split('"cause":').length - 1 : facts.notComputed);
		}
		session.endGame(g);
	}
	return {n, blocks: blocks.map(b => b.length), not_computed: notComputed, bytes: Buffer.concat(blocks)};
}

const OPS = {
	preview,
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
