'use strict';
// Test helper (not product code): builds Showdown battles directly, so a test can put a battle into
// a named state and check its preconditions against Showdown itself before handing the player's
// request to product code. Uses only the pinned Showdown; nothing here is under test.

const {Dex, Teams, TeamValidator} = require('pokemon-showdown');
const {Battle} = require('pokemon-showdown/dist/sim/battle');

const FORMAT = 'gen9championsvgc2026regmd';
// The agreed route for open team sheets ("custom-rule route"); format.id still reads the base id.
const FORMAT_OTS = `${FORMAT}@@@!Open Team Sheets,Force Open Team Sheets`;

function seed(n) {
	return `sodium,${(n >>> 0).toString(16).padStart(32, '0')}`;
}

/** One Pokémon set. evs are Stat Points (0-32 each, 66 total) in Champions. */
function mon(species, opts = {}) {
	return {
		name: opts.name || '', species, item: opts.item || '', ability: opts.ability,
		moves: opts.moves, nature: opts.nature || 'Serious', gender: opts.gender || '',
		evs: opts.evs || {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32},
		ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50,
	};
}

/** Validator-processed copy of a team (the battle must get the validator's output, B2). */
function validated(team, formatid = FORMAT) {
	const copy = JSON.parse(JSON.stringify(team));
	const problems = TeamValidator.get(formatid).validateTeam(copy);
	if (problems && problems.length) throw new Error(`fixture team invalid for ${formatid}: ${problems.join('; ')}`);
	return copy;
}

class RawBattle {
	/**
	 * @param {{p1: object[], p2: object[], seed?: number, formatid?: string, validate?: boolean}} o
	 */
	constructor({p1, p2, seed: s = 1, formatid = FORMAT_OTS, validate = true}) {
		this.lines = {p1: [], p2: []};
		this.errors = {p1: [], p2: []};
		this.battle = new Battle({
			formatid, seed: seed(s),
			send: (type, data) => {
				if (type === 'sideupdate') {
					const [side, ...rest] = data.split('\n');
					const text = rest.join('\n');
					if (text.startsWith('|error|')) this.errors[side].push(text.slice(7));
					this.lines[side].push(text);
				}
			},
		});
		const base = formatid.split('@@@')[0];
		this.teams = {p1: validate ? validated(p1, base) : p1, p2: validate ? validated(p2, base) : p2};
		this.battle.setPlayer('p1', {name: 'P1', team: Teams.pack(this.teams.p1)});
		this.battle.setPlayer('p2', {name: 'P2', team: Teams.pack(this.teams.p2)});
	}
	side(id) { return this.battle[id]; }
	/** Deep copy of Showdown's own request for that side (what the player is shown). */
	request(id) {
		const r = this.battle[id].activeRequest;
		return r ? JSON.parse(JSON.stringify(r)) : null;
	}
	/** Sends one choice; returns {ok, error} where error is Showdown's '[Invalid choice] …' text. */
	choose(id, choice) {
		const before = this.errors[id].length;
		const ok = this.battle.choose(id, choice);
		const error = this.errors[id].length > before ? this.errors[id][this.errors[id].length - 1] : null;
		return {ok: !!ok, error};
	}
	/** Both sides choose; throws if Showdown refuses either. */
	turn(c1, c2) {
		for (const [id, c] of [['p1', c1], ['p2', c2]]) {
			if (c === null || c === undefined) continue;
			const r = this.choose(id, c);
			if (!r.ok) throw new Error(`${id} '${c}' refused: ${r.error}`);
		}
		return this;
	}
	/** Showdown's full (omniscient) battle log so far. */
	get log() { return this.battle.log; }
	get ended() { return this.battle.ended; }
	get turnNumber() { return this.battle.turn; }
}

module.exports = {Dex, Teams, TeamValidator, Battle, FORMAT, FORMAT_OTS, seed, mon, validated, RawBattle};
