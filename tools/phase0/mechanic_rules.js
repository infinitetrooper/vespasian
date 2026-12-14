#!/usr/bin/env node
// Phase 0 investigation 0.3 (throwaway): read which battle mechanic the Champions VGC formats allow,
// from Showdown's own format/rule/mod/item data (not from game logs), and check that games logged by
// mechanic_games.js replay exactly from their logged seed, teams and choice strings.
//
// Usage: node tools/phase0/mechanic_rules.js <outDir> <gamesDir> <format> [<format> ...]
'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const {Battle, Teams, Dex} = require('pokemon-showdown');
const {buildPools, randomTeam, PRNG} = require('./champions_teams');

const outDir = process.argv[2] || 'runs/phase-0/results';
const gamesDir = process.argv[3] || 'runs/phase-0/mechanic';
const formats = process.argv.slice(4).length ? process.argv.slice(4) :
	['gen9championsvgc2026regmd', 'gen9championsvgc2026regmc'];
fs.mkdirSync(outDir, {recursive: true});

// Rules that switch a mechanic on/off or limit it, anywhere in Showdown's rulesets.
const MECHANIC_RULES = ['terastalclause', 'dynamaxclause', 'zmoveclause', 'megarayquazaclause', 'megaclause',
	'onemegaclause', 'teratypepreview', 'terapagosterastallizationclause', 'mixandmega', 'bonustypemod',
	'nomegaclause'];

function legalItemCount(pools, pred) {
	const {dex, validator, species} = pools;
	const res = {total: 0, legal: [], illegalExamples: []};
	for (const it of dex.items.all()) {
		if (!it.exists || !pred(it)) continue;
		res.total++;
		// try every species that is allowed to use it (itemUser), else a generic legal species
		const holders = it.itemUser ? species.filter(s => it.itemUser.includes(s.name)) : species.slice(0, 1);
		const okFor = holders.find(s => !validator.validateSet({name: '', species: s.name, item: it.name,
			ability: s.abilities[0], moves: [s.moves[0]], nature: 'Hardy', gender: '',
			evs: {hp: 32, atk: 32, def: 2, spa: 0, spd: 0, spe: 0},
			ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50}, {}));
		if (okFor) res.legal.push(it.name);
		else if (res.illegalExamples.length < 5) res.illegalExamples.push(it.name);
	}
	return res;
}

function readRules(formatid) {
	const format = Dex.formats.get(formatid, true);
	const rt = Dex.formats.getRuleTable(format);
	const dex = Dex.forFormat(format);
	const rules = [...rt.keys()].map(k => {
		const id = k.replace(/^[+\-!*]/, '');
		const r = dex.formats.get(id);
		return {rule: k, name: r.exists ? r.name : k, desc: r.exists ? (r.desc || '') : '', value: rt.get(k) || ''};
	});
	const mechanicRulesPresent = MECHANIC_RULES.filter(r => rt.has(r) || rt.has(`!${r}`));
	const pools = buildPools(formatid);
	const items = {
		megaStones: legalItemCount(pools, it => !!it.megaStone),
		zCrystals: legalItemCount(pools, it => !!it.zMove),
		primalOrbs: legalItemCount(pools, it => !!it.isPrimalOrb),
	};
	// Ask the engine's own mechanic gates for every Pokemon in 100 battles of random legal teams (1,200 Pokemon).
	const prng = new PRNG([3, 3, 3, 3]);
	const gate = {pokemonChecked: 0, canMegaEvo: 0, canMegaEvoX: 0, canMegaEvoY: 0, canUltraBurst: 0,
		canTerastallize: 0, canZMove: 0, canDynamaxNow: 0, megaWithoutStone: 0, stoneWithoutMega: 0};
	for (let i = 0; i < 100; i++) {
		const t1 = randomTeam(pools, prng).team;
		const t2 = randomTeam(pools, prng).team;
		const b = new Battle({formatid, seed: [9, 9, 9, i + 1]});
		b.setPlayer('p1', {name: 'a', team: Teams.pack(t1)});
		b.setPlayer('p2', {name: 'b', team: Teams.pack(t2)});
		for (const side of b.sides) {
			gate.canDynamaxNow += side.canDynamaxNow() ? 1 : 0;
			for (const p of side.pokemon) {
				gate.pokemonChecked++;
				const holdsStone = !!b.dex.items.get(p.set.item).megaStone;
				if (p.canMegaEvo) gate.canMegaEvo++;
				if (p.canMegaEvoX) gate.canMegaEvoX++;
				if (p.canMegaEvoY) gate.canMegaEvoY++;
				if (p.canUltraBurst) gate.canUltraBurst++;
				if (p.canTerastallize) gate.canTerastallize++;
				if (b.actions.canZMove(p)) gate.canZMove++;
				if (p.canMegaEvo && !holdsStone) gate.megaWithoutStone++;
				if (!p.canMegaEvo && holdsStone) gate.stoneWithoutMega++;
			}
		}
		b.destroy();
	}
	// the mod's own override of the Tera gate (does it return null for everyone?)
	const modTera = dex.data.Scripts.actions && dex.data.Scripts.actions.canTerastallize;
	return {
		formatid, name: format.name, mod: format.mod, gen: dex.gen, gameType: format.gameType,
		ruleset: format.ruleset, banlist: format.banlist, rules,
		evLimit: rt.evLimit, pickedTeamSize: rt.pickedTeamSize, adjustLevel: rt.adjustLevel,
		mechanicRulesPresent,
		modOverrides: {
			canTerastallize: modTera ? modTera.toString().replace(/\s+/g, ' ') : null,
			canMegaEvo: !!(dex.data.Scripts.actions && dex.data.Scripts.actions.canMegaEvo),
		},
		items: {
			megaStones: {total: items.megaStones.total, legal: items.megaStones.legal.length, legalList: items.megaStones.legal},
			zCrystals: {total: items.zCrystals.total, legal: items.zCrystals.legal.length, legalList: items.zCrystals.legal},
			primalOrbs: {total: items.primalOrbs.total, legal: items.primalOrbs.legal.length, legalList: items.primalOrbs.legal},
		},
		megaCapableSpecies: Object.keys(pools.megaStones).length,
		megaStoneMap: pools.megaStones,
		engineGates: gate,
	};
}

