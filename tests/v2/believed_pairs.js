'use strict';
// Test machinery of package W7: does a detail the viewer has not been shown reach the encoder's block?
//
//   node tests/v2/believed_pairs.js --games N --seed S [--own 1]      --own 1: the viewer is the BotPlayer with its own
//                                                                    beliefs (package W6), not believed_play.js's player
//
// Each pair is two closed games with the same battle seed and the same choices that differ in one detail of the
// opponent's sheet (item, ability, one move, spread: in turn). The viewer (p1) is a player with beliefs
// (believed_play.js). At each of its decisions up to the first view line or request that differs, the blocks must be the
// same bytes. The control gives both players the opponent's true sheet: there the blocks must differ.
// One JSON line: {kinds: {kind: pairs}, positions, guessed (positions with a guess), different, planted_different,
// examples}.

const path = require('node:path');
const {Teams} = require('pokemon-showdown');
const {RandomBot} = require('../../engine/src/bots/random');
const {factPath, loadCalc, loadEncoder} = require('../../engine/src/bot/factpath');
const {decide} = require('../../engine/src/decide');
const {Game} = require('../../engine/src/game');
const {parseArgs} = require('../../engine/src/harness/cli');
const {Rng} = require('../../engine/src/rng');
const {TeamGenerator} = require('../../engine/src/teamgen');
const {loadSource} = require('../../engine/src/teamgen/pack');
const {changeDetail} = require('../../engine/tools/positions4');
const {TINY, loadOdds, ownPlayer, player} = require('./believed_play');

const KINDS = ['item', 'ability', 'move', 'spread'];
const pack = t => (typeof t === 'string' ? t : Teams.pack(t));

function run({games, seed, own: ownBeliefs = 0}) {
	const fp = factPath();
	const common = {side: 'p1', odds: loadOdds(), calc: loadCalc('verify'), factPath: fp,
		table: fp.odds.loadTable(path.join(TINY, 'buckets.json.gz'))};
	const viewer = !ownBeliefs ? player : x => ownPlayer({...x,
		odds: require('../../engine/src/belief').loadSetOdds(path.join(TINY, 'sets.json.gz'))});
	const enc = loadEncoder();
	const rng = new Rng(seed >>> 0);
	const gens = [new TeamGenerator({seed: rng.u32()}),
		new TeamGenerator({seed: rng.u32(), source: loadSource(`pack:${path.join(TINY, 'pack.json.gz')}`)})];
	const out = {kinds: Object.fromEntries(KINDS.map(k => [k, 0])), positions: 0, guessed: 0, different: 0,
		planted_different: 0, examples: []};
	for (let k = 0; k < games; k++) {
		const kind = KINDS[k % 4];
		const own = pack(gens[(k >> 2) % 2].next().team);
		const opp = Teams.unpack(pack(gens[(k >> 2) % 2].next().team));
		const changed = changeDetail(opp, kind, rng);
		if (!changed) continue;
		out.kinds[kind]++;
		const battle = rng.u32();
		const seats = [opp, changed.team].map((t, i) => {
			const truth = pack(t);
			const game = new Game({gameId: `pair${k}${'ab'[i]}`, seed: battle, teams: {p1: own, p2: truth}});
			return {game, from: 0, view: viewer({...common, team: own}), told: player({...common, team: own, truth})};
		});
		const [A, B] = seats;
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		for (let n = 0; !A.game.ended && !B.game.ended && n < 5000; n++) {
			const side = A.game.waiting()[0];
			if (B.game.waiting()[0] !== side) break;
			let shown = null;
			if (side === 'p1') {
				shown = seats.map(s => {
					const lines = s.game.viewLines('p1', s.from).filter(l => !l.startsWith('|showteam|'));
					s.from += s.game.viewLines('p1', s.from).length;
					return {s, lines, request: s.game.requestAndLegal('p1').request,
						refused: s.game._refused ? s.game._refused.p1 : []};
				});
				const [a, b] = shown.map(x => JSON.stringify([x.lines, x.request, x.refused]));
				if (a !== b) break;
				const blocks = shown.map(({s, lines, request, refused}) => [s.view, s.told].map(p => {
					p.feed(lines);
					const d = p.decide(request, refused);
					if (d.n <= 1) return null;
					if (p === s.view && s === A) {
						out.positions++;
						if (JSON.parse(d.obs4).opp.some(m => m.belief.itemP || m.belief.abilityP || m.belief.moves.length)) out.guessed++;
					}
					return enc.encodeText(d.obs4, d.opts, d.facts, false).toString('base64');
				}));
				if (blocks[0][0] !== blocks[1][0]) {
					out.different++;
					if (out.examples.length < 5) out.examples.push({game: k, kind, n, differs: changed.differs});
				}
				if (blocks[0][1] !== blocks[1][1]) out.planted_different++;
			}
			const {choice} = decide(A.game, side, bots[side]);
			if (!B.game.choose(side, choice).ok) break;
			if (shown) for (const {s, request} of shown) for (const p of [s.view, s.told]) p.chose(choice, request);
		}
	}
	return out;
}

const a = parseArgs(process.argv.slice(2));
process.stdout.write(`${JSON.stringify(run(a))}\n`);
