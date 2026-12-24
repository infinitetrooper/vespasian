'use strict';
// Look-ahead, package LA5: checks of the closed-sheet worlds and seats (docs/verification/look-ahead/LA5.md). Unlike the
// engine it checks, this reads the real Battle. The twins (LA2.6) are in lookahead_leak.js.
//
//   await worlds({decisions, seed, perDecision = 3, teams = null}) -> report      teams: 'pack', 'legal' or both by halves
//       every closed decision of two BotPlayers with beliefs, its text through world.js and build.js as worlds 1, 2, ...:
//       decisions, unsupported (by cause; `share` of the decisions whose world 1 cannot be built), different (the world as
//       the player sees it is not the player's own input with that world's sets), legalDifferent (other legal options: the engine
//       leaves such a world out as closed-sheets:options; `share` counts it),
//       illegalSets (a team that breaks the format's rules, the Item Clause and stones included; causes), crashes (a world
//       played on for three turns), drawn (worlds 2 and up, and how many differ from the guesses), truth (how often the
//       hidden item, ability and moves are the world's)
//   await leaves({decisions, seed}) -> report
//       the world given the truth and played with the choices really made: the look-ahead's seats must then stand where the
//       two real players stand at their next decision: mine by the model's input block, byte for byte (the remaining
//       spreads held as they were, plan 4.3; hiddenChange: turns left out because something about the opponent changed
//       that no line names, so the world cannot be the true one); theirs by the half of the calculator's input that it guesses

const {Game} = require('../game');
const {Rng} = require('../rng');
const {derive} = require('../teamgen');
const {validateTeam} = require('../teams');
const {readState} = require('../calc/state');
const {legalActions} = require('../actions');
const {viewLines} = require('../view');
const {loadCalc, loadEncoder} = require('./bot_inputs');
const {forClosed} = require('./lookahead_leak');
const {truthHidden, differences, playOn} = require('./lookahead_fidelity');
const {player, breathe} = require('./closed_play');
const {fromPlayer} = require('../lookahead/root');
const {sampleHidden, HiddenError} = require('../lookahead/world');
const {buildWorld, closedInput} = require('../lookahead/build');
const expand = require('../lookahead/expand');
const {seats, sameOptions} = require('../lookahead/closed');

const SIDES = ['p1', 'p2'];
const FULL_IVS = {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31};
const OPP = {p1: 'p2', p2: 'p1'};
const hasIllusion = team => team.some(s => /illusion/i.test(s.ability));

/** Two players of V2 in one game with closed sheets; `turn(cb)` decides for both and calls back at a turn decision. */
class Pair {
	constructor(seed, gi, name, handles, from = null) {
		const kit = forClosed();
		const rng = new Rng(derive(seed, gi * 2 + 1));
		const teams = {};
		for (const s of SIDES) do teams[s] = kit.team(rng, from); while (hasIllusion(teams[s]));
		this.rng = new Rng(derive(seed, gi * 2 + 2));
		this.game = new Game({gameId: `la5-${name}-${seed}-${gi}`, seed: derive(seed, 100000 + gi), teams});
		this.fixed = {p1: null, p2: null}; // the remaining spreads a player is held to in its facts
		const fp = kit.factPath;
		this.bots = Object.fromEntries(SIDES.map(s => {
			const bot = player({...kit, ...handles}, s, this.game.packedTeams[s]);
			bot.factPath = {...fp, factsText: (c, input, o) => fp.factsText(c, input, this.fixed[s] ?
				{...o, narrowing: {remaining: k => this.fixed[s][k]}} : o)};
			return [s, bot];
		}));
		this.read = {p1: 0, p2: 0};
	}

	look() {
		const g = this.game, out = {};
		for (const s of g.waiting()) {
			const lines = g.viewLines(s, this.read[s]);
			this.read[s] += lines.length;
			this.bots[s].feed(lines);
			const request = g.request(s);
			out[s] = {request, d: this.bots[s].decide(request, {refused: g._refused[s].slice()})};
		}
		return out;
	}

	choose(looked) {
		const g = this.game, choices = {};
		for (const [s, {request, d}] of Object.entries(looked)) {
			if (g.ended) break;
			let options = d.legal;
			for (;;) {
				const choice = options[this.rng.int(options.length)];
				this.bots[s].chose(choice, request);
				if (g.choose(s, choice).ok) {
					choices[s] = choice;
					break;
				}
				options = g.requestAndLegal(s).legal.actions.map(a => a.choice);
			}
		}
		return choices;
	}
}

