'use strict';
// node engine/tools/bot_server.js --runtime DIR [--settings FILE] [--port N]
//     [--login-url URL --login-key-id N --login-key-file PEM]
// Starts the pinned Showdown on 127.0.0.1 and prints one JSON line {"ready": true, "port", "pid", "runtime", "commit"}
// when it accepts connections. Stops on SIGTERM / SIGINT.

const fs = require('node:fs');
const path = require('node:path');
const server = require('../src/bot/server');

function arg(name, def = null) {
	const i = process.argv.indexOf(`--${name}`);
	return i >= 0 ? process.argv[i + 1] : def;
}

// node engine/tools/bot_server.js facts      the pinned copy's facts, for live mode's version guard (8.12):
//   {"version", "commit", "formats": {id: {"name", "rules": [...]}}}
function facts() {
	const {Dex} = require('pokemon-showdown');
	const ids = ['gen9championsvgc2026regmd', 'gen9championsvgc2026regmdbo3'];
	const formats = {};
	for (const id of ids) {
		const f = Dex.formats.get(id);
		formats[id] = {name: f.name, rules: [...(f.ruleset || [])]};
		for (const [k, v] of [['bans', f.banlist], ['unbans', f.unbanlist], ['restricted', f.restricted]]) if (v && v.length) formats[id][k] = [...v];
	}
	const pkg = require('pokemon-showdown/package.json');
	process.stdout.write(JSON.stringify({version: pkg.version, commit: server.commitOf(), formats}) + '\n');
}

const parent = arg('parent');
if (parent) setInterval(() => { try { process.kill(+parent, 0); } catch { process.exit(0); } }, 2000);

async function main() {
	if (process.argv[2] === 'facts') return facts();
	const runtime = path.resolve(arg('runtime', '.'));
	let settingsFile = arg('settings');
	if (!settingsFile) {
		const key = arg('login-key-file');
		const port = arg('port') ? +arg('port') : await server.freePort();
		settingsFile = server.writeSettings(runtime, {port, loginUrl: arg('login-url'),
			loginKeyId: arg('login-key-id') === null ? null : +arg('login-key-id'),
			loginPublicKey: key ? fs.readFileSync(key, 'utf8') : null}).file;
	}
	const {port} = await server.run({runtime, settingsFile});
	await server.waitListening(port);
	await server.warmUp(port);
	process.stdout.write(JSON.stringify({ready: true, port, pid: process.pid, runtime, commit: server.commitOf()}) + '\n');
	for (const sig of ['SIGTERM', 'SIGINT']) process.on(sig, () => process.exit(0));
}

main().catch(e => { console.error(e && e.stack || e); process.exit(1); });
