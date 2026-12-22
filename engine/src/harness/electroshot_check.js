'use strict';
// TEST ONLY. The focused re-check of the Electro Shot fix at volume (user decision 2026-12-22, docs/decisions.md:
// Electro Shot against real Showdown battles instead of a Phase 3 re-run). Whole games between legal Reg M-D teams
// that all lead Pelipper (Drizzle) and Archaludon (Electro Shot, a usage-table spread); the other four come from the
// Phase 4 generator, and the bots use Electro Shot whenever it is legal, else play at random.
//
//   node engine/src/harness/electroshot_check.js --hits N --seed S [--out file] [--plant 824]
//   run({hits, seed, maxGames?, plant?}) -> {games, fired: {hits, crits, outside, ...}, charged: {...}, ...}
//   --plant: the control. The planted-errors addon with that error on (824: the raise before the hit missing) must be
//   caught, so the run must not pass.
// At the start of every Electro Shot action the calculator answers for each possible target from the true spreads.
// After it, the HP the move took from the Pokemon it hit must be one of the calculator's values after the damage step
// (the critical list for a critical hit). `fired`: hits in the move's first action (rain); `charged`: second-turn
// hits. A hit into a Substitute, a miss, Protect and the like take no HP and are no observation.
// Phase 3's own narrowing watcher (calc_narrow.js) runs beside it: the true spread must never be ruled out.

const {TeamValidator} = require('pokemon-showdown');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {decide} = require('../decide');
const {RandomBot} = require('../bots/random');
const {viewLines} = require('../view');
const {FORMAT_ID} = require('../config');
const {validateTeam} = require('../teams');
const {TeamGenerator} = require('../teamgen');
const {slotOf} = require('../reference/damage');
const odds = require('../calc/odds');
const {Watcher, Tally} = require('./calc_narrow');
const MARKS = require('./focused_marks.json');

const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const ARCH_ITEMS = ['Leftovers', 'Life Orb', 'Magnet', 'Choice Scarf', 'Chople Berry', 'Expert Belt', 'Sitrus Berry', ''];
const PELI_ITEMS = ['Focus Sash', 'Damp Rock', 'Sitrus Berry', 'Mystic Water', ''];
const ARCH_MOVES = ['Protect', 'Dragon Pulse', 'Flash Cannon', 'Snarl', 'Draco Meteor'];
const PELI_MOVES = ['Hurricane', 'Weather Ball', 'Tailwind', 'Wide Guard', 'Protect', 'Helping Hand'];

const pick = (rng, xs) => xs[rng.int(xs.length)];
function some(rng, xs, n) {
	const left = xs.slice(), out = [];
	while (out.length < n) out.push(left.splice(rng.int(left.length), 1)[0]);
	return out;
}

/** Focus Band: the calculator gives no value for a hit into its holder (Showdown draws whether it survives), so no team here holds one. */
const randomItem = s => s.item === 'Focus Band';

class RainTeams {
	constructor({seed}) {
		this.rng = new Rng(seed);
		this.gen = new TeamGenerator({seed: this.rng.u32()});
		this.table = odds.loadTable();
		this.validator = TeamValidator.get(FORMAT_ID);
		this.rejected = 0;
	}

	_set(species, ability, item, moves) {
		const row = odds.rowOf(species.toLowerCase(), this.table);
		const [nature, sp] = pick(this.rng, pick(this.rng, this.table.rows[row]).members).split(':');
		const v = sp.split('/').map(Number);
		return {name: species, species, ability, item, moves, nature, gender: '', level: 50,
			evs: Object.fromEntries(STATS.map((s, i) => [s, v[i]])), ivs: Object.fromEntries(STATS.map(s => [s, 31]))};
	}

	next() {
		for (let i = 0; i < 1000; i++) {
			const others = this.gen.next().team.filter(s => !['Archaludon', 'Pelipper'].includes(s.species) && !randomItem(s)).slice(0, 4);
			const used = new Set(others.map(s => s.item));
			const item = list => {
				const it = pick(this.rng, list.filter(x => !x || !used.has(x)));
				used.add(it);
				return it;
			};
			const ability = pick(this.rng, ['Stamina', 'Stamina', 'Sturdy', 'Stalwart']);
			const {team, problems} = validateTeam([
				this._set('Archaludon', ability, item(ARCH_ITEMS), ['Electro Shot', ...some(this.rng, ARCH_MOVES, 3)]),
				this._set('Pelipper', 'Drizzle', item(PELI_ITEMS), some(this.rng, PELI_MOVES, 4)), ...others], this.validator);
			if (team) return team;
			this.rejected++;
			this.problem = problems[0];
		}
		throw new Error(`electroshot_check: no legal team in 1000 draws (${this.problem})`);
	}
}

