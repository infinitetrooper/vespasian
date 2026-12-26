'use strict';
// The team generator's teams before package W4 of V2 (docs/v2-plan.md) touched it. before.json was written with
//   node engine/test/fixtures/v2-teamgen/record.js > engine/test/fixtures/v2-teamgen/before.json
// on commit 3d87fa6. engine/test/v2_teamgen.test.js makes the same list again and compares. Do not write it again to
// make a test pass: a difference means that V1's teams have changed.

const {createHash} = require('node:crypto');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const teamgen = require('../../../src/teamgen');
const {table} = require('../../../src/teamgen/spreads');
const {SHOWDOWN_COMMIT} = require('../../../src/config');

// teamseeds.js names the pinned Showdown beside the teams; before.json was written on this one. The teams are what counts.
const RECORDED_ON = '24c80eefdadc02bbcac1d3a3e69c9f89dad244f7';
const ENGINE = path.resolve(__dirname, '../../..');
const sha = x => createHash('sha256').update(typeof x === 'string' ? x : JSON.stringify(x)).digest('hex');
const seeds = (name, n) => Array.from({length: n}, (_, i) => teamgen.derive(name, i));

function tool(...args) {
	const r = spawnSync(process.execPath, args, {cwd: ENGINE, encoding: 'utf8', maxBuffer: 64 << 20});
	if (r.status !== 0) throw new Error(r.stderr);
	return sha(r.stdout.replaceAll(SHOWDOWN_COMMIT, RECORDED_ON));
}

/** {full: 2,000 hashes of teamFromSeed's whole answer (half the seeds have bit 31 set), top25: 200, stream, tools} */
function record(options = {}) {
	const top25 = table().pool.slice(0, 25);
	const hash = (s, pool) => sha(teamgen.teamFromSeed(s, {pool, ...options})).slice(0, 12);
	const gen = new teamgen.TeamGenerator({seed: 11});
	const stream = sha(Array.from({length: 50}, () => gen.next()));
	return {
		full: seeds('w4-full', 2000).map(s => hash(s, null)),
		top25: seeds('w4-top25', 200).map(s => hash(s, top25)),
		stream, streamStats: gen.stats,
		teamseeds: tool('src/harness/teamseeds.js', '--seeds', seeds('w4-tool', 40).join(',')),
		teamseedsTop25: tool('src/harness/teamseeds.js', '--seeds', seeds('w4-tool', 10).join(','), '--pool', 'top25'),
		teams5: tool('tools/teams5.js', 'stream', '--seed', '7', '--count', '30'),
		teams5Reduced: tool('tools/teams5.js', 'stream', '--seed', '7', '--count', '10', '--pool', top25.join(','),
			'--require-any', top25[0]),
	};
}

if (require.main === module) console.log(JSON.stringify(record(), null, 1));

module.exports = {record};
