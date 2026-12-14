'use strict';
// Check 1.2c: the 12 named scenarios. Each scenario first puts a real Showdown battle into the named
// state and asserts that state against Showdown itself (preconditions, test helper only), then checks
// the product's legal list built from that player's request. The two "unrevealed effect" scenarios
// are also played through the product Game and decide() to check C1 handling: offered, refused as
// unavailable, removed, chosen again, game continues, refusal in the replay record.

const test = require('node:test');
const assert = require('node:assert/strict');
const {mon, RawBattle, Battle, validated, FORMAT} = require('./helpers/showdown');

const actions = () => require('../src/actions');

const HEALERS = [
	mon('Indeedee-F', {item: 'Focus Sash', ability: 'Own Tempo', moves: ['Healing Wish', 'Protect', 'Psychic', 'Helping Hand']}),
	mon('Gardevoir', {item: 'Sitrus Berry', ability: 'Trace', moves: ['Healing Wish', 'Protect', 'Moonblast', 'Dazzling Gleam']}),
	mon('Hatterene', {item: 'Leftovers', ability: 'Magic Bounce', moves: ['Healing Wish', 'Protect', 'Psychic', 'Dazzling Gleam']}),
	mon('Garchomp', {item: 'Life Orb', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
	mon('Clefable', {item: 'Lum Berry', ability: 'Magic Guard', moves: ['Healing Wish', 'Protect', 'Moonblast', 'Follow Me']}),
	mon('Charizard', {item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Flamethrower', 'Inferno']}),
];
const PASSIVE = [
	mon('Farigiraf', {item: 'Sitrus Berry', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Kingambit', {item: 'Leftovers', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
	mon('Milotic', {item: 'Focus Sash', ability: 'Competitive', moves: ['Protect', 'Scald', 'Recover', 'Ice Beam']}),
	mon('Sylveon', {item: 'Life Orb', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
	mon('Toxtricity', {item: 'Lum Berry', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst']}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
];
const GROUNDED = [
	mon('Garchomp', {item: 'Life Orb', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
	mon('Kingambit', {item: 'Leftovers', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
	mon('Sylveon', {item: 'Sitrus Berry', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
	mon('Farigiraf', {item: 'Focus Sash', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Toxtricity', {item: 'Lum Berry', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst']}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
];
const TRAPPERS = [
	mon('Gengar', {item: 'Gengarite', ability: 'Cursed Body', moves: ['Protect', 'Shadow Ball', 'Sludge Bomb', 'Imprison']}),
	mon('Gardevoir', {item: 'Sitrus Berry', ability: 'Trace', moves: ['Protect', 'Imprison', 'Moonblast', 'Dazzling Gleam']}),
	mon('Milotic', {item: 'Focus Sash', ability: 'Competitive', moves: ['Protect', 'Scald', 'Recover', 'Ice Beam']}),
	mon('Hatterene', {item: 'Leftovers', ability: 'Magic Bounce', moves: ['Healing Wish', 'Protect', 'Psychic', 'Dazzling Gleam']}),
	mon('Clefable', {item: 'Lum Berry', ability: 'Magic Guard', moves: ['Healing Wish', 'Protect', 'Moonblast', 'Follow Me']}),
	mon('Charizard', {item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Flamethrower', 'Inferno']}),
];
const MEGAS = [
	mon('Charizard', {item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Flamethrower', 'Inferno']}),
	mon('Gengar', {item: 'Gengarite', ability: 'Cursed Body', moves: ['Protect', 'Shadow Ball', 'Sludge Bomb', 'Imprison']}),
	mon('Garchomp', {item: 'Choice Scarf', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
	mon('Indeedee-F', {item: 'Focus Sash', ability: 'Own Tempo', moves: ['Healing Wish', 'Protect', 'Psychic', 'Helping Hand']}),
	mon('Toxtricity', {item: 'Lum Berry', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst']}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
];
const PASSIVE2 = [
	mon('Farigiraf', {item: 'Sitrus Berry', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Kingambit', {item: 'Leftovers', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
	mon('Milotic', {item: 'Focus Sash', ability: 'Competitive', moves: ['Protect', 'Scald', 'Recover', 'Ice Beam']}),
	mon('Sylveon', {item: 'Life Orb', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
	mon('Clefable', {item: 'Lum Berry', ability: 'Magic Guard', moves: ['Healing Wish', 'Protect', 'Moonblast', 'Follow Me']}),
	mon('Hatterene', {item: 'Charcoal', ability: 'Magic Bounce', moves: ['Healing Wish', 'Protect', 'Psychic', 'Dazzling Gleam']}),
];

const slotOpts = (list, i) => list.actions.map(a => a.slots[i]);
const hasSwitch = (list, i) => slotOpts(list, i).some(o => o.type === 'switch');
const moveIds = (list, i) => new Set(slotOpts(list, i).filter(o => o.type === 'move').map(o => o.id));

/**
 * Every option on the list must be one Showdown accepts here. Each option is tried on its own copy of
 * the battle (Showdown's own toJSON/fromJSON), so the original is never changed. (Fix of 2026-12-14,
 * U1: the first version sent each option to the battle itself and undid it; when the opponent only
 * waits, as in a forced switch, an accepted option completes the turn at once and can't be undone, so
 * every later option was tried against the next turn's request. Same assertion, same options.)
 */
function assertAllAccepted(b, side, list) {
	const original = b.battle;
	const snapshot = original.toJSON();
	for (const a of list.actions) {
		const copy = Battle.fromJSON(snapshot);
		copy.restart(original.send);
		b.battle = copy;
		let r;
		try {
			r = b.choose(side, a.choice);
		} finally {
			b.battle = original;
		}
		assert.ok(r.ok, `${a.choice}: ${r.error}`);
	}
}

// ---------------------------------------------------------------- 1. preview
test('scenario: preview — 90 options, Showdown accepts each', () => {
	const b = new RawBattle({p1: HEALERS, p2: PASSIVE, seed: 7});
	assert.ok(b.request('p1').teamPreview);
	const list = actions().legalActions(b.request('p1'));
	assert.equal(list.kind, 'preview');
	assert.equal(list.actions.length, 90);
	assertAllAccepted(b, 'p1', list);
});

// ---------------------------------------------------------------- 2. forced switch
test('scenario: forced switch — the fainted slot switches to each live benched Pokémon, the other passes', () => {
	const b = new RawBattle({p1: HEALERS, p2: PASSIVE, seed: 7});
	b.turn('team 1234', 'team 1234');
	b.turn('move 1, move 2', 'move 1, move 1'); // Indeedee-F uses Healing Wish and faints
	const req = b.request('p1');
	assert.deepEqual(req.forceSwitch, [true, false], 'precondition');
	const list = actions().legalActions(req);
	assert.equal(list.kind, 'switch');
	const tos = list.actions.map(a => (assert.equal(a.slots[1].type, 'pass'), assert.equal(a.slots[0].type, 'switch'), a.slots[0].to));
	assert.deepEqual(tos.sort(), [3, 4]);
	assertAllAccepted(b, 'p1', list);
});

// ---------------------------------------------------------------- 3 + 12. both forced with one left; one remaining
test('scenario: both slots forced to switch with one Pokémon left, then one Pokémon remaining', () => {
	const b = new RawBattle({p1: HEALERS, p2: PASSIVE, seed: 7});
	b.turn('team 1234', 'team 1234');
	b.turn('move 1, move 2', 'move 1, move 1');
	b.turn('switch 3, pass', null);
	b.turn('move 1, move 1', 'move 1, move 1'); // Hatterene and Gardevoir both Healing Wish
	const req = b.request('p1');
	assert.deepEqual(req.forceSwitch, [true, true], 'precondition: both slots forced');
	assert.equal(req.side.pokemon.filter(p => !p.condition.endsWith(' fnt') && !p.active).length, 1, 'precondition: one left');
	const list = actions().legalActions(req);
	assert.ok(list.actions.length >= 1);
	for (const a of list.actions) {
		const types = a.slots.map(s => s.type).sort();
		assert.deepEqual(types, ['pass', 'switch'], 'exactly one slot switches in the last Pokémon');
		assert.equal(a.slots.find(s => s.type === 'switch').to, 4);
	}
	assertAllAccepted(b, 'p1', list);

	// 12: one Pokémon remaining — every option is that Pokémon's move plus a pass
	b.turn('switch 4, pass', null);
	const req2 = b.request('p1');
	assert.equal(req2.side.pokemon.filter(p => !p.condition.endsWith(' fnt')).length, 1, 'precondition: one remaining');
	const list2 = actions().legalActions(req2);
	assert.ok(list2.actions.length > 0);
	for (const a of list2.actions) {
		assert.equal(a.slots[0].type, 'move', 'the remaining Pokémon is in slot 1');
		assert.equal(a.slots[1].type, 'pass');
	}
	assert.deepEqual(moveIds(list2, 0), new Set(['earthquake', 'dragonclaw', 'protect', 'rockslide']));
	assertAllAccepted(b, 'p1', list2);
});

// ---------------------------------------------------------------- 4. both can't switch to the same Pokémon
test('scenario: both slots cannot switch to the same Pokémon', () => {
	const b = new RawBattle({p1: GROUNDED, p2: PASSIVE2, seed: 31});
	b.turn('team 1234', 'team 1234');
	const list = actions().legalActions(b.request('p1'));
	const both = list.actions.filter(a => a.slots[0].type === 'switch' && a.slots[1].type === 'switch');
	assert.deepEqual(both.map(a => `${a.slots[0].to}${a.slots[1].to}`).sort(), ['34', '43']);
	assert.equal(b.choose('p1', 'switch 3, switch 3').ok, false, 'precondition: Showdown refuses the same target');
	b.battle.undoChoice('p1');
});

// ---------------------------------------------------------------- 5. Mega usable once
test('scenario: Mega usable once per turn and once per battle', () => {
	const b = new RawBattle({p1: MEGAS, p2: PASSIVE2, seed: 21});
	b.turn('team 1234', 'team 1234');
	const req = b.request('p1');
	assert.deepEqual(req.active.map(a => !!a.canMegaEvo), [true, true], 'precondition');
	const list = actions().legalActions(req);
	const megaCount = a => a.slots.filter(s => s.type === 'move' && s.mega).length;
	assert.ok(list.actions.every(a => megaCount(a) <= 1));
	assert.ok(list.actions.some(a => megaCount(a) === 1 && a.slots[0].mega));
	assert.ok(list.actions.some(a => megaCount(a) === 1 && a.slots[1].mega));
	b.turn('move 2 mega, move 1', 'move 1, move 1');
	const req2 = b.request('p1');
	assert.deepEqual(req2.active.map(a => !!a.canMegaEvo), [false, false], 'precondition: no Mega left');
	const list2 = actions().legalActions(req2);
	assert.ok(list2.actions.every(a => megaCount(a) === 0));
});

// ---------------------------------------------------------------- 6 + 7. trapped (revealed / unrevealed)
function trapBattle() {
	const b = new RawBattle({p1: GROUNDED, p2: TRAPPERS, seed: 11});
	b.turn('team 1234', 'team 1234');
	b.turn('move 3, move 1', 'move 1 mega, move 1'); // Gengar Mega Evolves: Shadow Tag
	return b;
}

test('scenario: trapped by a revealed effect — switch not offered for that slot', () => {
	const b = trapBattle();
	const req = b.request('p1');
	assert.equal(req.active[0].trapped, true, 'precondition: slot 1 is shown as trapped');
	const list = actions().legalActions(req);
	assert.equal(hasSwitch(list, 0), false);
});

test('scenario: trapped by an unrevealed effect — switch offered, refused, chosen again (list)', () => {
	const b = trapBattle();
	const req = b.request('p1');
	assert.ok(!req.active[1].trapped, 'precondition: slot 2 (last active) is not shown as trapped');
	const list = actions().legalActions(req);
	assert.equal(hasSwitch(list, 1), true, 'the player has not been shown the trap, so switching is offered');
	const sw = list.actions.find(a => a.slots[0].type === 'move' && a.slots[1].type === 'switch');
	const r = b.choose('p1', sw.choice);
	assert.equal(r.ok, false);
	assert.match(r.error, /^\[Unavailable choice\]/, 'precondition: Showdown refuses it as unavailable');
	const req2 = b.request('p1');
	assert.equal(req2.active[1].trapped, true, 'precondition: the updated request now shows the trap');
	const list2 = actions().legalActions(req2, {exclude: [sw.choice]});
	assert.equal(hasSwitch(list2, 1), false);
	assert.ok(!list2.actions.some(a => a.choice === sw.choice));
	const again = list2.actions.find(a => a.slots[0].type === 'move' && a.slots[1].type === 'move');
	assert.ok(b.choose('p1', again.choice).ok);
});

/** Scripted decider: plays the script; after a refusal it falls back to the first non-excluded option. */
function scripted(script, fallback) {
	let i = 0;
	return {
		decide({legal, exclude}) {
			if (exclude && exclude.length) {
				const a = legal.actions.find(fallback);
				return {choice: a.choice};
			}
			return {choice: script[i++]};
		},
	};
}

function gameFor(p1, p2, seed) {
	const {Game} = require('../src/game');
	return new Game({gameId: `scenario-${seed}`, seed, teams: {p1: validated(p1, FORMAT), p2: validated(p2, FORMAT)}});
}

test('scenario: trapped by an unrevealed effect — C1 through Game and decide()', () => {
	const {decide} = require('../src/decide');
	const g = gameFor(GROUNDED, TRAPPERS, 11);
	const p1 = scripted(['team 1234', 'move 3, move 1', 'move 3, switch 3'],
		a => a.slots[0].type === 'move' && a.slots[1].type === 'move');
	const p2 = scripted(['team 1234', 'move 1 mega, move 1', 'move 1, move 1'], () => true);
	for (let turn = 0; turn < 3; turn++) {
		for (const side of g.waiting()) decide(g, side, side === 'p1' ? p1 : p2);
	}
	assert.equal(g.refusals.unavailable, 1);
	assert.equal(g.refusals.invalid, 0);
	const rec = g.record();
	const refused = rec.choices.filter(c => c.outcome === 'unavailable');
	assert.deepEqual(refused.map(c => [c.side, c.choice]), [['p1', 'move 3, switch 3']]);
	assert.ok(!g.ended, 'the game continues');
});

// ---------------------------------------------------------------- 8. move disabled or locked
test('scenario: move disabled or locked — a Choice-locked slot offers only its locked move', () => {
	const b = new RawBattle({p1: MEGAS, p2: PASSIVE2, seed: 22});
	b.turn('team 3412', 'team 1234'); // Garchomp (Choice Scarf) leads in slot 1
	b.turn('move 2 1, move 2', 'move 1, move 1');
	const req = b.request('p1');
	const disabled = req.active[0].moves.filter(m => m.disabled).map(m => m.id).sort();
	assert.deepEqual(disabled, ['earthquake', 'protect', 'rockslide'], 'precondition: locked into Dragon Claw');
	const list = actions().legalActions(req);
	assert.deepEqual(moveIds(list, 0), new Set(['dragonclaw']));
	assertAllAccepted(b, 'p1', list);
});

// ---------------------------------------------------------------- 9. move blocked by an unrevealed effect
test('scenario: move blocked by an unrevealed effect (Imprison) — offered, refused, chosen again (list)', () => {
	const b = new RawBattle({p1: GROUNDED, p2: TRAPPERS, seed: 12});
	b.turn('team 1234', 'team 2134');
	b.turn('move 3, move 1', 'move 2, move 1'); // Gardevoir uses Imprison (shares Protect)
	const req = b.request('p1');
	const k = req.active[1];
	assert.ok(k.maybeDisabled && !k.moves.find(m => m.id === 'protect').disabled, 'precondition: hidden for the last active');
	const list = actions().legalActions(req);
	assert.ok(moveIds(list, 1).has('protect'), 'offered: the player was not shown the block');
	const pick = list.actions.find(a => a.slots[0].type === 'move' && a.slots[0].id === 'dragonclaw' &&
		a.slots[1].type === 'move' && a.slots[1].id === 'protect');
	const r = b.choose('p1', pick.choice);
	assert.match(r.error || '', /^\[Unavailable choice\]/, 'precondition: refused as unavailable');
	const list2 = actions().legalActions(b.request('p1'), {exclude: [pick.choice]});
	assert.ok(!moveIds(list2, 1).has('protect'), 'the updated request shows it disabled');
	const again = list2.actions.find(a => a.slots[0].type === 'move' && a.slots[1].type === 'move');
	assert.ok(b.choose('p1', again.choice).ok);
});

test('scenario: move blocked by an unrevealed effect — C1 through Game and decide()', () => {
	const {decide} = require('../src/decide');
	const g = gameFor(GROUNDED, TRAPPERS, 12);
	const p1 = scripted(['team 1234', 'move 3, move 1', 'move 2 1, move 1'],
		a => a.slots[0].type === 'move' && a.slots[1].type === 'move' && a.slots[1].id !== 'protect');
	const p2 = scripted(['team 2134', 'move 2, move 1', 'move 1, move 1'], () => true);
	for (let turn = 0; turn < 3; turn++) {
		for (const side of g.waiting()) decide(g, side, side === 'p1' ? p1 : p2);
	}
	assert.equal(g.refusals.unavailable, 1);
	assert.equal(g.refusals.invalid, 0);
	assert.ok(g.record().choices.some(c => c.outcome === 'unavailable' && c.choice === 'move 2 1, move 1'));
});

// ---------------------------------------------------------------- 10. out of PP
test('scenario: out of PP — a move with 0 PP is not offered', () => {
	const b = new RawBattle({p1: MEGAS, p2: PASSIVE2, seed: 22});
	b.turn('team 3412', 'team 1234');
	b.battle.p1.active[1].moveSlots[1].pp = 1; // Indeedee-F's Protect: one use left, used this turn
	b.turn('move 2 1, move 2', 'move 1, move 1');
	const req = b.request('p1');
	const protect = req.active[1].moves.find(m => m.id === 'protect');
	assert.equal(protect.pp, 0, 'precondition');
	const list = actions().legalActions(req);
	assert.ok(!moveIds(list, 1).has('protect'));
	assertAllAccepted(b, 'p1', list);
});

// ---------------------------------------------------------------- 11. ally targeting
test('scenario: ally targeting — partner targets offered and accepted', () => {
	const b = new RawBattle({p1: MEGAS, p2: PASSIVE2, seed: 21});
	b.turn('team 1234', 'team 1234');
	const list = actions().legalActions(b.request('p1'));
	const allyHits = list.actions.filter(a => a.slots[0].type === 'move' && a.slots[0].target === -2);
	assert.ok(allyHits.length > 0, 'slot 1 can target its partner');
	assert.ok(list.actions.some(a => a.slots[1].type === 'move' && a.slots[1].target === -1), 'slot 2 can target its partner');
	for (const a of allyHits.slice(0, 5)) {
		assert.ok(b.choose('p1', a.choice).ok);
		b.battle.undoChoice('p1');
	}
});
