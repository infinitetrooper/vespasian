'use strict';
// Check 1.2b (completeness of the legal-action list) and its planted controls for 1.2e.
//
// run({points, seed, plant?: 'drop' | 'extra', checkEvery = 10, onPoint?}) ->
//   {points, candidatesTried, mismatches, byKind, accepted, unavailableUnshown, unavailableShown, thrown,
//    duplicates, missing, extra, outsideGrammar, anomalies, copyChecks, copyCheckDisagreements, games,
//    examples, plant, seed, checkEvery, seconds}
//
// Random-vs-random games are played (uniform choices from our list); decision points are sampled at
// random (about 1 in 8). At each sampled point the battle is copied (Showdown's own toJSON/fromJSON; the
// game itself is never touched) and EVERY syntactically possible choice is tried on the copy:
//   team preview      'team ABCD' for every ordered pick of 4 different team positions (360 strings)
//   move / switch     one part per active slot, joined by ', '; each part is one of
//                     'pass' | 'switch N' (N = 1..6) | 'move K' (K = 1..4) with an optional target
//                     (1, 2, -1, -2) and an optional ' mega' (47 parts, 2,209 joint strings in doubles).
//                     The format offers no Mega X / Y, Z-move, Dynamax or Terastallization (no rule or mod
//                     of gen9championsvgc2026regmd defines them), so those suffixes are not tried; any
//                     option on our list outside this grammar is tried as well.
// Each try is exactly Showdown's Battle.choose without the turn being run: Side.choose, then the
// "incomplete choice" test. The outcome is accepted, [Unavailable choice] or [Invalid choice] (or, for
// a few impossible choices, a Showdown exception: counted as `thrown`, never expected).
//
// What is compared (decisions.md, "Completeness (1.2b) reading", and this unit's rows):
//   An accepted choice is identified by the actions Showdown recorded for it (move id, target, Mega,
//   switch-in), so spellings Showdown treats as the same action (e.g. any move index while locked into a
//   move) count once. Team preview is one of 90 combinations [A5]: which 2 lead and which 2 wait, so
//   preview actions are compared as (set of leads, set of the other two).
//   A choice refused as [Unavailable choice] is in the expected set only if the reason was not shown to
//   the player: the request did not already mark that move disabled or that slot trapped, AND the
//   choice has no other fault. The second part is tested by removing the hidden effect on a fresh copy
//   (the move's hidden disable, or the slot's hidden trap) and trying the same choice again: it is
//   expected only if Showdown then accepts it. (Showdown checks a choice slot by slot and stops at the
//   first refusal, so a hidden trap in slot 1 would otherwise hide an invalid part for slot 2.)
//   Expected set = actions of accepted choices + actions of those unavailable-but-unshown choices.
//   Our list must give exactly that set: an option that is refused for a reason the player was shown
//   is an extra; an expected action not on the list is missing; two options with the same action are a
//   duplicate. Any of these makes the point a mismatch.
// Copies are reused between tries for speed: after a try the copy's half-built choice is cleared, and a
// try that can change the battle (an unavailable refusal, which updates the request; a Revival Blessing
// pick, which clears a switch flag, even in a choice refused later; any change to the Pokémon's switch,
// trap, lock or disable fields) is followed by a fresh copy. Every `checkEvery`-th point is tried
// again with one fresh copy per choice and the two results compared (copyCheckDisagreements must be 0).
// plant 'drop' removes one option from our list at every point; 'extra' adds one choice Showdown calls
// invalid. Either must give mismatches > 0.
// CLI: node engine/src/harness/completeness.js --points 5000 --seed 1 [--plant drop|extra] [--checkEvery 10]

const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {RandomBot} = require('../bots/random');
const {decide} = require('../decide');
const {Rng} = require('../rng');
const {main} = require('./cli');

const SAMPLE_ONE_IN = 8;
const TARGETS = ['', ' 1', ' 2', ' -1', ' -2'];

function permutations(arr, k) {
	if (k === 0) return [[]];
	const out = [];
	arr.forEach((x, i) => {
		for (const rest of permutations(arr.filter((_, j) => j !== i), k - 1)) out.push([x, ...rest]);
	});
	return out;
}

function slotParts() {
	const parts = ['pass'];
	for (let n = 1; n <= 6; n++) parts.push(`switch ${n}`);
	for (let k = 1; k <= 4; k++) {
		for (const t of TARGETS) {
			parts.push(`move ${k}${t}`);
			parts.push(`move ${k}${t} mega`);
		}
	}
	return parts;
}