/** Whether a Pokémon stands in the world with another ability, item or volatile than in the real battle: a swap of abilities
 *  between two opponents names neither, so the player's text cannot hold it, and the sheet is then not the whole truth. */
function changed(real, world) {
	const of = side => JSON.stringify(side.team.map(set => side.pokemon.find(p => p.set === set)).map(p => p && !p.fainted &&
		[p.ability, p.item, Object.keys(p.volatiles).filter(v => v !== 'metronome' || p.item === v).sort()])); // (without the item it is nothing)
	return of(real) !== of(world);
}

async function worlds({decisions = 500, seed = 1, perDecision = 3, teams = null, calc = loadCalc(), encoder = loadEncoder()} = {}) {
	const {table, odds} = forClosed();
	const r = {decisions: 0, unsupported: {}, share: 0, worlds: 0, different: 0, fields: {}, legalDifferent: 0, illegalSets: 0, crashes: [],
		drawn: {of: 0, other: 0}, truth: {items: 0, abilities: 0, moves: 0, of: 0, itemsRight: 0, abilitiesRight: 0, movesRight: 0}, examples: []};
	const example = x => { if (r.examples.length < 10) r.examples.push(x); };
	for (let gi = 0; r.decisions < decisions; gi++) {
		const pair = new Pair(seed, gi, 'w', {calc, encoder}, teams);
		const g = pair.game;
		while (!g.ended && r.decisions < decisions) {
			const looked = pair.look();
			for (const [s, {request, d}] of Object.entries(looked)) {
				if (d.kind !== 'move' || d.n < 2) continue;
				const root = JSON.parse(fromPlayer(pair.bots[s], request, {refused: g._refused[s].slice()}));
				r.decisions++;
				const opp = OPP[s], at = {game: gi, side: s, turn: g.battle.turn};
				for (let w = 1; w <= perDecision; w++) {
					const rng = new Rng(derive(seed, r.decisions * 8 + w));
					let hidden, built;
					if (root.beliefs.statsMixed) built = {unsupported: ['stats']};
					else try {
						hidden = sampleHidden(root, rng, {table, odds, world: w});
						built = buildWorld(root, hidden, r.decisions);
					} catch (e) {
						if (!(e instanceof HiddenError)) throw e;
						built = {unsupported: [e.message]};
					}
					if (built.unsupported) {
						if (w === 1) r.unsupported[built.unsupported[0]] = (r.unsupported[built.unsupported[0]] || 0) + 1;
						continue;
					}
					r.worlds++;
					const {battle} = built;
					const bad = differences(closedInput(root, hidden.sets), readState(battle, s));
					if (bad.length) {
						r.different++;
						for (const p of new Set(bad.map(x => x.path.replace(/\.\d+(?=\.|$)/g, '.#')))) r.fields[p] = (r.fields[p] || 0) + 1;
						example({...at, world: w, ...bad[0]});
					}
					if (!sameOptions(root, battle)) {
						r.legalDifferent++;
						if (w === 1) r.unsupported['closed-sheets:options'] = (r.unsupported['closed-sheets:options'] || 0) + 1;
						example({...at, world: w, legal: [legalActions(root.request).actions.length, legalActions(battle[s].activeRequest).actions.length]});
					}
					const team = root.input.sides[opp].mons.map((m, k) => {
						const {nature, evs} = expand.allSpreads(root, hidden, new Rng(1), table)[k];
						return {name: '', species: root.beliefs.shown[k].species, // (as shown: a Greninja-Bond is a Greninja)
							gender: m.gender, level: 50, ivs: FULL_IVS, nature, evs, ...hidden.sets[k]};
					});
					const v = validateTeam(team);
					if (!v.ok) {
						r.illegalSets++;
						example({...at, world: w, problems: v.problems.slice(0, 3)});
					}
					if (w > 1) {
						r.drawn.of++;
						if (JSON.stringify(hidden.sets) !== JSON.stringify(root.beliefs.sets)) r.drawn.other++;
					} else {
						g.battle[opp].team.forEach((set, k) => {
							const is = root.beliefs.shown[k], id = x => x.toLowerCase().replace(/[^a-z0-9]+/g, '');
							if (is.item === null) { r.truth.items++; if (hidden.sets[k].item === id(set.item)) r.truth.itemsRight++; }
							if (!is.ability) { r.truth.abilities++; if (hidden.sets[k].ability === id(set.ability)) r.truth.abilitiesRight++; }
							for (const m of set.moves.map(id)) {
								if (is.moves.includes(m)) continue;
								r.truth.moves++;
								if (hidden.sets[k].moves.includes(m)) r.truth.movesRight++;
							}
							r.truth.of++;
						});
					}
					try {
						playOn(expand.clone(battle), 3, rng);
					} catch (e) {
						r.crashes.push({...at, world: w, error: String(e.stack).slice(0, 500)});
					}
				}
			}
			pair.choose(looked);
			await breathe();
		}
	}
	r.share = Object.values(r.unsupported).reduce((a, b) => a + b, 0) / r.decisions;
	return r;
}