/** The random bot, choosing among the options that lead Archaludon and Pelipper, or use Electro Shot, when there are any. */
function rainBot(seed) {
	const bot = new RandomBot({seed});
	return {
		decide(input) {
			const ex = new Set(input.exclude || []);
			const keep = input.legal.actions.filter(a => !ex.has(a.choice) && (a.lead ? a.lead.includes(1) && a.lead.includes(2) :
				(a.slots || []).some(s => s.type === 'move' && s.id === 'electroshot' && s.target !== -1 && s.target !== -2)));
			return bot.decide(keep.length ? {...input, legal: {...input.legal, actions: keep}} : input);
		},
	};
}

/** Compares every hit of the watched moves (default Electro Shot) with the calculator's answer from the action's start.
 * o.groupOf(pend, fired): the result group a hit is counted in (charged_check.js has its own). */
class ShotWatcher extends Watcher {
	constructor(game, o) {
		super(game, o);
		this.out = o.out;
		this.moves = o.moves || new Set(['electroshot']);
		this.groupOf = o.groupOf || ((pend, fired) => (fired ? 'fired' : 'charged'));
	}

	before(action) {
		const pend = super.before(action);
		if (!this.moves.has(action.move.id)) return pend;
		pend.moveName = action.move.name;
		const input = this.game.factInput(pend.aSlot.slice(0, 2), {trueSpreads: true});
		pend.stage = action.pokemon.boosts.spa;
		pend.shots = new Map();
		const disguise = this.battle.sides.some(s => s.active.some(p => p && p.illusion));
		for (const side of this.battle.sides) {
			for (const p of side.active) {
				if (!p || p.fainted || p === action.pokemon) continue;
				const q = {attacker: pend.aSlot, target: slotOf(p), move: pend.move, hit: 1};
				let answer = this.calc.damage(input, q);
				if (answer.notComputed && /Illusion/.test(answer.notComputed.cause) && !disguise) {
					// only a possible disguise: nobody on the field is disguised, so the value is asked without the flag
					// (as calc_reference.js does for its other random draws)
					const plain = JSON.parse(JSON.stringify(input));
					for (const sd of Object.values(plain.sides)) sd.illusion = false;
					answer = {...this.calc.damage(plain, q), flagCleared: true};
				}
				pend.shots.set(slotOf(p), answer);
			}
		}
		return pend;
	}

	after(pend) {
		super.after(pend);
		if (!pend.shots) return;
		const slice = this.battle.log.slice(pend.logStart);
		const user = l => l.split('|')[2].startsWith(`${pend.aSlot}: `);
		const from = slice.findIndex(l => l.startsWith('|move|') && user(l) && l.split('|')[3] === pend.moveName);
		if (from < 0) { this.out.notUsed++; return; }
		const fired = slice.some(l => l.startsWith('|-prepare|') && user(l));
		// the first damage line after the move's, from no other source, in the view of the side that was hit
		let hit = null;
		for (const [slot, answer] of pend.shots) {
			const lines = viewLines(slice.slice(from), slot.slice(0, 2));
			const i = lines.findIndex(l => l.startsWith(`|-damage|${slot}: `) && !l.includes('[from]'));
			if (i < 0) continue;
			const hp = /^(\d+)/.exec(lines[i].split('|')[3]);
			hit = {slot, answer, loss: pend.hp.get(slot) - Number(hp[1]),
				crit: lines.slice(0, i).some(l => l.startsWith(`|-crit|${slot}: `))};
			break;
		}
		if (!hit) { this.out[fired ? 'firstActionNoDamage' : 'secondTurnNoDamage']++; return; }
		const t = this.out[this.groupOf(pend, fired)];
		if (hit.answer.notComputed) {
			const c = hit.answer.notComputed.cause;
			t.notComputed[c] = (t.notComputed[c] || 0) + 1;
			return;
		}
		t.hits++;
		if (hit.crit) t.crits++;
		if (hit.answer.flagCleared) t.flagCleared++;
		t.stages[pend.stage] = (t.stages[pend.stage] || 0) + 1;
		t.byMove[pend.move] = (t.byMove[pend.move] || 0) + 1;
		const list = hit.crit ? hit.answer.critDealt : hit.answer.dealt;
		if (list.includes(hit.loss)) return;
		t.outside++;
		if (this.out.examples.length < 20) {
			this.out.examples.push({game: this.game.gameId, turn: pend.turn, move: pend.move, fired, attacker: pend.aSlot, target: hit.slot, stage: pend.stage,
				loss: hit.loss, crit: hit.crit, list, lines: slice.slice(from, from + 12)});
		}
	}
}