/** Every syntactically possible choice string for a request (see the header). */
function candidates(request) {
	if (request.teamPreview) {
		const n = request.side.pokemon.length;
		const pick = Math.min(request.maxChosenTeamSize || n, n);
		const pos = [...Array(n).keys()].map(i => i + 1);
		return permutations(pos, pick).map(p => `team ${p.join('')}`);
	}
	const nSlots = (request.forceSwitch || request.active).length;
	const parts = slotParts();
	let joint = [''];
	for (let s = 0; s < nSlots; s++) {
		const next = [];
		for (const j of joint) for (const p of parts) next.push(s ? `${j}, ${p}` : p);
		joint = next;
	}
	return joint;
}

/** The actions Showdown recorded for an accepted choice, as one string (team preview per A5). */
function signature(actions, preview) {
	if (preview) {
		const order = actions.slice().sort((a, b) => a.index - b.index).map(a => a.pokemon.position + 1);
		const leads = order.slice(0, 2).sort((a, b) => a - b);
		const rest = order.slice(2).sort((a, b) => a - b);
		return `team ${leads.join('')}|${rest.join('')}`;
	}
	return actions.map(a => {
		switch (a.choice) {
		case 'move':
			return `move:${a.pokemon.position}:${a.moveid}:${a.targetLoc || 0}:${a.mega ? 'M' : ''}${a.megax ? 'X' : ''}` +
				`${a.megay ? 'Y' : ''}${a.zmove ? `Z${a.zmove}` : ''}${a.maxMove ? `D${a.maxMove}` : ''}${a.terastallize ? 'T' : ''}`;
		case 'switch': case 'instaswitch':
			return `switch:${a.pokemon.position}:${a.target.position}`;
		case 'revivalblessing':
			return `revive:${a.pokemon.position}:${a.target.position}`;
		case 'pass':
			return 'pass';
		default:
			return `${a.choice}:${a.pokemon ? a.pokemon.position : ''}`;
		}
	}).join(' / ');
}

/** The battle fields a choice can change (switch flags, trap / lock / disable markers, move disables). */
function fingerprint(side) {
	let f = '';
	for (const p of side.pokemon) {
		f += `${p.switchFlag}|${p.trapped}|${p.maybeTrapped}|${p.maybeDisabled}|${p.maybeLocked}|${p.fainted}|`;
		for (const m of p.moveSlots) f += `${m.disabled},`;
		f += ';';
	}
	return f;
}

class Copier {
	constructor(battle, sideId) {
		this.snapshot = battle.toJSON();
		this.sideId = sideId;
		this.errors = [];
		this.send = (type, data) => {
			if (type !== 'sideupdate') return;
			const nl = data.indexOf('\n');
			if (data.slice(0, nl) !== this.sideId) return;
			const text = data.slice(nl + 1);
			if (text.startsWith('|error|')) this.errors.push(text.slice(7));
		};
		this.copy = null;
	}
	fresh() {
		const c = Battle.fromJSON(this.snapshot);
		c.restart(this.send);
		return c;
	}
	/** Showdown's Battle.choose on `battle` without running the turn. */
	tryOn(battle, choice) {
		const side = battle[this.sideId];
		const before = fingerprint(side);
		side.clearChoice();
		this.errors.length = 0;
		let ok;
		try {
			ok = side.choose(choice);
		} catch (e) {
			// Showdown throws on a few impossible choices (e.g. "Player somehow switched too many Pokemon"):
			// neither accepted nor refused, so never expected; the copy is not reused.
			side.clearChoice();
			return {outcome: 'thrown', message: String(e && e.message || e), dirty: true};
		}
		let r;
		if (!ok) {
			const message = this.errors.length ? this.errors[this.errors.length - 1] : `Unknown error for choice: ${choice}`;
			r = {outcome: /^\[Unavailable choice\]/.test(message) ? 'unavailable' : 'invalid', message,
				failSlot: side.choice.actions.length};
		} else if (!side.isChoiceDone()) {
			r = {outcome: 'invalid', message: `Incomplete choice: ${choice}`};
		} else {
			const preview = battle.requestState === 'teampreview';
			r = {outcome: 'accepted', sig: signature(side.choice.actions, preview)};
		}
		// A try can change the battle even when it is refused part-way (e.g. a Revival Blessing pick for
		// slot 1 clears that slot's switch flag before slot 2's part fails); such a copy is not reused.
		r.dirty = side.choice.actions.some(a => a.choice === 'revivalblessing');
		side.clearChoice();
		if (fingerprint(side) !== before) r.dirty = true;
		return r;
	}
	/** Tries `choice` on the reused copy (refreshed after anything that could have changed it). */
	tryReused(choice) {
		if (!this.copy) this.copy = this.fresh();
		const r = this.tryOn(this.copy, choice);
		if (r.outcome === 'unavailable' || r.dirty) this.copy = null;
		return r;
	}
	tryFresh(choice) {
		return this.tryOn(this.fresh(), choice);
	}
}

