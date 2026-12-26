'use strict';
// Abilities that always show themselves when their Pokémon comes in (docs/v2-plan.md 2.5, rule 4). A Pokémon that has come
// in without that line does not have the ability. Each entry is proved by scripted switch-ins (v2_belief.test.js):
// the line comes at the start and in the middle of a game, whenever its condition holds.
//
//   ANNOUNCED = {ability: condition}    what must hold for the line to be certain:
//       'always'
//       'foe'                 one of the viewer's Pokémon stands on the field
//       'item'                one of them holds an item (Frisk shows it)
//       {weather | terrain}   that weather or terrain is not up already
//   new EntryWatch(state)     follows the opponent's switch-ins of a ProtocolState with hidden details
//     .line(cmd, parts)       after the state has read the line. When the lines of an entry are over, the abilities that
//                             would have shown themselves are added to the Pokémon's `ruledOut`
//
// Nothing is ruled out while the opponent may have an Illusion user (the one shown is then perhaps not the one there), or
// after Neutralizing Gas has been shown.

const {Dex} = require('pokemon-showdown/dist/sim/dex');

const DEX = Dex.mod('champions');
const ANNOUNCED = Object.freeze({
	cloudnine: 'always', moldbreaker: 'always', pressure: 'always', supersweetsyrup: 'always', unnerve: 'always',
	intimidate: 'foe', download: 'foe', frisk: 'item',
	drizzle: {weather: 'raindance'}, drought: {weather: 'sunnyday'}, sandstream: {weather: 'sandstorm'},
	snowwarning: {weather: 'snowscape'}, electricsurge: {terrain: 'electricterrain'}, grassysurge: {terrain: 'grassyterrain'},
	psychicsurge: {terrain: 'psychicterrain'},
});
// the lines that follow a switch-in's own lines: an action, the turn's end, a new turn
const OVER = new Set(['move', 'cant', 'upkeep', 'turn', 'win', 'tie']);

/** The abilities that would have shown themselves. seen: {foe, item (bools), weathers, terrains (Sets of those up meanwhile)} */
function silent(seen) {
	return Object.keys(ANNOUNCED).filter(id => {
		const c = ANNOUNCED[id];
		if (c === 'always') return true;
		if (c === 'foe') return seen.foe;
		if (c === 'item') return seen.item;
		return c.weather ? !seen.weathers.has(c.weather) : !seen.terrains.has(c.terrain);
	});
}

const mayBeIllusion = name => Object.values(DEX.species.get(name).abilities || {}).includes('Illusion');

class EntryWatch {
	constructor(state) {
		this.st = state;
		this.entries = []; // the opponent's Pokémon whose entry lines are being read
	}

	_standing() {
		const sd = this.st.sides[this.st.me];
		return sd.active.map((k, pos) => this.st._at(sd, pos)).filter(m => m && m.onField && !m.fainted);
	}

	line(cmd, p) {
		const st = this.st;
		if (OVER.has(cmd)) this._close();
		if ((cmd === 'switch' || cmd === 'drag') && String(p[2]).startsWith(st.foe)) {
			const m = st._mon(p[2]);
			if (m) this.entries.push({m, foes: this._standing(), weathers: new Set([st.field.weather]), terrains: new Set([st.field.terrain])});
		} else if (cmd === '-weather') {
			for (const e of this.entries) e.weathers.add(st.field.weather);
		} else if (cmd === '-fieldstart') {
			for (const e of this.entries) e.terrains.add(st.field.terrain);
		}
	}

	_close() {
		const entries = this.entries;
		if (!entries.length) return;
		this.entries = [];
		const st = this.st;
		const foe = st.sides[st.foe];
		if (st.gasSeen || foe.sheet.some((set, k) => mayBeIllusion(set.species) && !(foe.mons.get(k) || {}).fainted)) return;
		const together = st.turn === 0 || st.afterUpkeep; // sent in at the same time as the viewer's own
		const now = this._standing();
		for (const e of entries) {
			if (e.m.fainted || !e.m.onField || e.m.ability) continue;
			const foes = together ? now : now.filter(m => e.foes.includes(m));
			const seen = {foe: foes.length > 0, item: foes.some(m => m.item), weathers: e.weathers, terrains: e.terrains};
			const out = silent(seen).filter(id => !e.m.ruledOut.includes(id));
			if (!out.length) continue;
			e.m.ruledOut = [...e.m.ruledOut, ...out];
			st.shownVersion++;
		}
	}
}

module.exports = {ANNOUNCED, EntryWatch, silent};
