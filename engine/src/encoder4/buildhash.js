'use strict';
// The Rust encoder's build hash (the same algorithm as encoder/node/build.rs, which embeds it in the add-on, and as
// the calculator's engine/src/calc/buildhash.js): sha256 over, for every hashed file in sorted relative-path order,
// "<relative path>\0<sha256 hex of its contents>\n". Hashed (all under encoder/): every Cargo.toml, Cargo.lock and
// build.rs; every .rs file under encoder/core/src and encoder/node/src. Never encoder/target, encoder/core/tests,
// encoder/fixtures or encoder/.cargo. Nothing under calc/ is read.
//
//   hashedFiles(root) -> relative paths, sorted;  buildHash(root) -> 64 hex characters

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const SKIP_DIRS = new Set(['encoder/target', 'encoder/core/tests', 'encoder/fixtures', 'encoder/.cargo']);
const sha256 = b => crypto.createHash('sha256').update(b).digest('hex');
const ROOT = path.resolve(__dirname, '..', '..', '..');

function hashedFiles(root = ROOT) {
	const out = [];
	const top = path.join(root, 'encoder');
	if (!fs.existsSync(top)) return out;
	(function walk(dir) {
		for (const name of fs.readdirSync(dir).sort()) {
			const p = path.join(dir, name);
			const rel = path.relative(root, p).split(path.sep).join('/');
			if (fs.statSync(p).isDirectory()) {
				if (!SKIP_DIRS.has(rel)) walk(p);
				continue;
			}
			const keep = name === 'Cargo.toml' || name === 'Cargo.lock' || name === 'build.rs' ||
				(rel.endsWith('.rs') && (rel.startsWith('encoder/core/src/') || rel.startsWith('encoder/node/src/')));
			if (keep) out.push(rel);
		}
	})(top);
	return out.sort();
}

function buildHash(root = ROOT) {
	const h = crypto.createHash('sha256');
	for (const rel of hashedFiles(root)) h.update(`${rel}\0${sha256(fs.readFileSync(path.join(root, rel)))}\n`);
	return h.digest('hex');
}

module.exports = {buildHash, hashedFiles};
