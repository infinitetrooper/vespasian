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

// User decision 2026-12-18 ("Phase 8: closed-sheet games on the server"): the bot plays closed-sheet games from what
// preview and the battle have shown (inputs the model never trained on), flags them off-training and reports them
// apart; 8.4c is judged on open-sheet games. The test "closed sheets: identical as well" is replaced by these two (and
// by the server-game tests in tests/phase8/test_standin8.py: played to the end, flagged everywhere, reported apart).
test('closed sheets: every decision of a closed-sheet game is made, on the same legal list as training', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	let decided = 0;
	const r = compareEngineGames({games: 3, seed: SEED_CLOSED, rules: 'closed', noise: true, onPosition: ({training, bot}) => {
		assert.deepEqual(bot.legal, training.legal);
		assert.equal(bot.kind, training.kind);
		if (bot.n > 1) assert.ok(Buffer.isBuffer(bot.block) && bot.block.length > 0, 'no block for a closed-sheet decision');
		decided++;
	}});
	assert.equal(r.games, 3);
	assert.ok(r.positions >= 40, `only ${r.positions} positions`);
	assert.equal(decided, r.decisions);
	assert.equal(r.narrowingErrors, 0);
});

test('closed sheets: the bot is never given the hidden sheet', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const {Dex} = require('pokemon-showdown');
	const toID = x => String(x || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
	let checked = 0, known = 0;
	compareEngineGames({games: 2, seed: SEED_CLOSED + 1, rules: 'closed', onPosition: ({side, botPlayer, bot}) => {
		if (bot.n <= 1) return;
		const opp = side === 'p1' ? 'p2' : 'p1';
		const lines = botPlayer.allLines || [];
		// no sheet line from the server (the harness, like a server with sheets denied, sends none)
		assert.ok(!lines.some(l => l.startsWith(`|showteam|${opp}|`)), 'an opponent sheet line reached the bot');
		// what reaches the model (the observation the block is encoded from, and the calculator's input the facts are
		// computed from) knows of the opponent only what a line showed: species from preview, moves, items and
		// abilities from the battle; never a nature or Stat Points
		const shown = new Set();
		for (const l of lines) {
			if (!new RegExp(`\\b${opp}[a-f]?[:|]`).test(l)) continue;   // a line about one of the opponent's Pokémon
			for (const part of l.split('|')) for (const x of part.split(/:\s*|\]\s*/)) shown.add(toID(x));
			// a Mega form has a single ability, shown by its species (engine/src/obs4/revealed.js)
			const p = l.split('|');
			if (p[1] === 'detailschange') {
				const sp = Dex.species.get(String(p[3]).split(',')[0]);
				if (sp.exists && sp.isMega) shown.add(toID(sp.abilities['0']));
			}
		}
		const see = (what, x) => {
			if (x === null || x === undefined || x === '') return;
			known++;
			assert.ok(shown.has(toID(x)), `${what} ${x} reached the model before any line showed it`);
		};
		for (const m of bot.obs4.opp || []) {
			see('item', m.item);
			see('ability', m.ability);
			for (const mv of m.moves || []) see('move', mv && mv.id);
			assert.equal(m.nature, undefined);
			assert.equal(m.evs, undefined);
		}
		for (const m of botPlayer.lastInput.sides[opp].mons) {
			if (!m) continue;
			for (const f of ['sheetItem', 'sheetAbility', 'item', 'ability', 'baseAbility', 'lastItem']) see(f, m[f]);
			for (const mv of m.moves || []) see('move', typeof mv === 'string' ? mv : mv && (mv.id || mv.move));
			assert.ok(m.spread === null || m.spread === undefined, 'the opponent\'s spread in the input');
		}
		checked++;
	}});
	assert.ok(checked > 20, `only ${checked} positions checked`);
	assert.ok(known > 0, 'nothing revealed was ever seen: the check would pass on an empty observation');
});

test('open sheets: every difference from training has a hidden-information cause (0 other)', () => {
	// user decision 2026-12-18: until Phase 3's fix, an opponent's disguised Illusion user and an opponent's queued
	// move that was never shown can make a position differ; anything else is a bug
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	for (const [seed, teams] of [[SEED_OPEN + 20, 'generator'], [SEED_ILLUSION, 'illusion']]) {
		const r = compareEngineGames({games: 2, seed, rules: 'open', noise: true, teams});
		const counted = Object.values(r.byCause).reduce((a, b) => a + b, 0);
		// the accepted Illusion residue (user decision 2026-12-20) is counted apart (bot_inputs_residue.test.js)
		assert.equal(counted, r.positions - r.identical - r.residue);
		assert.equal(r.byCause.other, 0, JSON.stringify(r.otherDifferences.slice(0, 2), null, 1));
	}
});

