'use strict';
// Phase 4.17: the archetype teams, and the gate that admits them. Written before the code.
// Row 4.17 (file checks): exactly 100 distinct teams, each with a Sonnet label, 0 species outside the
// pool, 100 of 100 pass the validator, committed with its checksum. Gate checks run on fixtures.
// The labels test reads the (git-ignored) label plan and steps aside once the teams file exists.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID, sameRules} = require('../src/config');
const {validateTeam} = require('../src/teams');

const ROOT = path.join(__dirname, '..', '..');
const TEAMS_FILE = path.join(ROOT, 'data', 'archetype-teams.json');
const LABELS_FILE = path.join(ROOT, 'runs', 'phase-4-early', 'archetypes', 'labels.json');

// A legal Reg M-D team of pool species (Hardy, 0 Stat Points: Serious with 0 is refused by the validator).
const SETS = [
	['Incineroar', 'Sitrus Berry', 'Intimidate', ['Fake Out', 'Flare Blitz', 'Parting Shot', 'Protect']],
	['Rillaboom', 'Miracle Seed', 'Grassy Surge', ['Fake Out', 'Grassy Glide', 'Wood Hammer', 'Protect']],
	['Charizard', 'Charizardite Y', 'Blaze', ['Heat Wave', 'Solar Beam', 'Weather Ball', 'Protect']],
	['Venusaur', 'Focus Sash', 'Chlorophyll', ['Sleep Powder', 'Sludge Bomb', 'Giga Drain', 'Protect']],
	['Whimsicott', 'Fairy Feather', 'Prankster', ['Tailwind', 'Moonblast', 'Encore', 'Protect']],
	['Torkoal', 'Charcoal', 'Drought', ['Eruption', 'Heat Wave', 'Helping Hand', 'Protect']],
];

function exportText(label, sets = SETS, nature = 'Hardy') {
	const body = sets.map(([sp, item, ab, mv]) =>
		`${sp} @ ${item}\nAbility: ${ab}\nLevel: 50\n${nature} Nature\n${mv.map(m => `- ${m}`).join('\n')}\n`);
	return `=== [${FORMAT_ID}] ${label} ===\n\n${body.join('\n')}`;
}
const variant = (i, move) => SETS.map((s, k) => (k === i ? [s[0], s[1], s[2], [s[3][0], s[3][1], s[3][2], move]] : s));
const LABELS = ['Alpha: Sun', 'Beta: Rain', 'Gamma: Sand'].map(label => ({label, idea: 'x', core: ['Incineroar', 'Rillaboom']}));

test('label normalisation: lower case, letters and digits only; near-duplicates collide', () => {
	const {normalizeLabel} = require('../src/archetypes');
	assert.equal(normalizeLabel('Sun: Charizard-Mega-Y + Venusaur'), 'suncharizardmegayvenusaur');
	assert.equal(normalizeLabel('  SUN - charizard mega y + venusaur!'), normalizeLabel('Sun: Charizard-Mega-Y + Venusaur'));
});

test('team key: ignores spreads, nature, set order, move order, level, gender and nicknames', () => {
	const {teamKey} = require('../src/archetypes');
	const {Teams} = require('pokemon-showdown');
	const a = Teams.import(exportText('A'));
	const b = Teams.import(exportText('A', SETS, 'Adamant')).reverse();
	for (const s of b) { s.moves.reverse(); s.level = 100; s.gender = 'F'; s.name = 'Nick'; s.evs.atk = 20; }
	assert.equal(teamKey(a), teamKey(b));
	assert.notEqual(teamKey(a), teamKey(Teams.import(exportText('A', variant(0, 'Knock Off')))));
});

test('checksum: load() accepts what writeWithChecksum wrote and refuses a tampered copy', () => {
	const {load, writeWithChecksum} = require('../src/archetypes');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'arch-'));
	const f = path.join(dir, 'archetype-teams.json');
	writeWithChecksum(f, {kind: 'vespasian-archetype-teams', teams: []}, {skipChecks: true});
	assert.match(fs.readFileSync(`${f}.sha256`, 'utf8'), /^[0-9a-f]{64} {2}archetype-teams\.json\n$/);
	assert.doesNotThrow(() => load(f, {skipChecks: true}));
	fs.writeFileSync(f, fs.readFileSync(f, 'utf8').replace('teams', 'teamz'));
	assert.throws(() => load(f, {skipChecks: true}), /checksum/i);
	fs.rmSync(dir, {recursive: true});
});

