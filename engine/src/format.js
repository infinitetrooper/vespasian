'use strict';
// Format facts read from the pinned Showdown itself (check 1.1b, 1.1d).

const fs = require('fs');
const path = require('path');
const {Dex} = require('pokemon-showdown/dist/sim/dex'); // the Dex alone (the fact path loads no battle code, 3.0e)
const {FORMAT_ID, REGMC_SPEC} = require('./config');

const ROOT = path.resolve(__dirname, '../..');

/**
 * Items that Reg M-C's rule table bans and Reg M-D's does not, found by comparing the two formats'
 * rule tables (Reg M-C's, which Showdown has removed, from config.js REGMC_SPEC). Returns [{id, name, megaStone}],
 * sorted by id.
 */
function regmdOnlyItems() {
	const mc = Dex.formats.getRuleTable(Dex.formats.get(REGMC_SPEC, true));
	const md = Dex.formats.getRuleTable(Dex.formats.get(FORMAT_ID, true));
	const dex = Dex.forFormat(Dex.formats.get(FORMAT_ID, true));
	const out = [];
	for (const item of dex.items.all()) {
		if (!item.exists) continue;
		if (mc.isBanned(`item:${item.id}`) && !md.isBanned(`item:${item.id}`)) {
			out.push({id: item.id, name: item.name, megaStone: !!item.megaStone});
		}
	}
	return out.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
}

/**
 * The Showdown commit actually installed: read from package.json's dependency, pnpm-lock.yaml's
 * importer entry and resolved tarball, and the installed package's folder name. Throws if they disagree.
 */
function installedShowdownCommit(root = ROOT) {
	const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
	const spec = (pkg.dependencies || {})['pokemon-showdown'] || '';
	const fromPkg = (spec.match(/#([0-9a-f]{40})$/) || [])[1];
	if (!fromPkg) throw new Error(`package.json does not pin pokemon-showdown to a commit: ${spec}`);

	const lock = fs.readFileSync(path.join(root, 'pnpm-lock.yaml'), 'utf8');
	const specM = lock.match(/^\s+pokemon-showdown:\n\s+specifier: \S*#([0-9a-f]{40})\n\s+version: \S*\/tar\.gz\/([0-9a-f]{40})/m);
	if (!specM) throw new Error('pnpm-lock.yaml has no pinned pokemon-showdown importer entry');
	const resolved = [...lock.matchAll(/^ {2}pokemon-showdown@\S*\/tar\.gz\/([0-9a-f]{40})/gm)].map(m => m[1]);
	if (!resolved.length) throw new Error('pnpm-lock.yaml has no resolved pokemon-showdown package');

	const commits = new Set([fromPkg, specM[1], specM[2], ...resolved]);
	if (commits.size !== 1) throw new Error(`Showdown commit disagreement: ${[...commits].join(', ')}`);

	// the installed copy's folder (pnpm names it after the tarball URL; it carries the commit's prefix)
	const installed = fs.realpathSync(path.dirname(require.resolve('pokemon-showdown/package.json')));
	if (!installed.includes(fromPkg.slice(0, 10))) {
		throw new Error(`installed pokemon-showdown (${installed}) is not commit ${fromPkg}`);
	}
	return fromPkg;
}

module.exports = {regmdOnlyItems, installedShowdownCommit};
