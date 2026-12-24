'use strict';
// Does the closed path's narrowing ever rule out the truth? (docs/v2-plan.md, package W6)
//
// await run({games, seed, pack}) -> {games, observations, judged, wrongBelief, illusion, noBucket, alreadyOut, ruledOut, examples, seconds}
//
// Both seats of each game (two train teams of the pack, whose own spreads are in the bucket table; random legal choices) are
// played through the closed path. Beside each stands the same player with open sheets, fed the same lines, whose calculator
// input holds the true item and ability at the start of every action. At each observation of the closed player's narrowing:
//   wrongBelief   an opponent on the field was believed to have another item or ability than it had
//   illusion      the opponent still has an Illusion user: the Pokemon seen may be another
//   alreadyOut    the true spread's bucket was out before (by an observation of an earlier wrong belief)
//   judged        all the others: `ruledOut` counts those that rule the true spread's bucket out. It must be 0
// CLI: node engine/src/harness/closed_narrow.js --games 500 --seed 1

const {Game} = require('../game');
const {Rng} = require('../rng');
const {setup, Seat, breathe, packTeams, FILES} = require('./closed_play');
const {main} = require('./cli');

const DETAILS = ['sheetSpecies', 'sheetItem', 'item', 'sheetAbility', 'ability', 'baseAbility'];
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const foeOf = side => (side === 'p1' ? 'p2' : 'p1');
const spreadOf = set => `${set.nature}:${STATS.map(s => set.evs[s] || 0).join('/')}`;

function watch(out, seat, open, game, table, at) {
	const {bot, side} = seat, foe = foeOf(side), n = bot.narrowing;
	const truth = game.battle[foe].team;
	const mine = [], theirs = []; // the inputs at each action's start, of the closed player and of the open one
	const collect = (player, list) => {
		const before = player.state.onMoveAction;
		player.state.onMoveAction = ev => { list.push(ev.input); before(ev); };
	};
	collect(bot, mine);
	collect(open.bot, theirs);
	const inputAt = pend => theirs[mine.indexOf(pend.input)];
	const judge = (pend, k, observe) => {
		const set = n.narrowing.sets.get(k);
		out.observations++;
		const bucket = table.rows[set.row].findIndex(b => b.members.includes(spreadOf(truth[k])));
		const before = set.remaining.slice();
		observe();
		if (game.battle[foe].pokemon.some(p => !p.fainted && p.baseAbility === 'illusion')) return void out.illusion++;
		const believed = n._known(pend).input.sides[foe], real = inputAt(pend).sides[foe];
		const right = believed.active.every(a => a === null || DETAILS.every(d => believed.mons[a][d] === real.mons[a][d]));
		if (!right) return void out.wrongBelief++;
		if (bucket < 0) return void out.noBucket++;
		if (!before.includes(bucket)) return void out.alreadyOut++;
		out.judged++;
		if (!n.narrowing.sets.get(k).remaining.includes(bucket)) {
			out.ruledOut++;
			if (out.examples.length < 5) out.examples.push({...at, side, turn: game.battle.turn, species: truth[k].species, move: pend.move});
		}
	};
	// ProtocolNarrowing's two observations
	let now = null;
	const hits = n._hitObservation.bind(n), orders = n._orderObservation.bind(n);
	n._hitObservation = (pend, tSlot, observation) => { now = pend; hits(pend, tSlot, observation); };
	n._orderObservation = o => { now = o.first; orders(o); };
	for (const name of ['observeHit', 'observeOrder']) {
		const real = n.narrowing[name].bind(n.narrowing);
		n.narrowing[name] = o => {
			const input = o.input;
			const k = name === 'observeOrder' ? o.hiddenIndex : hiddenOf(input, foe, o.request);
			const s = n.narrowing.sets.get(k);
			if (!s || !s.row) return real(o);
			let r;
			judge(now, k, () => { r = real(o); });
			return r;
		};
	}
}

function hiddenOf(input, foe, request) {
	const slot = request.attacker.startsWith(foe) ? request.attacker : request.target;
	return input.sides[foe].active['ab'.indexOf(slot[2])];
}

async function run({games, seed, pack = FILES.pack} = {}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`closed_narrow: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('closed_narrow: a numeric seed is required');
	const t0 = Date.now();
	const kit = setup(), teams = packTeams(pack), rng = new Rng(seed);
	const out = {games: 0, observations: 0, judged: 0, wrongBelief: 0, illusion: 0, noBucket: 0, alreadyOut: 0, ruledOut: 0,
		narrowingErrors: 0, examples: []};
	for (let g = 0; g < games; g++) {
		const game = new Game({gameId: `narrow-${g}`, seed: rng.u32(), teams: {p1: teams[rng.int(teams.length)], p2: teams[rng.int(teams.length)]}});
		const seats = {}, opens = {};
		for (const s of ['p1', 'p2']) {
			seats[s] = new Seat(kit, game, s);
			opens[s] = new Seat(kit, game, s, {rules: 'open'});
			watch(out, seats[s], opens[s], game, kit.table, {game: g});
		}
		for (let steps = 0; !game.ended && steps < 5000; steps++) {
			const side = game.waiting()[0];
			opens[side].look(); // first: the closed player's observations look its inputs up
			const d = seats[side].look();
			const choice = d.legal[rng.int(d.legal.length)];
			opens[side].bot.chose(choice, opens[side].request);
			seats[side].choose(choice);
		}
		for (const s of ['p1', 'p2']) out.narrowingErrors += seats[s].bot.stats.narrowingErrors;
		out.games++;
		await breathe();
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run};

if (require.main === module) main(a => run({games: a.games || 500, seed: a.seed === undefined ? 1 : a.seed}));
