'use strict';
// Check 1.2a (soundness of the legal-action list) and its planted control for 1.2e.
//
// run({decisions, seed, plant?: 'invalid'}) ->
//   {decisions, multiOption, attempts, invalid, unavailable, handled, notHandled, refusalsInRecords,
//    games, gamesFinished, byKind, examples, plant, seed, seconds}
//
// Both players of random-vs-random games choose uniformly at random from our list at every decision
// (a decision = one request answered; forced one-option decisions included, `multiOption` counts the
// others) until at least `decisions` decisions have been made; the game in progress is played to its end.
//   invalid       choices Showdown refused as [Invalid choice] (must be 0)
//   unavailable   choices refused as [Unavailable choice]: something the player had not been shown [C1]
//   handled       unavailable refusals after which (1) the refused option was gone from the updated list,
//                 (2) the player chose again from that updated list, and (3) the decision ended with an
//                 accepted choice, so the game went on
//   refusalsInRecords  unavailable refusals found in the games' replay records (game.record().choices)
// plant 'invalid' (the 1.2e control): at every turn decision the list gets one extra option that is
// always invalid (slot 1 switching to an active position); the harness must then count invalid > 0.
// CLI: node engine/src/harness/soundness.js --decisions 50000 --seed 1 [--plant invalid]

const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {Rng} = require('../rng');
const {main} = require('./cli');

const MAX_TRIES = 64;

/** The planted option for the 'invalid' control, or null. */
function plantedOption(legal, plant) {
	if (plant !== 'invalid' || legal.kind !== 'move' || !legal.actions.length) return null;
	const parts = legal.actions[0].choice.split(', ').length;
	return ['switch 1', ...Array(parts - 1).fill('pass')].join(', ');
}

function run({decisions, seed, plant} = {}) {
	if (!(Number.isInteger(decisions) && decisions >= 1)) throw new Error(`soundness: bad decisions ${decisions}`);
	if (!Number.isFinite(seed)) throw new Error('soundness: a numeric seed is required');
	if (plant && plant !== 'invalid') throw new Error(`soundness: unknown plant ${plant}`);
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const out = {decisions: 0, multiOption: 0, attempts: 0, invalid: 0, unavailable: 0, handled: 0, notHandled: 0,
		refusalsInRecords: 0, games: 0, gamesFinished: 0, byKind: {preview: 0, move: 0, switch: 0},
		examples: [], plant: plant || null, seed};
	const example = e => { if (out.examples.length < 10) out.examples.push(e); };

	while (out.decisions < decisions) {
		const g = new Game({gameId: `s${out.games}`, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}});
		out.games++;
		while (!g.ended) {
			const waiting = g.waiting();
			if (!waiting.length) throw new Error(`${g.gameId}: nobody to move and the game has not ended`);
			for (const side of waiting) {
				const pending = []; // unavailable refusals at this decision, not yet followed by an accepted choice
				const refusedHere = new Set();
				let accepted = false;
				let kind = null, size = 0;
				for (let tries = 0; tries < MAX_TRIES && !accepted; tries++) {
					const legal = g.legal(side);
					if (kind === null) { kind = legal.kind; size = legal.actions.length; }
					const list = legal.actions.map(a => a.choice);
					for (const p of pending) {
						if (list.includes(p.choice)) p.ok = false; // (1) the refused option must be gone
					}
					const planted = plantedOption(legal, plant);
					if (planted && !refusedHere.has(planted) && !list.includes(planted)) list.push(planted);
					if (!list.length) throw new Error(`${g.gameId} ${side}: no legal option left`);
					const choice = list[rng.int(list.length)];
					out.attempts++;
					const r = g.choose(side, choice);
					if (r.ok) {
						accepted = true;
						break;
					}
					refusedHere.add(choice);
					if (r.kind === 'unavailable') {
						out.unavailable++;
						pending.push({choice, ok: true});
					} else {
						out.invalid++;
						example({game: g.gameId, side, choice, message: r.message});
					}
				}
				if (!accepted) throw new Error(`${g.gameId} ${side}: no accepted choice in ${MAX_TRIES} tries`);
				for (const p of pending) {
					// (2) every later try came from the updated list (by construction) and (3) it was accepted
					if (p.ok) out.handled++;
					else {
						out.notHandled++;
						example({game: g.gameId, side, choice: p.choice, problem: 'refused option still on the list'});
					}
				}
				out.decisions++;
				if (size > 1) out.multiOption++;
				out.byKind[kind] = (out.byKind[kind] || 0) + 1;
				if (g.ended) break;
			}
		}
		out.gamesFinished++;
		out.refusalsInRecords += g.record().choices.filter(c => c.outcome === 'unavailable').length;
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run};

if (require.main === module) {
	main(a => run({decisions: a.decisions || 50000, seed: a.seed === undefined ? 1 : a.seed, plant: a.plant}));
}