/**
 * The part of a joint choice that Showdown applied to active slot `slot`. Showdown hands parts to slots in
 * order, but before a move or switch part it first passes, by itself, every slot that has nothing to do
 * (fainted or commanding in a move request; not asked to switch in a forced switch). Same rule here.
 */
function partForSlot(battle, sideId, choice, slot) {
	const side = battle[sideId];
	const forced = battle.requestState === 'switch';
	const skip = i => {
		const mon = side.active[i];
		if (!mon) return true;
		return forced ? !mon.switchFlag : (mon.fainted || !!mon.volatiles['commanding']);
	};
	let idx = 0;
	for (const part of choice.split(',').map(p => p.trim())) {
		if (part !== 'pass') while (idx < side.active.length && skip(idx)) idx++;
		if (idx === slot) return part;
		idx++;
	}
	return null;
}

/** Was the reason for an [Unavailable choice] already shown in the request? null if it can't be told. */
function reasonShown(request, part, slot, message) {
	const data = request.active && request.active[slot];
	if (!part || !data) return null;
	if (/is trapped/.test(message)) return part.startsWith('switch ') ? !!data.trapped : null;
	if (/is disabled/.test(message)) {
		const m = /^move (\d)/.exec(part);
		if (!m || !data.moves || !data.moves[m[1] - 1]) return null;
		return !!data.moves[m[1] - 1].disabled;
	}
	return null;
}

/**
 * For an unavailable-but-unshown choice: remove the hidden effect(s) on a fresh copy and try again.
 * Returns the accepted signature, or null if the choice has another fault.
 */
function withoutHiddenEffects(copier, choice, first) {
	const fixes = [];
	let r = first;
	for (let round = 0; round < 4 && r.outcome === 'unavailable'; round++) {
		fixes.push({slot: r.failSlot, trapped: /is trapped/.test(r.message)});
		const b = copier.fresh();
		const side = b[copier.sideId];
		for (const f of fixes) {
			const mon = side.active[f.slot];
			if (!mon) return null;
			if (f.trapped) {
				mon.trapped = false;
			} else {
				const part = partForSlot(b, copier.sideId, choice, f.slot) || '';
				const m = /^move (\d)/.exec(part);
				const req = m && mon.getMoveRequestData().moves[m[1] - 1];
				if (!req) return null;
				for (const ms of mon.moveSlots) if (ms.id === req.id) ms.disabled = false;
			}
		}
		r = copier.tryOn(b, choice);
	}
	return r.outcome === 'accepted' ? r.sig : null;
}

