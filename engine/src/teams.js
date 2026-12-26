'use strict';
// Phase 1 team source: whole teams from Showdown's own Champions random-doubles generator (teamgen/showdown_sets.js),
// passed through the Reg M-D validator. The battle gets the validator's output (B2 engine note:
// e.g. Adjust Level 50 is applied by the validator); a team the validator rejects is redrawn and
// counted in .stats (decisions.md, "Phase 1 team source"). The real generator is Phase 4's.

const {TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID} = require('./config');
const {randomDoubles, GENERATOR_FORMAT} = require('./teamgen/showdown_sets');

const MAX_DRAWS_PER_TEAM = 10000;

/** A Showdown PRNG seed string from a 32-bit integer (same form Phase 0 used). */
function seedString(n) {
	return `sodium,${(n >>> 0).toString(16).padStart(32, '0')}`;
}

class TeamSource {
	/** @param {{seed: number|string}} o */
	constructor({seed}) {
		if (seed === undefined || seed === null) throw new Error('TeamSource needs a seed');
		this.seed = typeof seed === 'string' ? seed : seedString(seed);
		this.generator = randomDoubles(this.seed);
		this.validator = TeamValidator.get(FORMAT_ID);
		this.stats = {teamsBuilt: 0, teamsRejected: 0, draws: 0, rejectReasons: {}};
	}

	/** Next validated team: an array of 6 sets, as the validator left them. */
	next() {
		for (let i = 0; i < MAX_DRAWS_PER_TEAM; i++) {
			const team = validateTeam(this.generator.getTeam(), this.validator);
			this.stats.draws++;
			if (team.ok) {
				this.stats.teamsBuilt++;
				return team.team;
			}
			this.stats.teamsRejected++;
			const key = team.problems[0].slice(0, 80); // the validator's first problem, for the report
			this.stats.rejectReasons[key] = (this.stats.rejectReasons[key] || 0) + 1;
		}
		throw new Error(`no valid team in ${MAX_DRAWS_PER_TEAM} draws from ${GENERATOR_FORMAT}`);
	}
}

/**
 * Validates a team under the run's format the way Showdown's server does: on a copy, in place, and the
 * validator's output is the team the battle receives. Generator-only fields (role, speciesId) dropped.
 * @returns {{ok: true, team: object[]} | {ok: false, problems: string[]}}
 */
function validateTeam(team, validator = TeamValidator.get(FORMAT_ID)) {
	const copy = JSON.parse(JSON.stringify(team));
	for (const set of copy) {
		delete set.role;
		delete set.speciesId;
	}
	const problems = validator.validateTeam(copy);
	if (problems && problems.length) return {ok: false, problems};
	return {ok: true, team: copy};
}

module.exports = {TeamSource, GENERATOR_FORMAT, validateTeam, seedString};