/** Replays a logged game from its seed, packed teams and the exact choice strings sent (incl. rejected). */
function replay(rec) {
	const b = new Battle({formatid: rec.formatid, seed: rec.seed});
	b.setPlayer('p1', {name: 'P1', team: rec.teams[0]});
	b.setPlayer('p2', {name: 'P2', team: rec.teams[1]});
	for (const c of rec.choices) {
		const sp = c.indexOf(' ');
		b.choose(c.slice(0, sp), c.slice(sp + 1));
	}
	const lines = b.log;
	const hash = crypto.createHash('sha256').update(lines.filter(l => !l.startsWith('|t:|')).join('\n')).digest('hex');
	const win = lines.find(l => l.startsWith('|win|'));
	const megas = lines.filter(l => l.startsWith('|-mega|')).length;
	return {winner: win ? win.split('|')[2] : null, turns: b.turn, megas, logHash: hash};
}

(async () => {
	const result = {formats: {}, replay: {}};
	for (const f of formats) {
		result.formats[f] = readRules(f);
		const g = result.formats[f].engineGates;
		console.log(`${f}: mod=${result.formats[f].mod} gen=${result.formats[f].gen} mechanicRules=${JSON.stringify(result.formats[f].mechanicRulesPresent)} ` +
			`megaStones legal ${result.formats[f].items.megaStones.legal}/${result.formats[f].items.megaStones.total} ` +
			`z ${result.formats[f].items.zCrystals.legal}/${result.formats[f].items.zCrystals.total} ` +
			`primal ${result.formats[f].items.primalOrbs.legal}/${result.formats[f].items.primalOrbs.total} gates=${JSON.stringify(g)}`);
		// replay check: first 100 games of the logged run
		const file = path.join(gamesDir, `${f}.games.jsonl`);
		if (!fs.existsSync(file)) continue;
		const recs = fs.readFileSync(file, 'utf8').trim().split('\n').slice(0, 100).map(l => JSON.parse(l));
		let same = 0;
		const diffs = [];
		for (const r of recs) {
			// megas in the record exclude the secret copy of split lines; -mega is never split
			const rp = replay(r);
			const ok = rp.logHash === r.logHash && rp.winner === r.winner && rp.turns === r.turns && rp.megas === (r.events.mega || 0);
			if (ok) same++; else diffs.push({game: r.game, logged: {winner: r.winner, turns: r.turns, megas: r.events.mega || 0}, replay: rp});
		}
		result.replay[f] = {replayed: recs.length, identical: same, diffs};
		console.log(`  replay: ${same}/${recs.length} identical (full log hash, winner, turns, mega count)`);
	}
	fs.writeFileSync(path.join(outDir, '0.3-rules.json'), JSON.stringify(result, null, 1));
})().catch(e => { console.error(e); process.exit(1); });
