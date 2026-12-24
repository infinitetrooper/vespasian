'use strict';
// Team fixtures and the scripted stand-in player's chooser (written before the code; docs/verification/phase-8.md,
// Part B; checks 8.2 and 8.3a). The server-level runs are in test_standin8.py.
//
//   showdown-live/livetest/standin.js
//     chooseFor(request, rng, {refused = []}) -> one choice string from the request's own legal list
//         (engine/src/actions.js legalActions, minus refused); uniform over that list; null when nothing is owed
//         (a wait request)
//     loadTeams(file) -> [{name, team (packed)}]

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {TeamValidator} = require('pokemon-showdown');

const FX = path.join(__dirname, '../../engine/test/fixtures/bot-teams');
const SEED_STANDIN_NODE = 81301;

test('fixture teams: 10 legal accepted, 10 illegal rejected with their message, 5 off-pool legal', () => {
	const v = TeamValidator.get('gen9championsvgc2026regmd');
	const {Teams} = require('pokemon-showdown');
	const legal = require(path.join(FX, 'legal.json'));
	const illegal = require(path.join(FX, 'illegal.json'));
	const offpool = require(path.join(FX, 'offpool.json'));
	assert.equal(legal.length, 10);
	assert.equal(illegal.length, 10);
	assert.equal(offpool.length, 5);
	for (const t of [...legal, ...offpool]) assert.equal(v.validateTeam(Teams.unpack(t.team)), null, t.name);
	for (const t of illegal) {
		const p = v.validateTeam(Teams.unpack(t.team));
		assert.ok(p && p.length, t.name);
		assert.equal(p[0], t.message, t.name);
	}
	assert.equal(new Set(illegal.map(t => t.message)).size, 10);
});

test('loadTeams reads a fixture file', () => {
	const {loadTeams} = require('../livetest/standin');
	const teams = loadTeams(path.join(FX, 'legal.json'));
	assert.equal(teams.length, 10);
	assert.ok(teams.every(t => typeof t.name === 'string' && typeof t.team === 'string'));
});

test('the stand-in always chooses from its own legal list, refused options excluded', () => {
	const {chooseFor} = require('../livetest/standin');
	const {Game} = require('../../engine/src/game');
	const {Rng} = require('../../engine/src/rng');
	const {legalActions} = require('../../engine/src/actions');
	const legal = require(path.join(FX, 'legal.json'));
	const rng = new Rng(SEED_STANDIN_NODE);
	let checked = 0;
	for (let gi = 0; gi < 2; gi++) {
		const g = new Game({gameId: `standin-${gi}`, seed: SEED_STANDIN_NODE + gi,
			teams: {p1: legal[gi].team, p2: legal[gi + 2].team}});
		let guard = 0;
		while (!g.ended && guard++ < 2000) {
			for (const side of g.waiting()) {
				const req = g.request(side);
				const all = legalActions(req).actions.map(a => a.choice);
				const refused = all.length > 1 ? [all[0]] : [];
				const c = chooseFor(req, rng, {refused});
				assert.ok(all.includes(c), c);
				assert.ok(!refused.includes(c) || all.length === 1);
				const r = g.choose(side, c);
				assert.ok(r.ok, JSON.stringify(r));
				checked++;
			}
		}
	}
	assert.ok(checked > 20);
});

test('a battle left earlier, shown again right after the login, is not taken for this run\'s own', async t => {
	const {runStandin} = require('../livetest/standin');
	const real = globalThis.WebSocket;
	t.after(() => { globalThis.WebSocket = real; });
	const OLD = 'battle-gen9championsvgc2026regmd-8', NEW = 'battle-gen9championsvgc2026regmd-9';
	globalThis.WebSocket = class {
		constructor() {
			const say = x => this.onmessage({data: x});
			setTimeout(() => { this.onopen(); setTimeout(() => say('|challstr|4|x'), 1); }, 1);
			this.send = x => {
				// both messages in one go, before anything that waits for the login runs again
				if (x.startsWith('|/trn ')) setTimeout(() => { say('|updateuser| StandIn|1|1|{}'); say(`>${OLD}\n|init|battle\n|player|p1|StandIn|1|\n|turn|2`); }, 1);
				if (x.startsWith('|/challenge ')) {
					setTimeout(() => {
						say(`>${OLD}\n|inactive|StandIn has 30 seconds left.`);
						say(`>${NEW}\n|init|battle\n|player|p1|StandIn|1|\n|player|p2|Vespasian|1|`);
						say(`>${NEW}\n|\n|win|Vespasian`);
					}, 1);
				}
			};
		}
		close() {}
	};
	const games = await runStandin({port: 1, games: 1, teams: [{name: 'x', team: 'x'}]});
	assert.deepEqual(games.map(g => [g.room, g.ended]), [[NEW, 'win']]);
});