/** The calculator the check judges, or (plant: a planted error's number) the planted-errors addon with it switched on. */
function loadCalc(plant) {
	const calc = require('../calc/binding').load({mode: 'verify', planted: !!plant});
	if (plant) calc.setPlant(plant);
	return calc;
}

/**
 * Why a run fails besides its hit counts: a hit the calculator gave no value for whose cause is not allowed, more than
 * maxNotComputedShare of the watched hits (computed or not) without a value, too few
 * spreads the narrowing could check against the truth (`floor`: a key of focused_marks.json minTruthChecked), the truth
 * ruled out, an error. -> string[]
 */
function problems(groups, tally, floor) {
	const out = [];
	let hits = 0, without = 0;
	for (const g of groups) {
		hits += g.hits;
		for (const [cause, n] of Object.entries(g.notComputed)) {
			without += n;
			if (!Object.hasOwn(MARKS.notComputedAllowed, cause)) out.push(`${n} hits not computed: ${cause}`);
		}
		if (g.outside) out.push(`${g.outside} hits outside the calculator's values`);
	}
	if (without > MARKS.maxNotComputedShare * (hits + without)) out.push(`${without} of ${hits + without} watched hits not computed`);
	if (tally.truthChecked < MARKS.minTruthChecked[floor]) out.push(`truthChecked ${tally.truthChecked}, ${MARKS.minTruthChecked[floor]} needed`);
	if (tally.truthRuledOut) out.push(`the truth ruled out ${tally.truthRuledOut} times`);
	if (tally.errors) out.push(`${tally.errors} errors`);
	return out;
}

function run({hits = 2000, seed, maxGames = 5000, plant = 0} = {}) {
	if (!Number.isFinite(seed)) throw new Error('electroshot_check: a numeric seed is required');
	const calc = loadCalc(plant);
	const table = odds.loadTable();
	odds.attach(calc, table);
	const rng = new Rng(seed);
	const teams = new RainTeams({seed: rng.u32()});
	const tally = new Tally();
	const group = () => ({hits: 0, crits: 0, outside: 0, stages: {}, byMove: {}, flagCleared: 0, notComputed: {}});
	const out = {fired: group(), charged: group(), firstActionNoDamage: 0, secondTurnNoDamage: 0, notUsed: 0, examples: []};
	let games = 0;
	while (out.fired.hits < hits && games < maxGames) {
		const g = new Game({gameId: `es${seed}-${games}`, seed: rng.u32(), teams: {p1: teams.next(), p2: teams.next()}});
		const bots = {p1: rainBot(rng.u32()), p2: rainBot(rng.u32())};
		new ShotWatcher(g, {calc, table, checks: false, refCheck: false, tally, record: null, out}); // eslint-disable-line no-new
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
	const why = problems([out.fired, out.charged], tally, 'electroshot');
	if (out.fired.hits < hits) why.push(`${out.fired.hits} hits, ${hits} needed`);
	return {check: 'electroshot', seed, games, needed: hits, plant, build: calc.buildHash(), ...out, teamsRejected: teams.rejected, narrowing, examplesNarrowing: tally.examples,
		problems: why, passed: !why.length};
}

module.exports = {run, RainTeams, ShotWatcher, loadCalc, problems, randomItem};

if (require.main === module) {
	const {parseArgs} = require('./cli');
	const a = parseArgs(process.argv.slice(2));
	const r = run({hits: a.hits, seed: a.seed, plant: a.plant || 0});
	const text = `${JSON.stringify(r, null, 1)}\n`;
	if (a.out) require('node:fs').writeFileSync(a.out, text);
	process.stdout.write(text);
	process.exitCode = r.passed ? 0 : 1;
}
