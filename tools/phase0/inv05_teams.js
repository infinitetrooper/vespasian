#!/usr/bin/env node
// Phase 0, investigation 0.5 (throwaway): pre-build a pool of LEGAL teams for the speed test, so
// team building and validation are not part of the timed games.
//
// Same method as 0.1's LegalTeamBuilder (tools/phase0/inv01_champions_doubles.js), copied here so
// 0.1's script is not touched: sets come from Showdown's own Champions set generators (Random
// Doubles sets + Roster Ranch Rumble rental sets), each set must pass TeamValidator.validateSet for
// the target format, Species Clause (dex number) and Item Clause hold, the full team must pass
// TeamValidator.validateTeam with 0 problems, and the validator's in-place output (Adjust Level 50
// applied, as on Showdown's server) is what the battle receives; it must re-validate with 0 problems.
//
// usage: inv05_teams.js <formatid> <nTeams> <masterSeed> <outFile>
'use strict';

const fs = require('fs');
const path = require('path');
const {Dex, Teams, TeamValidator, PRNG} = require('pokemon-showdown');

function seedFrom(prng) {
	let hex = '';
	for (let i = 0; i < 8; i++) hex += prng.random(65536).toString(16).padStart(4, '0');
	return `sodium,${hex}`;
}

class LegalTeamBuilder {
	constructor(formatid, prng) {
		this.formatid = formatid;
		this.format = Dex.formats.get(formatid);
		this.dex = Dex.forFormat(this.format);
		this.validator = new TeamValidator(formatid);
		this.ruleTable = Dex.formats.getRuleTable(this.format);
		this.size = this.ruleTable.minTeamSize > 0 ? Math.max(this.ruleTable.minTeamSize, 6) : 6;
		if (this.size > this.ruleTable.maxTeamSize) this.size = this.ruleTable.maxTeamSize;
		this.prng = prng;
		this.sources = [
			Teams.getGenerator('gen9championsrandomdoublesbattle', seedFrom(prng)),
			Teams.getGenerator('gen9championsrosterranchrumble', seedFrom(prng)),
		];
		this.pool = [];
		this.validCache = new Map();
		this.stats = {candidateSets: 0, setsRejected: 0, teamsRejected: 0, teamsBuilt: 0};
		this.sourceTurn = 0;
	}
	refill() {
		const gen = this.sources[this.sourceTurn++ % this.sources.length];
		for (const s of gen.getTeam()) this.pool.push(s);
		this.prng.shuffle(this.pool);
	}
	setOk(set) {
		const key = JSON.stringify(set);
		if (this.validCache.has(key)) return this.validCache.get(key);
		const problems = this.validator.validateSet(JSON.parse(key), {});
		const ok = !problems || problems.length === 0;
		this.validCache.set(key, ok);
		return ok;
	}
	build() {
		for (let attempt = 0; attempt < 1000; attempt++) {
			const team = [];
			const nums = new Set();
			const items = new Set();
			let guard = 0;
			while (team.length < this.size) {
				if (!this.pool.length) this.refill();
				if (++guard > 10000) throw new Error(`cannot fill a legal team for ${this.formatid}`);
				const set = this.pool.pop();
				this.stats.candidateSets++;
				const species = this.dex.species.get(set.species);
				const itemId = this.dex.toID(set.item);
				if (!species.exists || nums.has(species.num) || (itemId && items.has(itemId)) || !this.setOk(set)) {
					this.stats.setsRejected++;
					continue;
				}
				nums.add(species.num);
				if (itemId) items.add(itemId);
				const copy = JSON.parse(JSON.stringify(set));
				delete copy.role;
				delete copy.speciesId;
				team.push(copy);
			}
			const validated = JSON.parse(JSON.stringify(team));
			const problems = this.validator.validateTeam(validated);
			if (problems && problems.length) { this.stats.teamsRejected++; continue; }
			const again = this.validator.validateTeam(JSON.parse(JSON.stringify(validated)));
			if (again && again.length) throw new Error(`validated team fails re-validation: ${again.join('; ')}`);
			this.stats.teamsBuilt++;
			return validated;
		}
		throw new Error(`no legal team after 1000 attempts for ${this.formatid}`);
	}
}

const [formatid, n, masterSeed, outFile] = process.argv.slice(2);
if (!outFile) { console.error('usage: inv05_teams.js <formatid> <nTeams> <masterSeed> <outFile>'); process.exit(2); }
const format = Dex.formats.get(formatid);
if (!format.exists || format.team) throw new Error(`${formatid}: unknown, or has its own team generator`);
const builder = new LegalTeamBuilder(formatid, new PRNG(masterSeed));
const packed = [];
for (let i = 0; i < Number(n); i++) packed.push(Teams.pack(builder.build()));
fs.mkdirSync(path.dirname(outFile), {recursive: true});
fs.writeFileSync(outFile, JSON.stringify({formatid, masterSeed, n: packed.length, builderStats: builder.stats, teams: packed}));
console.log(`${formatid}: ${packed.length} legal teams -> ${outFile} (${JSON.stringify(builder.stats)})`);
