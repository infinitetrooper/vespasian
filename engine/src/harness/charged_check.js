'use strict';
// TEST ONLY. The focused re-check, at volume, of the second calculator bug (user decision 2026-12-22, docs/decisions.md
// "Four approvals after the overnight run"): Fly, Dig, Dive, Bounce and Phantom Force hit on their second turn with the
// user no longer semi-invulnerable, so Electric Terrain boosts the move when Electrify turned it Electric. Electrify
// lasts one turn, so it must reach the user while it is semi-invulnerable: that needs No Guard.
//
//   node engine/src/harness/charged_check.js --arm legal|given --hits N --seed S [--each N] [--out file] [--plant 829]
//   run({arm, hits, each?, seed, maxGames?, plant?}) -> {games, boosted: {hits, crits, outside, byMove, ...}, other: {...}, ...}
// Whole real Showdown games, both players' team leading a two-turn user and Heliolisk (Electrify, Electric Terrain):
//   arm 'legal'   legal Reg M-D teams: Golurk (Fly, Dig, Phantom Force), Machamp, Lycanroc-Midnight and Mega Raichu Y (Dig),
//                 all with their own No Guard
//   arm 'given'   no legal No Guard Pokemon learns Dive or Bounce, so after validation a legal Dive / Bounce user's
//                 ability is replaced by No Guard; everything else is as in the legal arm. Gyarados is not grounded:
//                 its hits must not have the boost
// At the start of every action with one of the five moves the calculator answers from the true spreads; the HP the hit
// took must be one of its values (electroshot_check.js ShotWatcher). Groups: `boosted`, the fixed case (second turn,
// Electrified, Electric Terrain, a grounded user); `other`, every other hit. Phase 3's narrowing watcher runs beside
// it: the true spread must never be ruled out.
//   hits: how many `boosted` hits are needed; each: how many of them for each of the arm's moves
//   --plant: the control. The planted-errors addon with that error on (829: the user still semi-invulnerable) must be caught.

const {Game} = require('../game');
const {Rng} = require('../rng');
const {decide} = require('../decide');
const {RandomBot} = require('../bots/random');
const {FORMAT_ID} = require('../config');
const {TeamValidator} = require('pokemon-showdown');
const {validateTeam} = require('../teams');
const {TeamGenerator} = require('../teamgen');
const odds = require('../calc/odds');
const {Tally} = require('./calc_narrow');
const {ShotWatcher, loadCalc, problems, randomItem} = require('./electroshot_check');

const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const TWO_TURN = ['fly', 'dig', 'dive', 'bounce', 'phantomforce'];
const ARMS = {
	legal: {moves: ['fly', 'dig', 'phantomforce'], users: [
		{species: 'Golurk', ability: 'No Guard', moves: ['Fly', 'Dig', 'Phantom Force', 'Protect']},
		{species: 'Golurk', ability: 'No Guard', moves: ['Fly', 'Phantom Force', 'Protect', 'Ice Punch']},
		{species: 'Machamp', ability: 'No Guard', moves: ['Dig', 'Protect', 'Close Combat', 'Rock Slide']},
		{species: 'Lycanroc-Midnight', ability: 'No Guard', moves: ['Dig', 'Protect', 'Crunch', 'Stone Edge']},
		{species: 'Raichu', ability: 'Static', item: 'Raichunite Y', moves: ['Dig', 'Protect', 'Thunderbolt', 'Fake Out']},
	]},
	given: {moves: ['dive', 'bounce'], users: [
		{species: 'Milotic', ability: 'Marvel Scale', moves: ['Dive', 'Protect', 'Ice Beam', 'Recover']},
		{species: 'Swampert', ability: 'Torrent', moves: ['Dive', 'Protect', 'Earthquake', 'Ice Punch']},
		{species: 'Azumarill', ability: 'Thick Fat', moves: ['Dive', 'Bounce', 'Protect', 'Play Rough']},
		{species: 'Tsareena', ability: 'Leaf Guard', moves: ['Bounce', 'Protect', 'Power Whip', 'Play Rough']},
		{species: 'Lopunny', ability: 'Limber', moves: ['Bounce', 'Protect', 'Fake Out', 'Close Combat']},
		{species: 'Gyarados', ability: 'Intimidate', moves: ['Dive', 'Bounce', 'Protect', 'Waterfall']},
	]},
};
const ITEMS = ['Leftovers', 'Life Orb', 'Magnet', 'Expert Belt', 'Sitrus Berry', 'Focus Sash', 'Muscle Band', ''];
const pick = (rng, xs) => xs[rng.int(xs.length)];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

