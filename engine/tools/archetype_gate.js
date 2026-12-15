'use strict';
// Phase 4.17 gate: admits archetype teams one by one and records every rejection as a rewrite.
// Usage: node engine/tools/archetype_gate.js labels | submit <file> | status | finalize

const fs = require('node:fs');
const path = require('node:path');
const {Dex, Teams, TeamValidator, toID} = require('pokemon-showdown');
const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../src/config');
const {validateTeam} = require('../src/teams');
const A = require('../src/archetypes');

const ROOT = path.join(__dirname, '..', '..');
const RUN = path.join(ROOT, 'runs', 'phase-4-early', 'archetypes');
const HEADER = /^=== \[([^\]]*)\] (.*?) ===[ \t]*$/;
const KINDS = ['parse', 'pool', 'validator', 'duplicate']; // a rejected team counts once, under its first kind

/** Splits a writer's file into [{label, format, text, sets}]. Throws when there is no header. */
function parseExport(text) {
	const out = [];
	let cur = null;
	for (const line of text.split(/\r?\n/)) {
		const m = HEADER.exec(line);
		if (m) { cur = {format: m[1], label: m[2], lines: []}; out.push(cur); } else if (cur) cur.lines.push(line);
		else if (line.trim()) throw new Error('text before the first team header (=== [format] label ===)');
	}
	if (!out.length) throw new Error('no team header (=== [format] label ===) found');
	return out.map(t => ({label: t.label, format: t.format, sets: Teams.import(t.lines.join('\n')) || []}));
}

/** Problems with a label plan (empty list when fine). */
function checkLabels(labels) {
	const problems = [];
	if (!Array.isArray(labels) || labels.length !== 100) problems.push(`needs exactly 100 labels, has ${labels && labels.length}`);
	const pool = new Set(A.poolNames());
	const seen = new Map();
	for (const [i, l] of (labels || []).entries()) {
		if (typeof l.label !== 'string' || !l.label.trim()) problems.push(`entry ${i}: empty label`);
		else {
			const n = A.normalizeLabel(l.label);
			if (seen.has(n)) problems.push(`entry ${i}: label duplicate of entry ${seen.get(n)} after normalisation`);
			else seen.set(n, i);
		}
		if (typeof l.idea !== 'string' || !l.idea.trim()) problems.push(`entry ${i}: empty idea`);
		if (!Array.isArray(l.core) || l.core.length < 2 || l.core.length > 3) problems.push(`entry ${i}: core needs 2-3 species`);
		else for (const s of l.core) if (!pool.has(s)) problems.push(`entry ${i}: core species ${s} is not in the pool`);
	}
	return problems;
}

class Gate {
	/** @param {{labels: {label: string}[], ledger?: string}} o */
	constructor({labels, ledger = null}) {
		this.labels = labels;
		this.ledger = ledger;
		this.dex = Dex.forFormat(FORMAT_ID);
		this.validator = TeamValidator.get(FORMAT_ID);
		this.pool = new Set(A.poolNames());
		this.byNorm = new Map(labels.map(l => [A.normalizeLabel(l.label), l.label]));
		this.accepted = new Map(); // label -> stored sets
		this.rewrites = {validator: 0, pool: 0, duplicate: 0, parse: 0, total: 0};
		if (ledger && fs.existsSync(ledger)) this.replay(ledger);
	}

	replay(file) {
		for (const line of fs.readFileSync(file, 'utf8').split('\n').filter(Boolean)) {
			const r = JSON.parse(line);
			if (r.accepted) this.accepted.set(r.label, r.sets);
			else { this.rewrites[r.kind]++; this.rewrites.total++; }
		}
	}

	record(rec) {
		if (!rec.accepted) { this.rewrites[rec.kind]++; this.rewrites.total++; }
		if (this.ledger) fs.appendFileSync(this.ledger, `${JSON.stringify(rec)}\n`);
	}

	/** Checks every team in an export-format text; all problems of each team are recorded. */
	submitText(text, {writer = '?'} = {}) {
		let teams;
		try {
			teams = parseExport(text);
		} catch (e) {
			const rec = {writer, label: null, accepted: false, kind: 'parse', problems: [{kind: 'parse', message: e.message}]};
			this.record(rec);
			return [rec];
		}
		return teams.map(t => this.submitTeam(t, writer));
	}

