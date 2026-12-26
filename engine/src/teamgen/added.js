'use strict';
// Teams that were added to a run while it trains (written by vespasian/league/teampool.py, which has the layout). A folder's
// index is read whole; of its teams, only the line of the one that is drawn.
//
//   new AddedTeams(folder)
//       .size              how many teams it has
//       .draw(rng) -> a team as the pack has them, in the section top: one float, by weight

const fs = require('node:fs');
const path = require('node:path');
const {indexAbove} = require('./weighted');

const FORMAT = 'vespasian-added-teams/1';

class AddedTeams {
	constructor(folder) {
		const {format, cum, at} = JSON.parse(fs.readFileSync(path.join(folder, 'index.json'), 'utf8'));
		if (format !== FORMAT) throw new Error(`team source: ${folder} has the format ${format}, not ${FORMAT}`);
		Object.assign(this, {cum, at, size: cum.length, file: path.join(folder, 'teams.jsonl')});
		this.fd = fs.openSync(this.file, 'r');
	}

	draw(rng) {
		const {cum, at} = this;
		const k = indexAbove(cum, rng.float() * cum[cum.length - 1]);
		const line = Buffer.alloc(at[k + 1] - at[k]);
		const got = fs.readSync(this.fd, line, 0, line.length, at[k]);
		if (got !== line.length) throw new Error(`team source: ${this.file} ends inside team ${k}`);
		return {...JSON.parse(line), section: 'top', tier: null};
	}
}

module.exports = {AddedTeams};
