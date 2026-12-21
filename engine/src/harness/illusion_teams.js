'use strict';
// TEST ONLY. Team pairs for the focused Illusion re-check of the 2026-12-20/21 leak fix (user decision 2026-12-21:
// "just limit to illusion tests only, limited focused test"; docs/decisions.md, "Path to launch: cuts to the formal
// schedule"). The leak fix changed what the state reader gives only while an opponent holds an Illusion user, so
// the re-check plays only games where a team holds one. Only Zoroark-Hisui (ability Illusion) can in the pool.
//
//   new IllusionPairs({seed, normal}).pair(gi) -> {p1, p2, forcedSide}
//     forcedSide is p1 for even gi, p2 for odd gi. That side's team comes from a Teams3 of its own (seeded from
//     `seed`) whose generator draws are kept only when they hold an Illusion user; spreads, validation and every
//     other step are Teams3's, unchanged. The other side's team is `normal.next()`: the harness's own source, drawn
//     exactly as without this option (so it may hold an Illusion user too: counted in stats.bothSides).
//   bringIllusion(bot, team) -> a bot that, at team preview, chooses only among the options bringing the team's
//     Illusion user (the leak fix reads the log only while the Illusion user is in the battle); every other
//     decision, and its choice among those options, is the bot's own. Used for the forced side.
//   illusionEvents(battle) -> per game, from the battle log (public lines): Illusion sides, the Illusion user
//     took the field, Illusion broken ('|replace|' naming it), lines showing it as itself, disguised faints (it
//     fainted and no '|faint|' line named it), imitated Pokémon shown back after a disguised faint
//   new IllusionEvents(): .step(battle) after each decision round counts stays that start disguised (live state:
//     the Illusion user active with `illusion` set); .end(battle) adds the game's illusionEvents; .counts

const {Teams3} = require('../calc/teams3');

const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const isIllusionSet = set => !!set && toID(set.ability) === 'illusion';
const holdsIllusion = team => team.some(isIllusionSet);
const MAX_RAW_DRAWS = 200000;

class IllusionPairs {
	constructor({seed, normal}) {
		if (!Number.isFinite(seed)) throw new Error('IllusionPairs needs a numeric seed');
		if (!normal) throw new Error('IllusionPairs needs the harness\'s own team source');
		this.normal = normal;
		this.forced = new Teams3({seed: (seed ^ 0x1d1c5e0d) >>> 0});
		this.stats = {pairs: 0, forcedP1: 0, forcedP2: 0, bothSides: 0, rawDraws: 0, rawWithIllusion: 0};
		const gen = this.forced.generator;
		const draw = gen.getTeam.bind(gen);
		gen.getTeam = (...a) => {
			for (let i = 0; i < MAX_RAW_DRAWS; i++) {
				const t = draw(...a);
				this.stats.rawDraws++;
				if (holdsIllusion(t)) {
					this.stats.rawWithIllusion++;
					return t;
				}
			}
			throw new Error(`IllusionPairs: no generator team with an Illusion user in ${MAX_RAW_DRAWS} draws`);
		};
	}

	pair(gi) {
		const forcedSide = gi % 2 === 0 ? 'p1' : 'p2';
		const forced = this.forced.next();
		if (!holdsIllusion(forced)) throw new Error('IllusionPairs: the validated team lost its Illusion user');
		const other = this.normal.next();
		this.stats.pairs++;
		this.stats[forcedSide === 'p1' ? 'forcedP1' : 'forcedP2']++;
		if (holdsIllusion(other)) this.stats.bothSides++;
		return forcedSide === 'p1' ? {p1: forced, p2: other, forcedSide} : {p1: other, p2: forced, forcedSide};
	}
}

function bringIllusion(bot, team) {
	const pos = team.findIndex(isIllusionSet) + 1; // preview positions are 1-based team positions
	return {
		decide(input) {
			if (pos > 0 && input.legal && input.legal.kind === 'preview') {
				const keep = input.legal.actions.filter(a => a.bring && a.bring.includes(pos));
				if (keep.length) input = {...input, legal: {...input.legal, actions: keep}};
			}
			return bot.decide(input);
		},
	};
}

