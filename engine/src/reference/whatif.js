'use strict';
// TEST ONLY. Ground truth for the what-if facts [C10] (check 3.9): a copy of the battle on which a switch or a
// Mega Evolution has actually been carried out by Showdown's own code ("Ground truth is always Showdown's own
// result"). The reference (damage.js, speed.js) is then run on the returned copy. Never loaded by the fact
// path (3.0e); the live battle is only read (toJSON).
//
// withSwitch(battle, {slot: 'p2a', bench: k, effects = true}) -> {battle: copy, otherRandom}
//   the side's Pokémon at index k of side.pokemon (a benched one) is switched into the slot through
//   Showdown's BattleActions.switchIn. effects = true runs its switch-in at once (Showdown's own runSwitch:
//   entry hazards, switch-in abilities and items), as for a Pokémon dragged in; effects = false leaves the
//   queued runSwitch unrun, so the Pokémon stands in the slot with no switch-in effect yet. Which of the two a
//   fact group needs is fixed by the fact-groups unit (U10).
// withMega(battle, slot) -> {battle: copy, otherRandom}
//   the Pokémon in the slot Mega Evolves through Showdown's BattleActions.runMegaEvo (form, types, stats and
//   ability change; the AfterMega event runs). Throws if it cannot Mega Evolve.
// withLeads(battle, {p1: k1, p2: k2}) -> {battle: copy, otherRandom}   (added in U10, for the team-preview table)
//   at team preview: each named side's Pokémon at index k of side.pokemon is put first through Showdown's own
//   'team' action (Battle.runAction, as a team order the player chose; the others keep their order behind it),
//   then switched into the side's first slot through BattleActions.switchIn with its runSwitch left unrun (as
//   withSwitch with effects = false). Only the two leads named stand on the field.
// Every copy keeps the battle's log, then the lines Showdown writes while carrying the what-if out (the state
// reader reads what the player was shown of an Illusion user from the log; hunt round 1, Phase 3 run 2149-r01-3).
// otherRandom counts the random draws Showdown made while carrying the change out (a speed tie between
// switch-in abilities, for example); the copy keeps their results, and a caller that needs a single
// deterministic state checks it is 0.

const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {snapshotString, slotMon} = require('./damage');

function plainCopy(battle) {
	const copy = Battle.fromJSON(snapshotString(battle));
	copy.send = () => {};
	// the copy keeps the battle's log (snapshotString leaves it out): what the player has been shown is part of the
	// position the copy's input is read from (state.js reads an opponent's Illusion user from the log: seen once a line
	// named it as itself, its side's marker off once a '|faint|' line named it); the what-if's own lines follow it
	copy.log = battle.log.slice();
	let draws = 0;
	const prng = copy.prng;
	const draw = prng.random;
	prng.random = function (...args) {
		draws++;
		return draw.apply(this, args);
	};
	const done = () => {
		delete prng.random; // the copy goes back to Showdown's own generator, unwrapped
		return draws;
	};
	return {copy, done};
}

function withSwitch(battle, {slot, bench, effects = true}) {
	const {copy, done} = plainCopy(battle);
	const side = copy.sides[Number(slot[1]) - 1];
	const pos = 'abcdef'.indexOf(slot[2]);
	const p = side && side.pokemon[bench];
	if (!p) throw new Error(`whatif: no Pokémon at index ${bench} of ${slot.slice(0, 2)}`);
	if (p.isActive) throw new Error(`whatif: ${p.name} is already active`);
	if (p.fainted || !p.hp) throw new Error(`whatif: ${p.name} has fainted`);
	if (effects) {
		copy.actions.switchIn(p, pos, null, true);
	} else {
		copy.actions.switchIn(p, pos);
		copy.queue.list = copy.queue.list.filter(a => !(a.choice === 'runSwitch' && a.pokemon === p));
	}
	if (side.active[pos] !== p) throw new Error(`whatif: the switch into ${slot} did not happen`);
	return {battle: copy, otherRandom: done()};
}

function withMega(battle, slot) {
	const {copy, done} = plainCopy(battle);
	const p = slotMon(copy, slot);
	if (!p) throw new Error(`whatif: slot ${slot} is empty`);
	if (!p.canMegaEvo) throw new Error(`whatif: ${p.name} cannot Mega Evolve`);
	if (!copy.actions.runMegaEvo(p)) throw new Error(`whatif: ${p.name} did not Mega Evolve`);
	return {battle: copy, otherRandom: done()};
}

function withLeads(battle, leads) {
	const {copy, done} = plainCopy(battle);
	if (copy.requestState !== 'teampreview') throw new Error('whatif: withLeads is for team preview');
	for (const [sid, k] of Object.entries(leads)) {
		const side = copy[sid];
		const lead = side.pokemon[k];
		if (!lead) throw new Error(`whatif: no Pokémon at index ${k} of ${sid}`);
		const order = [lead, ...side.pokemon.filter(p => p !== lead)];
		order.forEach((p, index) => copy.runAction({choice: 'team', pokemon: p, index, priority: 1}));
		copy.actions.switchIn(side.pokemon[0], 0);
		copy.queue.list = copy.queue.list.filter(a => !(a.choice === 'runSwitch' && a.pokemon === lead));
		if (side.active[0] !== lead) throw new Error(`whatif: ${lead.name} did not come in`);
	}
	return {battle: copy, otherRandom: done()};
}

module.exports = {withSwitch, withMega, withLeads};
