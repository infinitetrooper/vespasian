'use strict';
/**
 * Tests write their temporary files in the repo's git-ignored tmp/ folder, never in the computer's own (decisions.md,
 * 31 December 2026). Requiring this file gives the test's process, and the processes it starts, a new folder there as
 * their temporary folder (os.tmpdir()), and deletes it with everything in it when the process ends.
 */
const fs = require('fs');
const path = require('path');

const base = path.resolve(__dirname, '../../../tmp');
fs.mkdirSync(base, {recursive: true});
const dir = fs.mkdtempSync(path.join(base, 'node-'));
process.env.TMPDIR = dir;
// After every 'exit' listener, not as one of them: engine/src/readback.js writes its file into the folder in its own.
const emit = process.emit;
process.emit = function (event, ...args) {
	try {
		return emit.call(this, event, ...args);
	} finally {
		if (event === 'exit') fs.rmSync(dir, {recursive: true, force: true});
	}
};

module.exports = {dir};
