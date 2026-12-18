'use strict';
// The bot's inputs from Showdown's messages are the training path's inputs (written before the code;
// docs/verification/phase-8.md, Part A; checks 8.4a, 8.4c, 8.9b). Opus work: a difference here is silent.
//
//   engine/src/bot/pipeline.js
//     new BotPlayer({side = null, team (packed, the bot's own), rules = 'open', calc, encoder})
//       .feed(lines)        the battle room's lines in arrival order (room prefix removed). Non-view lines are
//                           ignored (NON_VIEW: |t:| |j| |J| |l| |L| |n| |c| |c:| |raw| |html| |uhtml| |uhtmlchange|
//                           |inactive| |inactiveoff| |error| |request| |title| |init| |deinit| |notify| |sentchoice|
//                           |timestamp| |badge| |bigerror| |askreg| |player| is kept); the opponent's |showteam|
//                           line has its nature removed before anything reads it [B2]
//       .setRules('closed') the opponent denied open sheets: closed-sheet inputs from here on
//       .decide(request, {refused = []}) -> {kind, legal, n, block (Buffer, null when n === 1), facts (the fact
//                           text, null when n === 1), obs4, opts4, natureFiltered (true once an opponent sheet was
//                           seen and filtered, null before)}
//       .stats -> {decisions, natureFiltered, notComputedFacts, narrowingErrors}
//     NON_VIEW (the list above)
//   engine/src/harness/bot_inputs.js (test machinery; never on the decision path)
//     playerLines(game, side, from = 0) -> the lines Showdown sends that player's client for the battle so far:
//         the player's channel, natures NOT removed (the server does not remove them), |t:| kept
//     trainingDecision(game, side, state) -> what the match-mode worker computes at that decision (worker.js
//         advanceMatch: requestAndLegal, FactSession.decide(...).text, Observer4 over viewLines, options4, the
//         Rust encoder with names shown) as {kind, legal, n, block, facts, obs4, opts4}
//     compareEngineGames({games, seed, rules = 'open', noise = false, teams = 'generator' | 'illusion',
//                         plant = null}) -> {games, positions, identical, differences: [{game, side, q, field,
//                         training, bot}], decisions, forced, forcedIdentical, sheetsSeen, natureFiltered,
//                         illusionPositions}   positions = decisions with n > 1; forced = decisions with n === 1
//         plays engine games (random choices) and, at every decision of both players, compares the BotPlayer fed
//         with playerLines (plus, with noise, the server's non-view lines interleaved) with trainingDecision; every
//         field (legal list, kind, n, obs4, opts4, facts text, block bytes) must be identical. `plant`: a named field
//         of the bot's state is changed on purpose (negative control).
//   engine/tools/bot_inputs.js engine|server ...  (the same, for verify; server: a server's log.json + a saved game)

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const SEED_OPEN = 81101;
const SEED_CLOSED = 81102;
const SEED_ILLUSION = 81103;
const SEED_PLANT = 81104;

const show = r => JSON.stringify(r.differences.slice(0, 3), null, 1);

test('open sheets: the bot built from Showdown lines gives the training inputs, byte for byte', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const r = compareEngineGames({games: 3, seed: SEED_OPEN, rules: 'open', noise: true});
	assert.ok(r.positions >= 60, `only ${r.positions} positions`);
	assert.equal(r.identical, r.positions, show(r));
	assert.ok(r.sheetsSeen > 0);
	assert.equal(r.natureFiltered, r.sheetsSeen);
});

test('closed sheets: identical as well', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const r = compareEngineGames({games: 2, seed: SEED_CLOSED, rules: 'closed', noise: true});
	assert.ok(r.positions >= 40);
	assert.equal(r.identical, r.positions, show(r));
});

test('games with an Illusion user: identical (the training path never sees through Illusion either)', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const r = compareEngineGames({games: 2, seed: SEED_ILLUSION, rules: 'open', teams: 'illusion'});
	assert.ok(r.illusionPositions > 0, 'no position with an Illusion user in play');
	assert.equal(r.identical, r.positions, show(r));
});