	submitTeam(t, writer) {
		const problems = [];
		const add = (kind, message) => problems.push({kind, message});
		const planned = this.byNorm.get(A.normalizeLabel(t.label));
		if (!planned) add('parse', `label "${t.label}" is not a planned label`);
		else if (this.accepted.has(planned)) add('parse', `label "${planned}" is already accepted`);
		if (t.format !== FORMAT_ID) add('parse', `header format ${t.format} is not ${FORMAT_ID}`);
		if (t.sets.length !== 6) add('parse', `team has ${t.sets.length} Pokémon, needs 6`);
		let stored = null;
		if (!problems.length) {
			stored = t.sets.map(s => ({
				species: this.dex.species.get(s.species).name,
				item: s.item,
				ability: s.ability,
				moves: s.moves.map(m => this.dex.moves.get(m).exists ? this.dex.moves.get(m).name : m),
				nature: A.PLACEHOLDER.nature,
				evs: {...A.PLACEHOLDER.evs},
			}));
			for (const s of stored) {
				const sp = this.dex.species.get(s.species);
				if (!sp.exists || !this.pool.has(sp.name)) {
					const base = sp.exists && sp.isMega ? this.dex.species.get(sp.baseSpecies).name : null;
					add('pool', base && this.pool.has(base) ?
						`${s.species} is a Mega: write the base form ${base} and hold the stone` :
						`${s.species} is not one of the 100 pool species`);
				}
			}
			const r = validateTeam(stored.map(s => ({...s, level: 50})), this.validator);
			if (!r.ok) for (const p of r.problems) add('validator', p);
			const key = A.teamKey(stored);
			for (const [label, sets] of this.accepted) if (A.teamKey(sets) === key) add('duplicate', `same team as accepted "${label}"`);
		}
		const label = planned || t.label;
		const rec = {writer, label, accepted: problems.length === 0, problems};
		if (rec.accepted) { rec.sets = stored; this.accepted.set(label, stored); } else rec.kind = KINDS.find(k => problems.some(p => p.kind === k));
		this.record(rec);
		return rec;
	}

	/** Writes data/archetype-teams.json. Refuses unless exactly 100 teams are accepted. */
	finalize({out = A.TEAMS_FILE, prior = {}} = {}) {
		if (this.accepted.size !== 100 || this.labels.length !== 100) {
			throw new Error(`finalize needs exactly 100 accepted teams; have ${this.accepted.size} of ${this.labels.length}`);
		}
		const rewrites = {...this.rewrites};
		for (const [k, n] of Object.entries(prior)) { rewrites[k] += n; rewrites.total += n; }
		A.writeWithChecksum(out, {
			kind: 'vespasian-archetype-teams',
			version: 1,
			format: FORMAT_ID,
			showdown_commit: SHOWDOWN_COMMIT,
			stats_table_sha256: A.sha256(fs.readFileSync(A.STATS_TABLE)),
			spread_placeholder: A.PLACEHOLDER,
			writers: {model: 'Sonnet', count: 4},
			labels_swapped: 0,
			rewrites,
			teams: this.labels.map((l, index) => ({index, archetype: l.label, sets: this.accepted.get(l.label)})),
		});
	}
}

function main(argv) {
	const [cmd, arg] = argv;
	const labelsFile = path.join(RUN, 'labels.json');
	const labels = JSON.parse(fs.readFileSync(labelsFile, 'utf8'));
	const prior = fs.existsSync(path.join(RUN, 'prior-rewrites.json')) ? JSON.parse(fs.readFileSync(path.join(RUN, 'prior-rewrites.json'), 'utf8')) : {};
	const priorCounts = Object.fromEntries(['validator', 'pool', 'duplicate', 'parse'].map(k => [k, prior[k] || 0]));
	if (cmd === 'labels') {
		const p = checkLabels(labels);
		console.log(p.length ? p.join('\n') : 'labels ok: 100, distinct, cores in pool');
		process.exit(p.length ? 1 : 0);
	}
	const gate = new Gate({labels, ledger: path.join(RUN, 'ledger.jsonl')});
	if (cmd === 'submit') {
		const rs = gate.submitText(fs.readFileSync(arg, 'utf8'), {writer: path.basename(arg)});
		for (const r of rs) console.log(r.accepted ? `ok   ${r.label}` : `FAIL ${r.label}: ${r.problems.map(p => `${p.kind}: ${p.message}`).join(' | ')}`);
	} else if (cmd === 'finalize') {
		gate.finalize({prior: priorCounts});
		console.log('wrote data/archetype-teams.json');
	}
	console.log(`accepted ${gate.accepted.size}/100, gate rewrites ${JSON.stringify(gate.rewrites)}, prior (writer self-checks) ${JSON.stringify(priorCounts)}`);
}

module.exports = {parseExport, checkLabels, Gate};
if (require.main === module) main(process.argv.slice(2));