test('gate: export-format parsing with headers', () => {
	const {parseExport} = require('../tools/archetype_gate');
	const out = parseExport(exportText('Alpha: Sun') + '\n' + exportText('Beta: Rain', variant(1, 'Leech Seed')));
	assert.deepEqual(out.map(t => t.label), ['Alpha: Sun', 'Beta: Rain']);
	assert.deepEqual(out.map(t => t.sets.length), [6, 6]);
	assert.equal(out[0].sets[0].species, 'Incineroar');
	assert.throws(() => parseExport('Incineroar @ Sitrus Berry\n- Protect\n'), /header/i);
});

test('gate: labels must be exactly 100, distinct after normalisation, with a 2-3 species pool core', () => {
	const {checkLabels} = require('../tools/archetype_gate');
	const mk = n => Array.from({length: n}, (_, i) => ({label: `Plan ${i} x`, idea: 'y', core: ['Incineroar', 'Rillaboom']}));
	assert.deepEqual(checkLabels(mk(100)), []);
	assert.match(checkLabels(mk(99)).join(), /100/);
	const dup = mk(100); dup[5].label = 'PLAN 4  x!';
	assert.match(checkLabels(dup).join(), /distinct|duplicate/i);
	const bad = mk(100); bad[7].core = ['Incineroar', 'Pikachu'];
	assert.match(checkLabels(bad).join(), /pool/i);
	const one = mk(100); one[8].core = ['Incineroar'];
	assert.match(checkLabels(one).join(), /core/i);
	const empty = mk(100); empty[9].idea = '';
	assert.match(checkLabels(empty).join(), /idea/i);
});

test('gate: a valid team is accepted with the placeholder spread; its sets are stored canonically', () => {
	const {Gate} = require('../tools/archetype_gate');
	const {PLACEHOLDER} = require('../src/archetypes');
	const g = new Gate({labels: LABELS});
	const [r] = g.submitText(exportText('Alpha: Sun', SETS, 'Adamant'), {writer: 'w1'});
	assert.equal(r.accepted, true, JSON.stringify(r));
	assert.deepEqual(r.problems, []);
	const team = g.accepted.get('Alpha: Sun');
	assert.equal(team.length, 6);
	for (const s of team) {
		assert.equal(s.nature, PLACEHOLDER.nature);
		assert.deepEqual(s.evs, PLACEHOLDER.evs);
		assert.deepEqual(Object.keys(s).sort(), ['ability', 'evs', 'item', 'moves', 'nature', 'species']);
	}
	assert.equal(g.rewrites.total, 0);
});

test('gate: a non-pool species is refused as pool, and a Mega written as a species too', () => {
	const {Gate} = require('../tools/archetype_gate');
	const g = new Gate({labels: LABELS});
	const notPool = SETS.map((s, i) => (i === 0 ? ['Pikachu', 'Light Ball', 'Static', ['Thunderbolt', 'Protect', 'Surf', 'Fake Out']] : s));
	const [r1] = g.submitText(exportText('Alpha: Sun', notPool), {writer: 'w1'});
	assert.equal(r1.accepted, false);
	assert.ok(r1.problems.some(p => p.kind === 'pool' && /Pikachu/.test(p.message)), JSON.stringify(r1.problems));
	const mega = SETS.map((s, i) => (i === 2 ? ['Charizard-Mega-Y', 'Charizardite Y', 'Drought', s[3]] : s));
	const [r2] = g.submitText(exportText('Beta: Rain', mega), {writer: 'w1'});
	assert.equal(r2.accepted, false);
	assert.ok(r2.problems.some(p => p.kind === 'pool' && /base form/i.test(p.message)), JSON.stringify(r2.problems));
	assert.equal(g.rewrites.pool, 2);
});