class ChargedTeams {
	constructor({seed, arm}) {
		this.arm = arm;
		this.rng = new Rng(seed);
		this.gen = new TeamGenerator({seed: this.rng.u32()});
		this.table = odds.loadTable();
		this.validator = TeamValidator.get(FORMAT_ID);
		this.rejected = 0;
	}

	/** Stat Points and nature: from the usage table where the species has a row, else 66 points at random. */
	_spread(species) {
		const row = odds.rowOf(toID(species), this.table);
		if (row) {
			const [nature, sp] = pick(this.rng, pick(this.rng, this.table.rows[row]).members).split(':');
			const v = sp.split('/').map(Number);
			return {nature, evs: Object.fromEntries(STATS.map((s, i) => [s, v[i]]))};
		}
		const evs = Object.fromEntries(STATS.map(s => [s, 0]));
		for (let left = 66; left > 0; left--) evs[pick(this.rng, STATS.filter(s => evs[s] < 32))]++;
		return {nature: pick(this.rng, ['Adamant', 'Jolly', 'Brave', 'Careful', 'Impish', 'Serious']), evs};
	}

	_set(species, ability, item, moves) {
		return {name: species, species, ability, item, moves, ...this._spread(species), gender: '', level: 50,
			ivs: Object.fromEntries(STATS.map(s => [s, 31]))};
	}

	next() {
		for (let i = 0; i < 1000; i++) {
			const user = pick(this.rng, ARMS[this.arm].users);
			const others = this.gen.next().team.filter(s => ![user.species, 'Heliolisk'].includes(s.species) && !randomItem(s)).slice(0, 4);
			const used = new Set(others.map(s => s.item));
			const item = () => {
				const it = pick(this.rng, ITEMS.filter(x => !x || !used.has(x)));
				used.add(it);
				return it;
			};
			const {team, problems} = validateTeam([
				this._set(user.species, user.ability, user.item || item(), user.moves),
				this._set('Heliolisk', pick(this.rng, ['Dry Skin', 'Sand Veil', 'Solar Power']), item(),
					['Electrify', 'Electric Terrain', 'Protect', 'Thunderbolt']), ...others], this.validator);
			if (team) {
				if (this.arm === 'given') team[0].ability = 'No Guard';
				return team;
			}
			this.rejected++;
			this.problem = problems[0];
		}
		throw new Error(`charged_check: no legal team in 1000 draws (${this.problem})`);
	}
}

const isCharged = p => !!p && !p.fainted && TWO_TURN.some(id => p.volatiles[id]);

/** Leads the user and Heliolisk; Electrifies a Pokemon that is between its two turns, sets Electric Terrain (not always),
 * uses the two-turn moves on the foes; otherwise at random. A test bot: it reads the battle itself. */
function chargedBot(game, side, seed) {
	const bot = new RandomBot({seed});
	const rng = new Rng(seed ^ 0x5a5a5a5a);
	const me = game.battle.sides.find(s => s.id === side), foe = game.battle.sides.find(s => s.id !== side);
	const at = loc => (loc > 0 ? foe : me).active[Math.abs(loc) - 1];
	return {
		decide(input) {
			const ex = new Set(input.exclude || []);
			const terrain = rng.float() < 0.7;
			const score = a => {
				if (a.lead) return a.lead.includes(1) && a.lead.includes(2) ? 1 : 0;
				let v = 0;
				for (const s of a.slots || []) {
					if (s.type === 'switch') v -= 2;
					if (s.type !== 'move') continue;
					if (s.mega) v += 1;
					if (TWO_TURN.includes(s.id) && !(s.target < 0)) v += 2;
					if (s.id === 'electrify') v += isCharged(at(s.target)) ? 4 : -1;
					if (s.id === 'electricterrain') v += terrain && game.battle.field.terrain !== 'electricterrain' ? 3 : -1;
				}
				return v;
			};
			const open = input.legal.actions.filter(a => !ex.has(a.choice)).map(a => [score(a), a]);
			const best = Math.max(...open.map(x => x[0]));
			return bot.decide({...input, legal: {...input.legal, actions: open.filter(x => x[0] === best).map(x => x[1])}});
		},
	};
}

