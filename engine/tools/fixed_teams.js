'use strict';
// Validates and packs teams with the run's Reg M-D validator (Phase 2's 8 fixed teams, check 2.0a; used by
// vespasian/thin/teams.py).
//
//   node engine/tools/fixed_teams.js validate   stdin: JSON array of packed teams
//        -> stdout: JSON array of problem lists, one per team (empty = accepted by gen9championsvgc2026regmd)
//   node engine/tools/fixed_teams.js pack       stdin: JSON array of teams, each an array of sets
//        -> stdout: JSON array of {packed, problems}: packed = the validator's output team (what a battle
//           receives, e.g. level 50 applied), packed with Showdown's Teams.pack
//   node engine/tools/fixed_teams.js megastones -> stdout: sorted JSON array of the item ids that are Mega
//        Stones in Showdown's Champions item data
//
// The validator works on a copy, as Showdown's server does (engine/src/teams.js validateTeam).

const {Teams, TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID} = require('../src/config');

function problemsOf(team, validator) {
	const copy = JSON.parse(JSON.stringify(team));
	let problems;
	try {
		problems = validator.validateTeam(copy) || [];
	} catch (e) {
		problems = [`validator error: ${e.message}`];
	}
	return {problems, team: copy};
}

function validate(packedTeams, validator = TeamValidator.get(FORMAT_ID)) {
	return packedTeams.map(p => {
		const sets = typeof p === 'string' ? Teams.unpack(p) : null;
		if (!sets || !sets.length) return ['team could not be unpacked'];
		return problemsOf(sets, validator).problems;
	});
}

function pack(teams, validator = TeamValidator.get(FORMAT_ID)) {
	return teams.map(sets => {
		const {problems, team} = problemsOf(sets, validator);
		return {packed: Teams.pack(team), problems};
	});
}

function megaStones() {
	const {Dex} = require('pokemon-showdown');
	return Dex.mod('champions').items.all().filter(i => i.exists && i.megaStone).map(i => i.id).sort();
}

module.exports = {validate, pack, megaStones};

if (require.main === module) {
	const cmd = process.argv[2];
	if (cmd === 'megastones') {
		process.stdout.write(`${JSON.stringify(megaStones())}\n`);
		return;
	}
	let input = '';
	process.stdin.setEncoding('utf8');
	process.stdin.on('data', d => { input += d; });
	process.stdin.on('end', () => {
		const data = JSON.parse(input || '[]');
		if (!Array.isArray(data)) throw new Error('stdin must be a JSON array');
		let out;
		if (cmd === 'validate') out = validate(data);
		else if (cmd === 'pack') out = pack(data);
		else {
			process.stderr.write('usage: node engine/tools/fixed_teams.js validate|pack < input.json\n');
			process.exit(2);
		}
		process.stdout.write(`${JSON.stringify(out)}\n`);
	});
}
