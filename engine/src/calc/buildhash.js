'use strict';
// The calculator's build hash (check 3.21; same algorithm as vespasian/calc/buildhash.py and calc/node/build.rs,
// which embeds it in the addon). sha256 over, for every hashed file in path order,
// "<relative path>\0<sha256 hex of its contents>\n". Hashed (all under calc/): every Cargo.toml, Cargo.lock and
// build.rs; every .rs file under calc/core/src and calc/node/src; the generated inputs compiled in
// (calc/data/dex.json, calc/data/layout.json, calc/data/handler-status.json, calc/data/handler-rows.json). Never calc/target/,
// calc/scenarios/, calc/fixtures/, calc/core/tests/ or calc/manifest.json.
//
//   hashedFiles(root) -> relative paths, sorted;  buildHash(root) -> 64 hex characters
//   plantedHash(hash) -> the hash the planted addon (3.13b) embeds: sha256("planted:" + hash)

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const SKIP_DIRS = new Set(['calc/target', 'calc/scenarios', 'calc/fixtures', 'calc/core/tests']);
const DATA_FILES = new Set(['calc/data/dex.json', 'calc/data/layout.json', 'calc/data/handler-status.json',
	'calc/data/handler-rows.json']);
const sha256 = b => crypto.createHash('sha256').update(b).digest('hex');

function hashedFiles(root) {
	const out = [];
	const calc = path.join(root, 'calc');
	if (!fs.existsSync(calc)) return out;
	(function walk(dir) {
		for (const name of fs.readdirSync(dir).sort()) {
			const p = path.join(dir, name);
			const rel = path.relative(root, p).split(path.sep).join('/');
			if (fs.statSync(p).isDirectory()) {
				if (!SKIP_DIRS.has(rel)) walk(p);
				continue;
			}
			const keep = name === 'Cargo.toml' || name === 'Cargo.lock' || name === 'build.rs' ||
				(rel.endsWith('.rs') && (rel.startsWith('calc/core/src/') || rel.startsWith('calc/node/src/'))) ||
				DATA_FILES.has(rel);
			if (keep) out.push(rel);
		}
	})(calc);
	return out.sort();
}

function buildHash(root) {
	const h = crypto.createHash('sha256');
	for (const rel of hashedFiles(root)) {
		h.update(`${rel}\0${sha256(fs.readFileSync(path.join(root, rel)))}\n`);
	}
	return h.digest('hex');
}

function plantedHash(hash) {
	return sha256(`planted:${hash}`);
}

module.exports = {buildHash, hashedFiles, plantedHash};
