#!/usr/bin/env node
// Phase 0 investigation 0.3 (throwaway): show exactly how Mega Evolution appears to a player.
// A fixed battle in which p1 leads two Mega Stone holders. Prints: the move request with canMegaEvo,
// the engine's answer to choosing mega for BOTH actives in one turn, the accepted choice string,
// what each side's log shows, and the next request (after the Mega Evolution).
// Usage: node tools/phase0/mechanic_probe.js <outFile.json> [formatid]
'use strict';

const fs = require('fs');
const {Battle, Teams, TeamValidator} = require('pokemon-showdown');

const out = process.argv[2] || 'runs/phase-0/results/0.3-probe.json';
const formatid = process.argv[3] || 'gen9championsvgc2026regmd';
const sp = (hp, atk, def, spa, spd, spe) => ({hp, atk, def, spa, spd, spe});
const iv = sp(31, 31, 31, 31, 31, 31);
const team1 = [
	{species: 'Charizard', item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Air Slash', 'Solar Beam'], nature: 'Timid', evs: sp(2, 0, 0, 32, 0, 32)},
	{species: 'Glimmora', item: 'Glimmoranite', ability: 'Toxic Debris', moves: ['Power Gem', 'Protect', 'Earth Power', 'Sludge Bomb'], nature: 'Modest', evs: sp(32, 0, 0, 32, 2, 0)},
	{species: 'Garchomp', item: 'Sitrus Berry', ability: 'Rough Skin', moves: ['Earthquake', 'Protect', 'Dragon Claw', 'Rock Slide'], nature: 'Jolly', evs: sp(2, 32, 0, 0, 0, 32)},
	{species: 'Sylveon', item: 'Leftovers', ability: 'Pixilate', moves: ['Hyper Voice', 'Protect', 'Calm Mind', 'Quick Attack'], nature: 'Modest', evs: sp(32, 0, 2, 32, 0, 0)},
	{species: 'Gyarados', item: 'Mystic Water', ability: 'Intimidate', moves: ['Waterfall', 'Protect', 'Dragon Dance', 'Thunder Wave'], nature: 'Adamant', evs: sp(32, 32, 2, 0, 0, 0)},
	{species: 'Kingambit', item: 'Black Glasses', ability: 'Defiant', moves: ['Kowtow Cleave', 'Protect', 'Sucker Punch', 'Iron Head'], nature: 'Adamant', evs: sp(32, 32, 0, 0, 2, 0)},
].map(s => ({name: '', gender: '', ivs: iv, level: 50, ...s}));
const team2 = JSON.parse(JSON.stringify(team1)).map(s => s); // mirror team

const v = TeamValidator.get(formatid);
const problems = v.validateTeam(JSON.parse(JSON.stringify(team1)));
const result = {formatid, teamValidationProblems: problems, steps: []};
const pending = {p1: null, p2: null};
const errors = [];
const sideLogs = {p1: [], p2: [], spectator: []};
const b = new Battle({formatid, seed: [5, 5, 5, 5], send: (type, data) => {
	if (type === 'sideupdate') {
		const nl = data.indexOf('\n');
		const s = data.slice(0, nl);
		const body = data.slice(nl + 1);
		if (body.startsWith('|request|')) pending[s] = JSON.parse(body.slice(9));
		if (body.startsWith('|error|')) errors.push(`${s}: ${body.slice(7)}`);
	}
}});
b.setPlayer('p1', {name: 'P1', team: Teams.pack(team1)});
b.setPlayer('p2', {name: 'P2', team: Teams.pack(team2)});
b.sendUpdates();
b.choose('p1', 'team 1234');
b.choose('p2', 'team 3456');
b.sendUpdates();
result.steps.push({what: 'p1 first move request (both leads hold their Mega Stone)', request: pending.p1});
const okBoth = b.choose('p1', 'move 1 mega, move 1 2 mega');
result.steps.push({what: 'p1 chooses mega for BOTH actives in one turn', accepted: okBoth, errors: errors.splice(0)});
const okOne = b.choose('p1', 'move 2 mega, move 1 2');
result.steps.push({what: 'p1 chooses: Charizard Protect + mega, Glimmora Power Gem target 2', accepted: okOne, errors: errors.splice(0)});
const okSwitchMega = b.choose('p2', 'switch 3 mega, move 2');
result.steps.push({what: 'p2 tries "switch 3 mega" (mega attached to a switch)', accepted: okSwitchMega, errors: errors.splice(0)});
b.choose('p2', 'move 2, move 2');
b.sendUpdates();
result.steps.push({what: 'p1 next move request (after Mega Evolution)', request: pending.p1});
// what each player / spectators see of the turn (split lines resolved per viewer)
const full = b.log;
for (const viewer of ['p1', 'p2', 'spectator']) {
	const outLines = [];
	for (let i = 0; i < full.length; i++) {
		const l = full[i];
		if (l.startsWith('|split|')) {
			const owner = l.slice(7);
			outLines.push(viewer === owner ? full[i + 1] : full[i + 2]);
			i += 2;
			continue;
		}
		outLines.push(l);
	}
	const t1 = outLines.findIndex(l => l === '|turn|1');
	sideLogs[viewer] = outLines.slice(t1);
}
result.turn1LogByViewer = sideLogs;
result.charizardAfter = (() => {
	const p = b.sides[0].pokemon[0];
	return {species: p.species.name, ability: p.ability, item: p.item, types: p.getTypes(), storedStats: p.storedStats, maxhp: p.maxhp,
		setStatPoints: p.set.evs, nature: p.set.nature};
})();
fs.writeFileSync(out, JSON.stringify(result, null, 1));
console.log(JSON.stringify({validation: problems, steps: result.steps.map(s => ({what: s.what, accepted: s.accepted, errors: s.errors}))}, null, 1));
console.log(sideLogs.p2.slice(0, 25).join('\n'));
