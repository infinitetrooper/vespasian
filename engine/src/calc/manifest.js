'use strict';
// The calculator's tie to the pinned Showdown (check 3.19; decisions.md, "Phase 3 manifest files").
//
// Two files:
//   calc/data/sources.json  the port list: {showdown_commit, files: {relPath: sha256}}, every Showdown source file
//                           the calculator was ported from (the core formula, the speed code, the data it was
//                           generated from, and the file of every ported handler-table row). Written by
//                           engine/tools/calc_gen.js. The Phase 3 harnesses ('verify' mode) require the installed
//                           Showdown to match it.
//   calc/manifest.json      {showdown_commit, files, build_hash, verify_run_seed, written}: written only by
//                           `verify phase-3 --write-manifest` after a passing formal run of every check on the
//                           current build (vespasian/calc/manifest.py refuses otherwise, 3.19c), or by
//                           `verify.phase3_focused write-manifest` from the focused re-check the user approved on
//                           2026-12-22 (vespasian/calc/focused.py; it adds focused_recheck). Production workers
//                           ('production' mode) require it to match the installed Showdown and the addon's build.
//
//   showdownState(files, {showdownDir?}) -> {showdown_commit, files: {relPath: sha256 | null}}   of the installed
//       Showdown (null: the file does not exist)
//   checkManifest({manifest, showdownDir?, buildHash?}) -> {ok, reasons: string[]}   every difference is a reason
//       naming what differs: the commit, each file (missing or changed checksum), the build hash
//   SOURCES_PATH, MANIFEST_PATH, SHOWDOWN_DIR, sha256File(path)

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {installedShowdownCommit} = require('../format');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const SOURCES_PATH = path.join(ROOT, 'calc/data/sources.json');
const MANIFEST_PATH = path.join(ROOT, 'calc/manifest.json');
const SHOWDOWN_DIR = path.dirname(require.resolve('pokemon-showdown/package.json'));

function sha256File(p) {
	return crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
}

function showdownState(files, {showdownDir = SHOWDOWN_DIR} = {}) {
	const out = {};
	for (const rel of [...files].sort()) {
		const p = path.join(showdownDir, rel);
		out[rel] = fs.existsSync(p) && fs.statSync(p).isFile() ? sha256File(p) : null;
	}
	return {showdown_commit: installedShowdownCommit(ROOT), files: out};
}

function checkManifest({manifest, showdownDir = SHOWDOWN_DIR, buildHash = undefined} = {}) {
	const reasons = [];
	if (!manifest || typeof manifest !== 'object') return {ok: false, reasons: ['no manifest given']};
	if (typeof manifest.showdown_commit !== 'string' || !manifest.files || typeof manifest.files !== 'object' ||
		!Object.keys(manifest.files).length) {
		return {ok: false, reasons: ['the manifest has no Showdown commit or no file list']};
	}
	let installed = null;
	try {
		installed = installedShowdownCommit(ROOT);
	} catch (e) {
		reasons.push(`the installed Showdown commit could not be read: ${e.message}`);
	}
	if (installed !== null && installed !== manifest.showdown_commit) {
		reasons.push(`Showdown commit differs: installed ${installed}, the manifest says ${manifest.showdown_commit}`);
	}
	for (const rel of Object.keys(manifest.files).sort()) {
		const p = path.join(showdownDir, rel);
		if (!fs.existsSync(p)) {
			reasons.push(`Showdown file ${rel} is missing from the installed Showdown`);
			continue;
		}
		const sha = sha256File(p);
		if (sha !== manifest.files[rel]) {
			reasons.push(`Showdown file ${rel} differs: installed sha256 ${sha}, the manifest says ${manifest.files[rel]}`);
		}
	}
	if (buildHash !== undefined && manifest.build_hash !== buildHash) {
		reasons.push(`calculator build hash differs: the addon is ${buildHash}, the manifest says ${manifest.build_hash}`);
	}
	return {ok: reasons.length === 0, reasons};
}

module.exports = {showdownState, checkManifest, sha256File, SOURCES_PATH, MANIFEST_PATH, SHOWDOWN_DIR, ROOT};
