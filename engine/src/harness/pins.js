'use strict';
// Check 1.1b: the Showdown commit actually installed, as package.json, pnpm-lock.yaml (importer entry and
// resolved tarball) and the installed package's folder state it (engine/src/format.js
// installedShowdownCommit, which throws if they disagree), beside the engine's own frozen constants.
//
// run() -> {installed, error, configCommit, formatId}
// CLI: node engine/src/harness/pins.js

const {installedShowdownCommit} = require('../format');
const {SHOWDOWN_COMMIT, FORMAT_ID} = require('../config');
const {main} = require('./cli');

function run() {
	let installed = null;
	let error = null;
	try {
		installed = installedShowdownCommit();
	} catch (e) {
		error = String(e && e.message || e);
	}
	return {installed, error, configCommit: SHOWDOWN_COMMIT, formatId: FORMAT_ID};
}

module.exports = {run};

if (require.main === module) main(() => run());