test('server games played again in the engine: the bot\'s own Pokémon encored before it moves (identical)', () => {
	// found in a local-server game (8.4a): the bot's Staraptor had Tailwind queued, its partner's Prankster Encore
	// changed the queued move to Close Combat (Champions' Encore changes the queued action), and the opponent's
	// Maushold moved first; training saw the order (queued move = used move), the bot compared against its own
	// choice and missed it. The fixture is that game's input log (chat lines removed).
	const H = require('../src/harness/bot_inputs');
	const L = require('./fixtures/bot-server/own-encore.inputlog.json');
	const r = H.compareEngineGames({logged: H.parseInputLog(L)});
	assert.ok(r.positions >= 20 && !r.replayErrors, JSON.stringify({positions: r.positions, replayErrors: r.replayErrors}));
	assert.equal(r.identical, r.positions, JSON.stringify(r.otherDifferences.slice(0, 2), null, 1));
});

test('the first mover\'s move is read from its action\'s own move line, after an opening line (Stance Change): identical', () => {
	// 8.4c part seed 802945126 (generator teams), game 56: p1b Aegislash's action opens with Stance Change
	// (|-formechange|) and then shows Poltergeist, before p2a Grimmsnarl moves. Training observes that order pair (the
	// move was shown); the bot read the first mover's move only from the action's opening line and dropped the pair
	// (ordersUnknown). Rule: the first mover's move is its action's own move line (confusion and waking up open an
	// action the same way).
	const H = require('../src/harness/bot_inputs');
	const L = require('./fixtures/bot-server/stance-change.logged.json');
	const r = H.compareEngineGames({logged: {seed: L.seed, teams: L.teams, choices: L.choices}, noise: true});
	assert.ok(r.positions >= 20 && !r.replayErrors, JSON.stringify({positions: r.positions, replayErrors: r.replayErrors}));
	assert.equal(r.identical, r.positions, JSON.stringify({byCause: r.byCause, differences: r.differences.slice(0, 3)}, null, 1));
});

test('a logged charging move (second turn) replays in the index form the player sent', () => {
	// Showdown logs 'move electroshot' for the locked second turn; replayed as text it is refused ('needs a target'),
	// so 8.4a would lose the rest of the game. The index form is accepted.
	const H = require('../src/harness/bot_inputs');
	const {Game} = require('../src/game');
	const P = H.parseInputLog(require('./fixtures/bot-server/charging-move.inputlog.json'));
	const g = new Game({gameId: 'charge', seed: Array.isArray(P.seed) ? P.seed.join(',') : P.seed, teams: P.teams});
	let refused = 0, recovered = 0;
	for (const c of P.choices) {
		if (g.ended) break;
		let res = g.choose(c.side, c.choice);
		if (!res.ok) {
			refused++;
			res = g.choose(c.side, H.indexForm(g, c.side, c.choice));
			if (res.ok) recovered++;
		}
		assert.ok(res.ok, `${c.side} ${c.choice}: ${res.message}`);
	}
	assert.ok(refused >= 1 && recovered === refused, JSON.stringify({refused, recovered}));
	assert.ok(g.ended, 'the replayed game did not reach its end');
	const r = H.compareEngineGames({logged: P});
	assert.equal(r.identical, r.positions, JSON.stringify(r.otherDifferences.slice(0, 2), null, 1));
});

test('the cause tracker puts the Illusion games\' differences down to Illusion', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const r = compareEngineGames({games: 2, seed: SEED_ILLUSION, rules: 'open', teams: 'illusion'});
	assert.ok(r.illusionPositions > 0);
	// the differences these games are known to have (Part A: 10 of 200 positions) are all put down to Illusion
	assert.ok(r.byCause.illusion + r.byCause.both > 0 || r.identical === r.positions, JSON.stringify(r.byCause));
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

test('unmarked_facts (8.2c): 0 on real facts, a planted fact with neither a kind nor a mark is counted', () => {
	const {compareEngineGames} = require('../src/harness/bot_inputs');
	const {unmarkedFacts} = require('../src/bot/pipeline');
	const texts = [];
	compareEngineGames({games: 1, seed: SEED_OPEN + 30, maxPositions: 12,
		onPosition: ({bot}) => { if (bot.facts) texts.push(bot.facts); }});
	assert.ok(texts.length >= 5);
	let rows = 0;
	for (const t of texts) {
		assert.equal(unmarkedFacts(t), 0);
		rows += Object.values(JSON.parse(t).groups).reduce((a, g) => a + (g ? g.length : 0), 0);
	}
	assert.ok(rows > 50, `only ${rows} fact rows seen`);
	const w = JSON.parse(texts[texts.length - 1]);
	const kind = w.fields.indexOf('kind'), nc = w.fields.indexOf('notComputed');
	const g = Object.values(w.groups).find(x => x && x.some(r => r[kind] !== null && !r[nc]));
	const row = g.find(r => r[kind] !== null && !r[nc]);
	row[kind] = null;   // dropped without a mark
	assert.equal(unmarkedFacts(JSON.stringify(w)), 1);
	row[nc] = true;     // marked 'not computed': fine
	assert.equal(unmarkedFacts(JSON.stringify(w)), 0);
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
