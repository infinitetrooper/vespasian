'use strict';
// The build hash of the inputs builder's add-on, as inputs/node/build.rs embeds it (inputs/node/hash.rs says what
// is hashed).   buildHash(tops = the folders of that add-on) -> 64 hex characters

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const INPUTS = ['calc', 'encoder', 'inputs'];
const SKIP = new Set(['target', 'tests', 'fixtures', '.cargo', 'check', 'tools']);
const sha256 = b => crypto.createHash('sha256').update(b).digest('hex');

function buildHash(tops = INPUTS) {
	const files = [];
	const walk = dir => {
		for (const e of fs.readdirSync(dir, {withFileTypes: true})) {
			const p = path.join(dir, e.name);
			if (e.isDirectory()) {
				if (!SKIP.has(e.name)) walk(p);
			} else if (e.name.endsWith('.rs') || (e.name.endsWith('.json') && path.basename(dir) === 'data') || e.name === 'Cargo.toml' || e.name === 'Cargo.lock') {
				files.push(path.relative(ROOT, p).split(path.sep).join('/'));
			}
		}
	};
	for (const top of tops) walk(path.join(ROOT, top));
	const h = crypto.createHash('sha256');
	for (const rel of files.sort()) h.update(`${rel}\0${sha256(fs.readFileSync(path.join(ROOT, rel)))}\n`);
	return h.digest('hex');
}

module.exports = {buildHash};
