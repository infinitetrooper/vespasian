'use strict';
// The bot's fixed team: read from a file and checked with the pinned Showdown's own validator (no connection).
//
//   readTeamFile(file) -> the packed team      one packed team per line (the first is used), or a fixture .json
//   checkTeam(packed, format) -> [problem, ...]      empty when the team is legal in that format

const fs = require('node:fs');
const {Teams, TeamValidator} = require('pokemon-showdown');

function readTeamFile(file) {
	const text = fs.readFileSync(file, 'utf8').trim();
	return file.endsWith('.json') ? [].concat(JSON.parse(text))[0].team : text.split('\n')[0];
}

function checkTeam(packed, format) {
	let team = null;
	try { team = Teams.unpack(packed); } catch {}
	if (!team || !team.length) return ['this is not a packed team (one line in Showdown\'s packed format)'];
	return TeamValidator.get(format).validateTeam(team) || [];
}

module.exports = {readTeamFile, checkTeam};
