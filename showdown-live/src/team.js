'use strict';
// The bot's fixed team: read from a file and checked with the pinned Showdown's own validator (no connection).
//
//   readTeamFile(file) -> the packed team      Showdown's export text (one team), or packed teams, one per line (the
//                                             first is used), or a fixture .json
//   checkTeam(packed, format) -> [problem, ...]      empty when the team is legal in that format

const fs = require('node:fs');
const {Teams, TeamValidator} = require('pokemon-showdown');

function readTeamFile(file) {
	const text = fs.readFileSync(file, 'utf8').trim();
	if (file.endsWith('.json')) return [].concat(JSON.parse(text))[0].team;
	if (text.includes('|')) return text.split('\n')[0];
	return Teams.pack(Teams.import(text) || []);
}

function checkTeam(packed, format) {
	let team = null;
	try { team = Teams.unpack(packed); } catch {}
	if (!team || !team.length) return ['no team could be read (Showdown\'s export text, or one line in its packed format)'];
	return TeamValidator.get(format).validateTeam(team) || [];
}

module.exports = {readTeamFile, checkTeam};