test('gate: an illegal move is refused as validator and counted as a rewrite; a fixed resubmission passes', () => {
	const {Gate} = require('../tools/archetype_gate');
	const g = new Gate({labels: LABELS});
	const [bad] = g.submitText(exportText('Alpha: Sun', variant(0, 'Surf')), {writer: 'w1'});
	assert.equal(bad.accepted, false);
	assert.ok(bad.problems.some(p => p.kind === 'validator' && /Surf/.test(p.message)), JSON.stringify(bad.problems));
	assert.equal(g.rewrites.validator, 1);
	assert.equal(g.rewrites.total, 1);
	assert.equal(g.accepted.size, 0);
	const [good] = g.submitText(exportText('Alpha: Sun'), {writer: 'w1'});
	assert.equal(good.accepted, true);
	assert.equal(g.rewrites.total, 1);
});

test('gate: a copy of an accepted team is refused as duplicate (spreads and order do not count)', () => {
	const {Gate} = require('../tools/archetype_gate');
	const g = new Gate({labels: LABELS});
	assert.equal(g.submitText(exportText('Alpha: Sun'), {writer: 'w1'})[0].accepted, true);
	const copy = SETS.slice().reverse().map(([sp, item, ab, mv]) => [sp, item, ab, mv.slice().reverse()]);
	const [r] = g.submitText(exportText('Beta: Rain', copy, 'Adamant'), {writer: 'w2'});
	assert.equal(r.accepted, false);
	assert.ok(r.problems.some(p => p.kind === 'duplicate' && /Alpha: Sun/.test(p.message)), JSON.stringify(r.problems));
	assert.equal(g.rewrites.duplicate, 1);
});

test('gate: unknown label, already-accepted label and unparseable text are refused as parse', () => {
	const {Gate} = require('../tools/archetype_gate');
	const g = new Gate({labels: LABELS});
	assert.equal(g.submitText(exportText('Not planned'), {writer: 'w1'})[0].problems[0].kind, 'parse');
	assert.equal(g.submitText(exportText('Alpha: Sun'), {writer: 'w1'})[0].accepted, true);
	assert.equal(g.submitText(exportText('Alpha: Sun', variant(0, 'Knock Off')), {writer: 'w1'})[0].problems[0].kind, 'parse');
	const five = `=== [${FORMAT_ID}] Beta: Rain ===\n\n` + exportText('x').split('\n\n').slice(1, 6).join('\n\n');
	assert.equal(g.submitText(five, {writer: 'w1'})[0].problems[0].kind, 'parse');
	assert.equal(g.rewrites.parse, 3);
	assert.equal(g.rewrites.total, 3);
});

test('gate: all problems of a team are recorded, not only the first', () => {
	const {Gate} = require('../tools/archetype_gate');
	const g = new Gate({labels: LABELS});
	const both = SETS.map((s, i) => (i === 0 ? ['Pikachu', 'Light Ball', 'Static', ['Surf', 'Protect', 'Fake Out', 'Thunderbolt']] : s));
	const kinds = new Set(g.submitText(exportText('Alpha: Sun', both), {writer: 'w1'})[0].problems.map(p => p.kind));
	assert.ok(kinds.has('pool'));
});

test('gate: finalize refuses a ledger with fewer than 100 accepted teams', () => {
	const {Gate} = require('../tools/archetype_gate');
	const g = new Gate({labels: LABELS});
	g.submitText(exportText('Alpha: Sun'), {writer: 'w1'});
	const out = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'arch-')), 'archetype-teams.json');
	assert.throws(() => g.finalize({out}), /100/);
	assert.equal(fs.existsSync(out), false);
});

test('gate: the ledger gets one line per submitted team', () => {
	const {Gate} = require('../tools/archetype_gate');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'arch-'));
	const g = new Gate({labels: LABELS, ledger: path.join(dir, 'ledger.jsonl')});
	g.submitText(exportText('Alpha: Sun', variant(0, 'Surf')), {writer: 'w1'});
	g.submitText(exportText('Alpha: Sun'), {writer: 'w1'});
	const lines = fs.readFileSync(path.join(dir, 'ledger.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
	assert.equal(lines.length, 2);
	assert.deepEqual(lines.map(l => l.accepted), [false, true]);
	assert.equal(lines[0].label, 'Alpha: Sun');
	fs.rmSync(dir, {recursive: true});
});