test('a planted one-field difference is caught and named', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const r = compareEngineGames({games: 1, seed: SEED_PLANT, rules: 'open', plant: 'hp'});
	assert.ok(r.positions > 0);
	assert.ok(r.identical < r.positions);
	assert.match(r.differences[0].field, /hp/i);
});

test('non-view lines change nothing; the opponent\'s nature never reaches the observer', () => {
	const {BotPlayer, NON_VIEW} = require('../src/bot/pipeline');
	const {playerLines} = require('../src/harness/bot_inputs');
	const {Game} = require('../src/game');
	const {Teams} = require('pokemon-showdown');
	const legal = require('./fixtures/bot-teams/legal.json');
	for (const p of ['|t:|', '|j|', '|c|', '|raw|', '|uhtml|', '|inactive|', '|request|']) assert.ok(NON_VIEW.includes(p), p);
	const g = new Game({gameId: 'pipe-1', seed: 81105, teams: {p1: legal[0].team, p2: legal[1].team}});
	const lines = playerLines(g, 'p1');
	const sheet = lines.find(l => l.startsWith('|showteam|p2|'));
	assert.ok(sheet, 'no opponent sheet in the training format');
	const natures = Teams.unpack(legal[1].team).map(s => s.nature);
	assert.ok(natures.some(n => sheet.includes(`|${n}|`)), 'the server line carries natures');
	const mk = () => new BotPlayer({team: legal[0].team, rules: 'open'});
	const a = mk();
	const b = mk();
	a.feed(lines);
	const noisy = [];
	for (const l of lines) noisy.push(l, '|c|~|hello', '|t:|1700000000', '|j| someone', '|inactive|Time left: 90 sec');
	b.feed(noisy);
	const req = g.request('p1');
	const da = a.decide(req);
	const db = b.decide(req);
	assert.deepEqual(da.obs4, db.obs4);
	assert.ok(da.block === null || Buffer.compare(da.block, db.block) === 0);
	assert.equal(da.natureFiltered, true);
	const seen = JSON.stringify(da.obs4);
	const theirs = Teams.unpack(legal[1].team).map(s => s.nature).filter(n => !Teams.unpack(legal[0].team)
		.some(m => m.nature === n));
	for (const n of theirs) assert.ok(!seen.includes(`"${n}"`), `opponent nature ${n} reached the observer`);
	assert.equal(a.stats.natureFiltered, 1);
});

test('a forced decision gives no block and no facts', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const r = compareEngineGames({games: 1, seed: SEED_OPEN + 10, rules: 'open'});
	assert.ok(r.forced > 0, 'no forced decision in the game');
	assert.equal(r.forcedIdentical, r.forced, show(r));   // both sides: n === 1, block null, facts null, same legal
	assert.equal(r.decisions, r.positions + r.forced);
});

test('the bot\'s decision path never builds or reads a Battle object', () => {
	// the require graph of pipeline.js: no simulator battle module, no engine Game, no battle copies
	const seen = new Set();
	const visit = file => {
		if (seen.has(file)) return;
		seen.add(file);
		const src = fs.readFileSync(file, 'utf8');
		for (const m of src.matchAll(/require\(\s*['"](\.{1,2}\/[^'"]+)['"]\s*\)/g)) {
			let f = path.resolve(path.dirname(file), m[1]);
			if (!f.endsWith('.js') && !f.endsWith('.json')) f = fs.existsSync(f + '.js') ? f + '.js' : path.join(f, 'index.js');
			if (f.endsWith('.js') && fs.existsSync(f)) visit(f);
		}
		assert.doesNotMatch(src, /require\(\s*['"]pokemon-showdown\/dist\/sim\/(battle|battle-stream)['"]/, file);
		assert.doesNotMatch(src, /new Battle\(|BattleStream|fromJSON\(|structuredClone\(/, file);
	};
	const entry = path.join(__dirname, '..', 'src', 'bot', 'pipeline.js');
	visit(entry);
	const names = [...seen].map(f => path.relative(path.join(__dirname, '..', 'src'), f));
	assert.ok(!names.includes('game.js'), names.join(' '));
	assert.ok(!names.includes(path.join('calc', 'state.js')), 'the bot must not use the Battle-reading state reader');
	assert.ok(!names.includes(path.join('calc', 'ingame.js')), 'the bot must not use the Battle-hooking narrowing');
});
