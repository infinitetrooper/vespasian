'use strict';
// TEST MACHINERY (not the fact path). The scenario suite of check 3.1 (3.1a, 3.1d, 3.17b): one JSON file per
// scenario in calc/scenarios/<category>/<name>.json. Speed scenarios (calc/scenarios/speed/) and narrowing
// scenarios (calc/scenarios/narrowing/) are separate suites with their own units.
//
// A damage scenario file:
//   {name, category, description,
//    setup: {seed, p1, p2, steps}              the battle, built again by engine/src/calc/gen/situation.js
//    attacker, target, move, hit,              the attack ('p1a' -> 'p2b', a move id, the hit number)
//    request: {attacker, target, move, hit},   the same, as the coverage check reads it
//    input,                                    the state reader's output for the attacker's player, true spreads
//                                              known (Game.factInput(side, {trueSpreads: true}))
//    packed: {input: [int...], request: [int...]}   pack.js's ints, exactly as the binding receives them (the Rust
//                                              tests, 3.17b; every string is in the dictionary)
//    expected: {kind, rolls, critRolls, dealt, critDealt, typeMod, accuracy, handlers}
//                                              from the reference (Showdown's own damage function on a copy), never
//                                              typed by hand}
// Files are written by engine/tools/calc_scenarios.js. Every mismatch the differential run (3.14) or the
// real-game run (3.2) finds is added as a named scenario and stays.
//
//   CATEGORIES                  the plan's list for 3.1
//   loadAll(dir = calc/scenarios) -> scenario[]  (from the top folder, speed/ and narrowing/ are left out)
//   rebuild(scenario) -> {game, battle, attacker, target, move, hit}
//   makeScenario({name, category, description, setup, attacker, target, move, hit}) -> a scenario file's object
//   scenarioPath(scenario) -> its file;  writeScenario(scenario) -> the path written;  format(scenario) -> text

const fs = require('node:fs');
const path = require('node:path');
const pack = require('./pack');
const {buildSituation} = require('./gen/situation');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const DIR = path.join(ROOT, 'calc/scenarios');
const SEPARATE_SUITES = new Set(['speed', 'narrowing']);

const CATEGORIES = [
	'damage_items', 'damage_abilities', 'weather', 'terrain', 'screens', 'spread_reduction', 'critical_hits',
	'stab', 'burn', 'boosts', 'ally_support', 'multi_hit', 'fixed_damage', 'stat_dependent', 'type_immunities',
];

function loadAll(dir = DIR) {
	const out = [];
	if (!fs.existsSync(dir)) return out;
	const top = path.resolve(dir);
	(function walk(d) {
		for (const name of fs.readdirSync(d).sort()) {
			const p = path.join(d, name);
			if (fs.statSync(p).isDirectory()) {
				if (path.resolve(d) === top && top === path.resolve(DIR) && SEPARATE_SUITES.has(name)) continue;
				walk(p);
			} else if (name.endsWith('.json')) {
				out.push(JSON.parse(fs.readFileSync(p, 'utf8')));
			}
		}
	})(dir);
	return out;
}

function rebuild(scenario) {
	const {game, battle} = buildSituation(scenario.setup);
	return {game, battle, attacker: scenario.attacker, target: scenario.target, move: scenario.move,
		hit: scenario.hit || 1};
}

const NAME_RE = /^[a-z0-9][a-z0-9_]*$/;

/** A scenario file's object: the battle is built, read, packed and run through the reference. */
function makeScenario({name, category, description = '', setup, attacker, target, move, hit = 1}) {
	if (!NAME_RE.test(name)) throw new Error(`scenario name ${JSON.stringify(name)}: lower case, digits and _ only`);
	if (!CATEGORIES.includes(category)) throw new Error(`scenario ${name}: unknown category ${category}`);
	const {Reference} = require('../reference/damage');
	const {game, battle} = buildSituation(setup);
	const before = JSON.stringify(battle.toJSON());
	const ref = new Reference(battle).damage({attacker, target, move, hit});
	if (ref.otherRandom) throw new Error(`scenario ${name}: Showdown drew ${ref.otherRandom} other random numbers`);
	if (ref.kind === 'mixed') throw new Error(`scenario ${name}: the reference gave mixed results`);
	const input = game.factInput(attacker.slice(0, 2), {trueSpreads: true});
	if (JSON.stringify(battle.toJSON()) !== before) throw new Error(`scenario ${name}: the battle changed while it was read`);
	const packed = pack.packState(input);
	if (packed.strings.length) throw new Error(`scenario ${name}: strings outside the dictionary: ${packed.strings.join(', ')}`);
	const request = {attacker, target, move, hit};
	const req = pack.packRequest(request, packed);
	if (packed.strings.length) throw new Error(`scenario ${name}: the move ${move} is not in the dictionary`);
	return {
		name, category, description, setup, attacker, target, move, hit, request,
		input,
		packed: {input: Array.from(packed.ints), request: Array.from(req)},
		expected: {kind: ref.kind, rolls: ref.rolls, critRolls: ref.critRolls, dealt: ref.dealt, critDealt: ref.critDealt,
			typeMod: ref.typeMod, accuracy: ref.accuracy, handlers: ref.handlers},
	};
}

function scenarioPath(scenario, dir = DIR) {
	return path.join(dir, scenario.category, `${scenario.name}.json`);
}

/** The file text: readable top-level fields, the big input and packed arrays on one line each. */
function format(scenario) {
	const lines = ['{'];
	const keys = Object.keys(scenario);
	keys.forEach((k, i) => {
		const v = scenario[k];
		const compact = ['input', 'packed', 'setup'].includes(k);
		let text;
		if (compact || v === null || typeof v !== 'object') text = JSON.stringify(v);
		else {
			const inner = Object.entries(v).map(([a, b]) => `  ${JSON.stringify(a)}: ${JSON.stringify(b)}`);
			text = `{\n${inner.join(',\n')}\n }`;
		}
		lines.push(` ${JSON.stringify(k)}: ${text}${i < keys.length - 1 ? ',' : ''}`);
	});
	lines.push('}');
	return `${lines.join('\n')}\n`;
}

function writeScenario(scenario, dir = DIR) {
	const p = scenarioPath(scenario, dir);
	fs.mkdirSync(path.dirname(p), {recursive: true});
	fs.writeFileSync(p, format(scenario));
	return p;
}

module.exports = {CATEGORIES, loadAll, rebuild, makeScenario, scenarioPath, writeScenario, format, DIR};