test('brief: lists all 100 pool entries; legal moves of 3 species equal checkCanLearn; names the format', () => {
	const {buildBrief} = require('../tools/archetype_brief');
	const {poolNames} = require('../src/archetypes');
	const brief = buildBrief();
	const pool = poolNames();
	assert.equal(pool.length, 100);
	assert.equal(brief.entries.length, 100);
	assert.deepEqual(brief.entries.map(e => e.species), pool);
	assert.ok(brief.rules.includes(FORMAT_ID));
	const v = TeamValidator.get(FORMAT_ID);
	const {Dex} = require('pokemon-showdown');
	const dex = Dex.forFormat(FORMAT_ID);
	for (const name of ['Incineroar', 'Torkoal', 'Indeedee-F']) {
		const sp = dex.species.get(name);
		const expected = dex.moves.all().filter(m => m.exists && !m.isNonstandard &&
			!v.checkCanLearn(m, sp, v.allSources(sp), {species: sp.name, moves: []})).map(m => m.name).sort();
		const got = brief.entries.find(e => e.species === name).moves.slice().sort();
		assert.deepEqual(got, expected, name);
	}
});

// ---- the data file ----

test('labels: 100 planned archetypes, distinct, each with a one-line idea and a 2-3 species pool core', {
	skip: fs.existsSync(TEAMS_FILE) && 'the teams file carries the labels now',
}, () => {
	const {checkLabels} = require('../tools/archetype_gate');
	const labels = JSON.parse(fs.readFileSync(LABELS_FILE, 'utf8'));
	assert.deepEqual(checkLabels(labels), []);
	assert.equal(labels.length, 100);
	const cores = new Set(labels.map(l => [...l.core].sort().join('|')));
	assert.equal(cores.size, 100, 'no two archetypes share the same core');
	for (const l of labels) assert.ok(!l.idea.includes('\n'), `${l.label}: idea is one line`);
});

test('data file: checksum, 100 teams, labels, pool, validator, distinct, placeholder spreads, provenance', () => {
	const {load, teamKey, normalizeLabel, poolNames, PLACEHOLDER} = require('../src/archetypes');
	assert.ok(fs.existsSync(TEAMS_FILE), 'data/archetype-teams.json is committed');
	assert.ok(fs.existsSync(`${TEAMS_FILE}.sha256`), 'its checksum file is committed');
	const f = load(TEAMS_FILE);
	assert.equal(f.teams.length, 100);
	assert.deepEqual(f.teams.map(t => t.index), Array.from({length: 100}, (_, i) => i));
	const norm = new Set();
	for (const t of f.teams) {
		assert.ok(typeof t.archetype === 'string' && t.archetype.trim(), `team ${t.index} has an archetype label`);
		norm.add(normalizeLabel(t.archetype));
	}
	assert.equal(norm.size, 100, 'labels distinct after normalisation');
	const pool = new Set(poolNames());
	const v = TeamValidator.get(FORMAT_ID);
	const keys = new Set();
	let valid = 0;
	for (const t of f.teams) {
		assert.equal(t.sets.length, 6);
		for (const s of t.sets) {
			assert.ok(pool.has(s.species), `team ${t.index}: ${s.species} is not a pool species`);
			assert.ok(!/-Mega/.test(s.species), `team ${t.index}: Mega written as a species`);
			assert.equal(s.nature, PLACEHOLDER.nature);
			assert.deepEqual(s.evs, PLACEHOLDER.evs);
		}
		if (validateTeam(t.sets.map(s => ({...s, level: 50})), v).ok) valid++;
		keys.add(teamKey(t.sets));
	}
	assert.equal(valid, 100, '100 of 100 teams pass the validator');
	assert.equal(keys.size, 100, '100 distinct team keys');
	assert.equal(f.format, FORMAT_ID);
	assert.ok(sameRules(f.showdown_commit));
	const r = f.rewrites;
	for (const k of ['validator', 'pool', 'duplicate', 'parse', 'total']) assert.ok(Number.isInteger(r[k]) && r[k] >= 0, k);
	assert.equal(r.validator + r.pool + r.duplicate + r.parse, r.total);
	assert.deepEqual(f.spread_placeholder, PLACEHOLDER);
});