async function leaves({decisions = 200, seed = 1, calc = loadCalc(), encoder = loadEncoder()} = {}) {
	const {table, odds} = forClosed();
	const env = {calc, encoder, table, hideNames: false, clock: (_, f) => f()};
	const r = {checked: 0, different: 0, theirs: 0, theirsDifferent: 0, theirsFields: {}, unsupported: 0, hiddenChange: 0, replaced: 0, examples: []};
	for (let gi = 0; r.checked < decisions; gi++) {
		const pair = new Pair(seed, gi, 'l', {calc, encoder});
		const g = pair.game;
		let open = {};
		while (!g.ended && r.checked < decisions) {
			for (const s of SIDES) pair.fixed[s] = open[s] ? open[s].remaining : null;
			const looked = pair.look();
			const turn = g.waiting().length === 2 && looked.p1.d.kind === 'move';
			for (const s of SIDES) {
				if (!open[s] || !looked[s] || !looked[s].d.block) continue;
				const {battle, mine, theirs, remaining} = open[s];
				const got = mine.position(env, battle, remaining);
				r.checked++;
				if (!got.block.equals(looked[s].d.block)) {
					r.different++;
					if (r.examples.length < 5) r.examples.push({game: gi, side: s, turn: g.battle.turn});
				}
				// the opponent's seat: what it is shown and guesses of me, against the real opponent
				const real = pair.bots[OPP[s]].lastInput;
				if (!real) continue;
				let input = null;
				const now = theirs.bot.beliefs.now.bind(theirs.bot.beliefs);
				theirs.position(env, battle, null);
				input = require('../belief').believeInput(theirs.bot.state.input(), OPP[s], now());
				r.theirs++;
				const diff = differences(real.sides[s], input.sides[s]);
				if (diff.length) {
					r.theirsDifferent++;
					for (const p of new Set(diff.map(x => x.path.replace(/\.\d+(?=\.|$)/g, '.#')))) r.theirsFields[p] = (r.theirsFields[p] || 0) + 1;
					if (r.examples.length < 5) r.examples.push({game: gi, theirs: OPP[s], turn: g.battle.turn, ...diff[0]});
				}
			}
			open = {};
			const made = {};
			if (turn) {
				for (const s of SIDES) {
					if (looked[s].d.n < 2) continue;
					const root = JSON.parse(fromPlayer(pair.bots[s], looked[s].request, {refused: g._refused[s].slice()}));
					const hidden = truthHidden(g.battle, s);
					const of = x => x.toLowerCase().replace(/[^a-z0-9]+/g, '');
					hidden.sets = g.battle[OPP[s]].team.map(t => ({item: of(t.item), ability: of(t.ability), moves: t.moves.map(of)}));
					const w = root.beliefs.statsMixed ? {unsupported: ['stats']} : buildWorld(root, hidden, g.battle.prng.getSeed());
					if (w.unsupported) r.unsupported++;
					else if (changed(g.battle[OPP[s]], w.battle[OPP[s]])) r.hiddenChange++;
					else made[s] = {battle: w.battle, remaining: root.remaining, ...seats(root, w.battle, hidden, new Rng(gi), {table, odds})};
				}
			}
			const choices = pair.choose(looked);
			if (turn && !g.ended && g.battle.requestState === 'move') {
				for (const [s, w] of Object.entries(made)) {
					const from = w.battle.log.length;
					if (expand.playTurn(w.battle, choices, new Rng(1)) !== 'move') throw new Error(`leaves: game ${gi}: the world's turn went another way`);
					w.mine.update(viewLines(w.battle.log.slice(from), s));
					w.theirs.update(viewLines(w.battle.log.slice(from), OPP[s]));
				}
				open = made;
			} else if (turn) r.replaced++;
			await breathe();
		}
	}
	return r;
}

module.exports = {worlds, leaves};