class ChargedWatcher extends ShotWatcher {
	constructor(game, o) {
		super(game, {...o, moves: new Set(TWO_TURN), groupOf: (pend, fired) => (!fired && pend.boosted ? 'boosted' : 'other')});
	}

	before(action) {
		const pend = super.before(action);
		const p = action.pokemon;
		if (pend.shots) {
			pend.boosted = !!p.volatiles[pend.move] && !!p.volatiles.electrify && p.isGrounded() === true &&
				this.battle.field.terrain === 'electricterrain';
			if (p.volatiles[pend.move] && p.volatiles.electrify && !pend.boosted) this.out.electrifiedNoBoost++;
		}
		return pend;
	}
}

function run({arm = 'legal', hits = 2000, each = 0, seed, maxGames = 20000, plant = 0} = {}) {
	if (!ARMS[arm]) throw new Error(`charged_check: unknown arm ${arm}`);
	if (!Number.isFinite(seed)) throw new Error('charged_check: a numeric seed is required');
	const calc = loadCalc(plant);
	const table = odds.loadTable();
	odds.attach(calc, table);
	const rng = new Rng(seed);
	const teams = new ChargedTeams({seed: rng.u32(), arm});
	const tally = new Tally();
	const group = () => ({hits: 0, crits: 0, outside: 0, stages: {}, byMove: {}, flagCleared: 0, notComputed: {}});
	const out = {boosted: group(), other: group(), electrifiedNoBoost: 0, firstActionNoDamage: 0, secondTurnNoDamage: 0, notUsed: 0, examples: []};
	const enough = () => out.boosted.hits >= hits && ARMS[arm].moves.every(m => (out.boosted.byMove[m] || 0) >= each);
	let games = 0;
	while (!enough() && games < maxGames) {
		const g = new Game({gameId: `cc-${arm}-${seed}-${games}`, seed: rng.u32(), teams: {p1: teams.next(), p2: teams.next()}});
		const bots = {p1: chargedBot(g, 'p1', rng.u32()), p2: chargedBot(g, 'p2', rng.u32())};
		new ChargedWatcher(g, {calc, table, checks: false, refCheck: false, tally, record: null, out}); // eslint-disable-line no-new
		while (!g.ended) {
			for (const side of g.waiting()) {
				decide(g, side, bots[side]);
				if (g.ended) break;
			}
		}
		games++;
	}
	const narrowing = {observations: tally.observations, hits: tally.hits, truthChecked: tally.truthChecked,
		truthRuledOut: tally.truthRuledOut, illusionHits: tally.illusionHits, errors: tally.errors, errorExamples: tally.errorExamples};
	const why = problems([out.boosted, out.other], tally, `charged-${arm}`);
	if (!enough()) why.push(`${out.boosted.hits} boosted hits ${JSON.stringify(out.boosted.byMove)}, ${hits} needed and ${each} of each move`);
	return {check: 'charged', arm, seed, games, needed: hits, neededEach: each, moves: ARMS[arm].moves, plant, build: calc.buildHash(),
		...out, teamsRejected: teams.rejected, narrowing, examplesNarrowing: tally.examples,
		problems: why, passed: !why.length};
}

module.exports = {run, ARMS, TWO_TURN, ChargedTeams};

if (require.main === module) {
	const {parseArgs} = require('./cli');
	const a = parseArgs(process.argv.slice(2));
	const r = run({arm: a.arm, hits: a.hits, each: a.each, seed: a.seed, plant: a.plant || 0});
	const text = `${JSON.stringify(r, null, 1)}\n`;
	if (a.out) require('node:fs').writeFileSync(a.out, text);
	process.stdout.write(text);
	process.exitCode = r.passed ? 0 : 1;
}
