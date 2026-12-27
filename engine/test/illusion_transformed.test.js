'use strict';
// An Illusion user that comes in beside the transformed Ditto it copies. Showdown then writes Ditto's name with the species
// Ditto has turned into ('|switch|p2a: Ditto|Froslass-Mega, L50|...'), a species that need not be on that side's team. The
// saved game is the one that stopped MD V2's training at its fifth self-test (decisions.md, "Illusion beside a transformed Ditto").

const test = require('node:test');
const assert = require('node:assert/strict');
const {Game} = require('../src/game');
const {FactSession} = require('../src/calc/session');
const {History} = require('../src/obs4/history');
const {Tracker} = require('../src/tracker');
const {trainingState, trainingDecision} = require('../src/harness/bot_inputs');
const {setup, Seat} = require('../src/harness/closed_play');

const RECORD = require('./fixtures/illusion-transformed-ditto.json');
const kit = setup();
const LINE = '|switch|p2a: Ditto|Froslass-Mega, L50|1/100';

const start = () => new Game({gameId: 'ditto', seed: RECORD.seed, teams: RECORD.teams});

/** The saved game with both seats read by `look`; -> what each seat sees at the decision after its last choice. */
function replay(game, look) {
	for (const {side, choice} of RECORD.choices) {
		look(side);
		assert.ok(game.choose(side, choice).ok, `${side} ${choice}`);
	}
	assert.ok(game.viewLines('p1', 0).includes(LINE), 'the disguise is shown');
	return {p1: look('p1'), p2: look('p2')};
}

test('the game that stopped MD V2: both seats get their inputs, open sheets', () => {
	const session = new FactSession({calc: kit.calc, table: kit.table, costCounters: false});
	const game = start();
	const state = trainingState(game, {calc: kit.calc, encoder: kit.encoder, facts: session});
	const {p1, p2} = replay(game, side => trainingDecision(game, side, state));
	session.endGame(game);
	assert.ok(p1.block && p2.block);
	assert.deepEqual(Object.keys(p1.obs4.history.mons).filter(k => k.endsWith(':froslass')), ['own:froslass']);
	assert.deepEqual(Object.keys(p2.obs4.history.mons).filter(k => k.endsWith(':froslass')), ['opp:froslass']);
	// both slots are filled, by the two Pokémon that can stand there; Ditto stays Ditto, with the types it is shown with
	const on = p1.obs4.opp.filter(m => m.position !== null);
	assert.deepEqual(on.map(m => m.name).sort(), ['Ditto', 'Zoroark-Hisui']);
	const ditto = on.find(m => m.name === 'Ditto');
	assert.deepEqual([ditto.species, ditto.types], ['ditto', ['Ice', 'Ghost']]);
	// the side whose Illusion it is knows the truth
	assert.deepEqual(p2.obs4.own.filter(m => m.position !== null).map(m => [m.name, m.position, m.hp]), [['Zoroark-Hisui', 0, 1], ['Ditto', 1, 71]]);
	assert.equal(p2.obs4.history.mons['own:zoroark'].active, true);
	assert.equal(p2.obs4.history.mons['own:ditto'].active, true);
});

test('the same game on closed sheets, read by the bot\'s own reader', () => {
	const game = start();
	const seats = {p1: new Seat(kit, game, 'p1'), p2: new Seat(kit, game, 'p2')};
	let n = 0;
	const {p1, p2} = replay({viewLines: (...a) => game.viewLines(...a), choose: (side, choice) => seats[side].choose(choice)}, side => {
		n++;
		return seats[side].look();
	});
	assert.equal(n, RECORD.choices.length + 2);
	assert.ok(p1.block && p2.block);
	const foe = seats.p1.bot.state.input().sides.p2;
	const ditto = foe.mons.findIndex(m => m.sheetSpecies === 'ditto');
	assert.deepEqual(foe.active, [ditto, ditto], 'two Pokémon shown under one name');
});

test('the copy also counts as Ditto when its own side has the species Ditto turned into', () => {
	const team = '|showteam|p2|Ditto||whiteherb|imposter|transform||||||50|]Zoroark-Hisui||focussash|illusion|snarl||||||50|]' +
		'Froslass||leftovers|cursedbody|shadowball||||||50|';
	const lines = [team, '|switch|p1a: Froslass|Froslass, L50, F|100/100', '|switch|p2a: Froslass|Froslass, L50, F|100/100',
		'|switch|p2b: Ditto|Ditto, L50|100/100', '|-transform|p2b: Ditto|p1a: Froslass|[from] ability: Imposter', '|turn|1', '|',
		'|-damage|p2a: Froslass|40/100', '|switch|p2a: Ditto|Froslass, L50|30/100', '|', '|upkeep', '|turn|2'];
	const h = new History('p1');
	h.update(lines);
	const mons = h.snapshot().mons;
	assert.deepEqual([mons['opp:froslass'].active, mons['opp:ditto'].active], [false, true]);
	assert.deepEqual(h.active.p2.map(k => k.split('#')[0]), ['opp:ditto', 'opp:ditto']);
	const t = new Tracker('p1', {open: true});
	t.updateLines(lines);
	assert.deepEqual([t.sides.p2.mons.get('Froslass').hp.now, t.sides.p2.mons.get('Ditto').species], [40, 'Ditto']);
	// Illusion ends: Ditto is as it was, and the revealed Pokémon has what was shown under its name
	h.update(['|', '|-damage|p2a: Ditto|10/100', '|replace|p2a: Zoroark|Zoroark-Hisui, L50, M', '|-end|p2a: Zoroark|Illusion']);
	assert.deepEqual([h.mon('opp:zoroark').hp.now, h.mon('opp:ditto').hp.now, h.active.p2], [10, 100, ['opp:zoroark', 'opp:ditto']]);
});