/** The public lines of a battle log (the secret copy after '|split|<side>' left out). */
function publicLines(log) {
	const out = [];
	for (let i = 0; i < log.length; i++) {
		if (log[i].startsWith('|split|')) { i++; continue; } // the next line is the secret one; the public one follows
		out.push(log[i]);
	}
	return out;
}

function sideMons(battle, s) {
	return (battle[s] && battle[s].pokemon) || [];
}

function illusionEvents(battle) {
	const e = {sides: 0, tookField: 0, broken: 0, shownAsItself: 0, disguisedFaints: 0, shownBack: 0};
	const lines = publicLines(battle.log || []).map(l => l.split('|'));
	for (const s of ['p1', 'p2']) {
		const u = sideMons(battle, s).find(p => isIllusionSet(p.set));
		if (!u) continue;
		e.sides++;
		if (u.previouslySwitchedIn > 0 || u.fainted) e.tookField++;
		const named = [];
		for (const parts of lines) {
			const tag = parts[1];
			if (!['switch', 'drag', 'replace', 'faint'].includes(tag)) continue;
			const ident = parts[2] || '';
			if (!ident.startsWith(s)) continue;
			named.push({tag, name: ident.slice(ident.indexOf(': ') + 2)});
		}
		for (const x of named) {
			if (x.name !== u.name) continue;
			if (x.tag === 'replace') e.broken++;
			if (x.tag !== 'faint') e.shownAsItself++;
		}
		const disguisedFaint = !!u.fainted && !named.some(x => x.tag === 'faint' && x.name === u.name);
		if (!disguisedFaint) continue;
		e.disguisedFaints++;
		// the Pokémon shown fainting in its place: shown back onto the field later
		const faintAt = new Map();
		named.forEach((x, i) => { if (x.tag === 'faint' && x.name !== u.name && !faintAt.has(x.name)) faintAt.set(x.name, i); });
		for (const [name, i] of faintAt) {
			if (named.slice(i + 1).some(x => x.tag !== 'faint' && x.name === name)) e.shownBack++;
		}
	}
	return e;
}

class IllusionEvents {
	constructor() {
		this.counts = {games: 0, sides: 0, tookField: 0, disguisedSwitchIns: 0, broken: 0, shownAsItself: 0,
			disguisedFaints: 0, shownBack: 0, gamesWithDisguisedSwitchIn: 0, gamesWithBroken: 0,
			gamesWithDisguisedFaint: 0, gamesWithShownBack: 0};
		this.stay = new Map(); // Illusion user -> in a stay already counted (or one that began undisguised)
		this.gameSwitchIns = 0;
	}

	step(battle) {
		for (const s of ['p1', 'p2']) {
			for (const p of sideMons(battle, s)) {
				if (!isIllusionSet(p.set)) continue;
				if (!p.isActive) { this.stay.delete(p); continue; }
				if (this.stay.has(p)) continue;
				this.stay.set(p, true);
				if (p.illusion) { this.counts.disguisedSwitchIns++; this.gameSwitchIns++; }
			}
		}
	}

	end(battle) {
		const e = illusionEvents(battle);
		this.counts.games++;
		for (const k of Object.keys(e)) this.counts[k] += e[k];
		if (this.gameSwitchIns) this.counts.gamesWithDisguisedSwitchIn++;
		if (e.broken) this.counts.gamesWithBroken++;
		if (e.disguisedFaints) this.counts.gamesWithDisguisedFaint++;
		if (e.shownBack) this.counts.gamesWithShownBack++;
		this.stay = new Map();
		this.gameSwitchIns = 0;
		return e;
	}
}

module.exports = {IllusionPairs, IllusionEvents, bringIllusion, illusionEvents, publicLines, holdsIllusion, isIllusionSet};