/** Checks one decision point. Returns the per-point result (counts and problems). */
function checkPoint(game, side, {rng, plant, copyCheck}) {
	const request = game.request(side);
	const legal = game.legal(side);
	let ours = legal.actions.map(a => a.choice);
	const copier = new Copier(game.battle, side);
	const cands = candidates(request);
	const inGrammar = new Set(cands);
	const res = {kind: legal.kind, tried: 0, accepted: 0, unavailableUnshown: 0, unavailableShown: 0, thrown: 0, anomalies: [],
		copyDisagreements: 0, problems: []};

	const outcomes = new Map();
	const expected = new Map(); // signature -> a choice string giving it
	const judge = choice => {
		const r = copier.tryReused(choice);
		res.tried++;
		if (r.outcome === 'accepted') {
			res.accepted++;
			return {...r, expectedSig: r.sig};
		}
		if (r.outcome === 'unavailable') {
			const part = partForSlot(game.battle, side, choice, r.failSlot);
			const shown = reasonShown(request, part, r.failSlot, r.message);
			if (shown === null) {
				res.anomalies.push({choice, message: r.message});
				return {...r, expectedSig: null};
			}
			if (shown) {
				res.unavailableShown++;
				return {...r, expectedSig: null};
			}
			const sig = withoutHiddenEffects(copier, choice, r);
			if (sig) res.unavailableUnshown++;
			return {...r, expectedSig: sig};
		}
		if (r.outcome === 'thrown') res.thrown++;
		return {...r, expectedSig: null};
	};
	for (const c of cands) {
		const j = judge(c);
		outcomes.set(c, j);
		if (j.expectedSig && !expected.has(j.expectedSig)) expected.set(j.expectedSig, c);
	}

	if (plant === 'drop' && ours.length) {
		ours = ours.slice();
		ours.splice(rng.int(ours.length), 1);
	} else if (plant === 'extra') {
		const bad = cands.find(c => outcomes.get(c).outcome === 'invalid' && !ours.includes(c));
		if (bad) ours = [...ours, bad];
	}

	const ourSigs = new Map();
	for (const c of ours) {
		let j = outcomes.get(c);
		if (!j) {
			j = judge(c);
			outcomes.set(c, j);
			if (j.expectedSig && !inGrammar.has(c)) res.problems.push({type: 'outsideGrammar', choice: c, sig: j.expectedSig});
		}
		if (!j.expectedSig) {
			res.problems.push({type: 'extra', choice: c, outcome: j.outcome, message: j.message});
			continue;
		}
		if (ourSigs.has(j.expectedSig)) {
			res.problems.push({type: 'duplicate', choice: c, sameAs: ourSigs.get(j.expectedSig), sig: j.expectedSig});
		} else {
			ourSigs.set(j.expectedSig, c);
		}
	}
	for (const [sig, c] of expected) {
		if (!ourSigs.has(sig)) res.problems.push({type: 'missing', choice: c, sig});
	}

	if (copyCheck) {
		for (const c of cands) {
			const a = outcomes.get(c);
			const b = copier.tryFresh(c);
			if (a.outcome !== b.outcome || (a.sig || null) !== (b.sig || null) || (a.message || null) !== (b.message || null)) {
				res.copyDisagreements++;
				if (res.copyDisagreements <= 3) res.problems.push({type: 'copy-check', choice: c, reused: a.outcome, fresh: b.outcome});
			}
		}
	}
	return res;
}

function run({points, seed, plant, checkEvery = 10, onPoint} = {}) {
	if (!(Number.isInteger(points) && points >= 1)) throw new Error(`completeness: bad points ${points}`);
	if (!Number.isFinite(seed)) throw new Error('completeness: a numeric seed is required');
	if (plant && plant !== 'drop' && plant !== 'extra') throw new Error(`completeness: unknown plant ${plant}`);
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const out = {points: 0, candidatesTried: 0, mismatches: 0, byKind: {preview: 0, move: 0, switch: 0},
		accepted: 0, unavailableUnshown: 0, unavailableShown: 0, thrown: 0, duplicates: 0, missing: 0, extra: 0,
		outsideGrammar: 0, anomalies: 0, copyChecks: 0, copyCheckDisagreements: 0, games: 0, examples: [], plant: plant || null,
		seed, checkEvery};
	while (out.points < points) {
		const g = new Game({gameId: `c${out.games}`, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}});
		out.games++;
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		while (!g.ended && out.points < points) {
			for (const side of g.waiting()) {
				if (g.ended) break;
				if (out.points < points && rng.int(SAMPLE_ONE_IN) === 0) {
					const copyCheck = checkEvery > 0 && out.points % checkEvery === 0;
					const r = checkPoint(g, side, {rng, plant, copyCheck});
					if (onPoint) onPoint(g, side, r);
					out.points++;
					out.byKind[r.kind] = (out.byKind[r.kind] || 0) + 1;
					out.candidatesTried += r.tried;
					out.accepted += r.accepted;
					out.unavailableUnshown += r.unavailableUnshown;
					out.unavailableShown += r.unavailableShown;
					out.thrown += r.thrown;
					out.anomalies += r.anomalies.length;
					if (copyCheck) out.copyChecks++;
					out.copyCheckDisagreements += r.copyDisagreements;
					for (const p of r.problems) if (out[p.type] !== undefined) out[p.type]++;
					const bad = r.problems.filter(p => p.type !== 'copy-check');
					if (bad.length || r.anomalies.length) {
						out.mismatches++;
						if (out.examples.length < 10) {
							out.examples.push({game: g.gameId, turn: g.battle.turn, side, kind: r.kind,
								problems: bad.slice(0, 5), anomalies: r.anomalies.slice(0, 3)});
						}
					}
				}
				decide(g, side, bots[side]);
			}
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, checkPoint, candidates, signature, reasonShown, partForSlot};

if (require.main === module) {
	main(a => run({points: a.points || 5000, seed: a.seed === undefined ? 1 : a.seed, plant: a.plant,
		checkEvery: a.checkEvery === undefined ? 10 : a.checkEvery}));
}
