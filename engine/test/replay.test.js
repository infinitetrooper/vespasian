'use strict';
// Checks 1.4a (small) and 1.4b.
//
// Contract (engine/src/replay.js):
//   replay(record) -> {log: string[], result, outcomesMatch: boolean, mismatches: object[]}
//     Rebuilds the battle from the record's seed and packed validated teams and re-sends every logged
//     choice in order, refused ones included; each must get the same outcome again. Replays use the
//     players' own choice strings, never Showdown's inputLog (Phase 0: inputLog replays diverged).
//   game.protocolLog() and replay().log are Showdown's full log without the wall-clock '|t:|' lines.
//   CLI: node engine/src/replay.js <records.jsonl> <game-id> [--json]
//     prints that game's protocol log (text), or {"log": [...], "result": ..., "outcomesMatch": ...} with --json.
// Harness (engine/src/harness/replays.js): run({games, seed}) -> {games, identical, identicalAfterRestart, outcomesMatch}

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {execFileSync} = require('child_process');
const {mon, validated, FORMAT} = require('./helpers/showdown');

const REPLAY_CLI = path.resolve(__dirname, '../src/replay.js');

function playRandom(gameId, seed) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const src = new TeamSource({seed: seed + 1});
	const g = new Game({gameId, seed, teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: seed + 2}), p2: new RandomBot({seed: seed + 3})};
	while (!g.ended) for (const side of g.waiting()) decide(g, side, bots[side]);
	return g;
}

test('1.4a (small): 10 games replay to an identical log in this process', () => {
	const {replay} = require('../src/replay');
	for (let i = 0; i < 10; i++) {
		const g = playRandom(`r${i}`, 300 + 7 * i);
		const log = g.protocolLog();
		assert.ok(!log.some(l => l.startsWith('|t:|')));
		const r = replay(g.record());
		assert.equal(r.outcomesMatch, true);
		assert.deepEqual(r.log, log);
		assert.deepEqual(r.result, g.result);
	}
});

test('1.4a (small): identical across a process restart, via the replay CLI', () => {
	const g = playRandom('restart', 991);
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vesp-replay-'));
	const file = path.join(dir, 'records.jsonl');
	fs.writeFileSync(file, JSON.stringify(g.record()) + '\n');
	const out = JSON.parse(execFileSync(process.execPath, [REPLAY_CLI, file, 'restart', '--json'], {encoding: 'utf8'}));
	assert.deepEqual(out.log, g.protocolLog());
	assert.equal(out.outcomesMatch, true);
	fs.rmSync(dir, {recursive: true, force: true});
});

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

function trapGame() {
	const {Game} = require('../src/game');
	const g = new Game({gameId: 'trap', seed: 11, teams: {p1: validated(GROUNDED, FORMAT), p2: validated(TRAPPERS, FORMAT)}});
	const send = (side, c) => g.choose(side, c);
	send('p1', 'team 1234'); send('p2', 'team 1234');
	send('p1', 'move 3, move 1'); send('p2', 'move 1 mega, move 1');
	assert.equal(send('p1', 'move 3, switch 3').kind, 'unavailable', 'precondition: hidden trap refusal');
	assert.equal(send('p1', 'move 3, move 2 1').ok, true);
	send('p2', 'move 1, move 1');
	return g;
}

test('1.4a: a record with a refused choice replays identically, refusal reproduced', () => {
	const {replay} = require('../src/replay');
	const g = trapGame();
	const rec = g.record();
	assert.ok(rec.choices.some(c => c.outcome === 'unavailable'));
	const r = replay(rec);
	assert.equal(r.outcomesMatch, true);
	assert.deepEqual(r.log, g.protocolLog());
});

test('1.4a: a tampered record (refusal relabelled as accepted) is reported as a mismatch', () => {
	const {replay} = require('../src/replay');
	const rec = trapGame().record();
	const i = rec.choices.findIndex(c => c.outcome === 'unavailable');
	rec.choices[i].outcome = 'accepted';
	const r = replay(rec);
	assert.equal(r.outcomesMatch, false);
	assert.ok(r.mismatches.length >= 1);
});

test('1.4b: `replay <game-id>` prints the protocol log as text', () => {
	const g = playRandom('cli', 4242);
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vesp-replay-'));
	const file = path.join(dir, 'records.jsonl');
	const other = playRandom('other', 77).record();
	fs.writeFileSync(file, JSON.stringify(other) + '\n' + JSON.stringify(g.record()) + '\n');
	const text = execFileSync(process.execPath, [REPLAY_CLI, file, 'cli'], {encoding: 'utf8'});
	assert.equal(text.trimEnd(), g.protocolLog().join('\n'));
	fs.rmSync(dir, {recursive: true, force: true});
});

test('1.4a harness (small): 10 games identical in-process and after restart', () => {
	const {run} = require('../src/harness/replays');
	const r = run({games: 10, seed: 5});
	assert.equal(r.games, 10);
	assert.equal(r.identical, 10);
	assert.equal(r.identicalAfterRestart, 10);
	assert.equal(r.outcomesMatch, 10);
});
