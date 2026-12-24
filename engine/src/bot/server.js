'use strict';
// The local Showdown server for the bot (check 8.0a, 8.1, 8.11; docs/verification/phase-8.md, reading 15).
//
// The pinned Showdown in node_modules is never edited and never written to: this launcher builds the server's
// configuration in memory from a settings file it writes into its own runtime folder, runs the server inside this
// one process (no helper processes), and sends everything the server would write to the runtime folder.
//
//   settingsFor({runtime, port, loginUrl, loginKeyId, loginPublicKey}) -> settings object (what is written)
//   writeSettings(runtime, opts) -> {file, settings}      <runtime>/settings.json
//   run({runtime, settingsFile}) -> Promise<{port}>       starts the server in THIS process (used by the CLI)
//   startServer({runtime, port, loginUrl, loginKeyId, loginPublicKey, timeoutMs}) -> Promise<server>
//       spawns engine/tools/bot_server.js; server = {port, pid, child, runtime, commit, settings, stop()}
//   freePort() -> Promise<number>      a free loopback port chosen now
//   commitOf() -> the pinned Showdown commit (engine/src/config.js)

const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const http = require('node:http');
const https = require('node:https');
const {spawn} = require('node:child_process');
const {SHOWDOWN_COMMIT} = require('../config');

const PS_DIR = path.dirname(require.resolve('pokemon-showdown/package.json'));
const TOOL = path.resolve(__dirname, '..', '..', 'tools', 'bot_server.js');
const HOST = '127.0.0.1';
// the login server of a local server is a loopback port nothing listens on: the server never calls out
const CLOSED_LOGIN_URL = 'http://127.0.0.1:1/';
const PROCESS_TYPES = ['localartemis', 'remoteartemis', 'battlesearch', 'datasearch', 'friends', 'chatdb', 'pm',
	'modlog', 'network', 'simulator', 'validator', 'verifier'];

function commitOf() {
	return SHOWDOWN_COMMIT;
}

function freePort() {
	return new Promise((resolve, reject) => {
		const s = net.createServer();
		s.once('error', reject);
		s.listen(0, HOST, () => {
			const {port} = s.address();
			s.close(() => resolve(port));
		});
	});
}

function settingsFor({runtime, port, loginUrl = null, loginKeyId = null, loginPublicKey = null}) {
	const s = {
		port,
		bindaddress: HOST,
		nothrottle: true,
		noguestsecurity: true,
		noipchecks: true,
		loginserver: loginUrl || CLOSED_LOGIN_URL,
		logchallenges: true,
		logsdir: path.join(path.resolve(runtime), 'logs'),
		reportbattles: false,
		autosavereplays: false,
		repl: false,
		usesqlite: false,
		watchconfig: false,
		lazysockets: false,
		ssl: null,
		wsdeflate: null,
		proxyip: false,
		loglevel: 3,
		subprocesses: 0,
	};
	if (loginKeyId !== null) s.loginserverpublickeyid = loginKeyId;
	if (loginPublicKey) s.loginserverpublickey = loginPublicKey;
	return s;
}

function writeSettings(runtime, opts = {}) {
	fs.mkdirSync(path.join(runtime, 'logs'), {recursive: true});
	const settings = settingsFor({...opts, runtime});
	const file = path.join(runtime, 'settings.json');
	fs.writeFileSync(file, JSON.stringify(settings, null, 1) + '\n');
	return {file, settings};
}

// Everything the pinned server would write into its own folder (config/, logs/, databases/) is redirected into
// <runtime>/ps/ by giving the server's path class a path setter. The three files the server reads from there
// (config.js, config-example.js, formats.ts) stay where they are. Nothing is ever written into node_modules.
const KEEP = new Set(['config/config.js', 'config/config-example.js', 'config/formats.ts', 'config/formats.js']);
const REDIRECT = new Set(['config', 'logs', 'databases']);

function redirectWrites(psDir, root) {
	const {FS} = require(path.join(PS_DIR, 'dist', 'lib', 'fs'));
	const proto = FS.FSPath.prototype;
	const remap = p => {
		const rel = path.relative(root, p);
		if (rel.startsWith('..') || path.isAbsolute(rel)) return p;
		const top = rel.split(path.sep)[0];
		if (!REDIRECT.has(top) || KEEP.has(rel.split(path.sep).join('/'))) return p;
		return path.join(psDir, rel);
	};
	Object.defineProperty(proto, 'path', {
		get() { return this._p; },
		set(v) { this._p = remap(v); },
		configurable: true,
	});
	// config/ladders: the local ratings of rated games (the server's own copy of the folder is not in the package)
	for (const d of ['config/chat-plugins', 'config/ladders', 'logs', 'databases']) fs.mkdirSync(path.join(psDir, d), {recursive: true});
}

// The server never calls out (8.11): outgoing requests to any address but this Mac are refused inside the server's
// process. (Showdown's /formathelp, for one, asks smogon.com for a resource page; it carries on without it.)
const LOCAL_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);

function hostOf(args) {
	const a = args[0];
	if (typeof a === 'string') { try { return new URL(a).hostname; } catch { return a; } }
	if (a instanceof URL) return a.hostname;
	const o = (a && a.hostname) || (a && a.host) || (args[1] && (args[1].hostname || args[1].host)) || 'localhost';
	return String(o).replace(/:\d+$/, '');
}

function blockOutbound() {
	const refusals = [];
	for (const mod of [http, https]) {
		for (const fn of ['request', 'get']) {
			const orig = mod[fn];
			mod[fn] = function guarded(...args) {
				const host = hostOf(args);
				if (!LOCAL_HOSTS.has(host)) {
					refusals.push(host);
					throw new Error(`outgoing request to ${host} refused: the local server talks to this Mac only`);
				}
				return orig.apply(this, args);
			};
		}
	}
	const origFetch = globalThis.fetch;
	globalThis.fetch = (u, ...rest) => {
		const host = hostOf([u]);
		if (!LOCAL_HOSTS.has(host)) { refusals.push(host); return Promise.reject(new Error(`outgoing request to ${host} refused`)); }
		return origFetch(u, ...rest);
	};
	return refusals;
}

async function run({runtime, settingsFile}) {
	const settings = JSON.parse(fs.readFileSync(settingsFile || path.join(runtime, 'settings.json'), 'utf8'));
	blockOutbound();
	process.argv = [process.argv[0], process.argv[1], String(settings.port)];   // the port, the way Showdown reads it
	require(path.join(PS_DIR, 'dist', 'server', 'config-loader'));   // loads global.Config from the pinned copy's defaults
	redirectWrites(path.join(path.dirname(path.resolve(settingsFile || path.join(runtime, 'settings.json'))), 'ps'),
		require(path.join(PS_DIR, 'dist', 'lib', 'fs')).FS.ROOT_PATH);
	const C = global.Config;
	Object.assign(C, settings);
	C.subprocessescache = Object.fromEntries(PROCESS_TYPES.map(k => [k, 0]));
	await require(path.join(PS_DIR, 'dist', 'server')).readyPromise;
	// Showdown lets only registered or autoconfirmed names talk in battle rooms. On this Mac every name counts as
	// autoconfirmed, so the bot's chat lines (and the person's) work without a login server. (Not "registered": a
	// registered name cannot be taken over by a new connection while the old one lingers.)
	const {User} = require(path.join(PS_DIR, 'dist', 'server', 'users'));
	Object.defineProperty(User.prototype, 'autoconfirmed', {get() { return true; }, set() {}, configurable: true});
	// Showdown loads its chat commands and package data 5 seconds after it starts; do it now, so a /version or a
	// /formathelp sent right after the ready line already works (live mode's guard reads both).
	const {Chat} = require(path.join(PS_DIR, 'dist', 'server', 'chat'));
	Chat.loadPlugins();
	for (let i = 0; i < 100 && !Chat.packageData.version; i++) await new Promise(r => setTimeout(r, 100));
	return {port: settings.port};
}

function waitListening(port, timeoutMs = 30000) {
	const end = Date.now() + timeoutMs;
	return new Promise((resolve, reject) => {
		const attempt = () => {
			const s = net.connect(port, HOST);
			s.once('connect', () => { s.destroy(); resolve(); });
			s.once('error', () => {
				s.destroy();
				if (Date.now() > end) reject(new Error(`server not listening on ${HOST}:${port}`));
				else setTimeout(attempt, 100);
			});
		};
		attempt();
	});
}

// The first connection makes the server load its data (seconds, minutes on a busy Mac). Do it once here, before the
// ready line, so nobody's first message waits for it.
function warmUp(port, timeoutMs = 300000) {
	return new Promise((resolve, reject) => {
		const ws = new WebSocket(`ws://${HOST}:${port}/showdown/websocket`);
		const timer = setTimeout(() => { try { ws.close(); } catch {} reject(new Error('server warm-up timed out')); }, timeoutMs);
		ws.onmessage = () => { clearTimeout(timer); ws.onclose = () => resolve(); ws.close(); };
		ws.onerror = () => { clearTimeout(timer); reject(new Error('server warm-up failed')); };
	});
}

async function startServer({runtime, port = 0, loginUrl = null, loginKeyId = null, loginPublicKey = null,
	timeoutMs = 240000, env = {}} = {}) {
	runtime = path.resolve(runtime);
	for (let attempt = 0; ; attempt++) {
		const p = port || await freePort();
		const {file, settings} = writeSettings(runtime, {port: p, loginUrl, loginKeyId, loginPublicKey});
		const out = fs.openSync(path.join(runtime, 'server.log'), 'a');
		const child = spawn(process.execPath, [TOOL, '--runtime', runtime, '--settings', file],
			{stdio: ['ignore', 'pipe', out], env: {...process.env, ...env}, detached: true, cwd: PS_DIR});
		fs.closeSync(out);
		try {
			const ready = await new Promise((resolve, reject) => {
				let buf = '';
				const timer = setTimeout(() => reject(new Error('server start timed out')), timeoutMs);
				child.stdout.on('data', d => {
					try { fs.appendFileSync(path.join(runtime, 'server.log'), d); } catch {}
					buf += d;
					for (const line of buf.split('\n')) {
						if (!line.startsWith('{')) continue;
						try {
							const j = JSON.parse(line);
							if (j.ready) { clearTimeout(timer); resolve(j); }
						} catch {}
					}
				});
				child.once('exit', code => { clearTimeout(timer); reject(new Error(`server exited with ${code}`)); });
			});
			const server = {port: ready.port, pid: child.pid, child, runtime, commit: ready.commit, settings,
				stop: () => new Promise(resolve => {
					if (child.exitCode !== null || child.signalCode) return resolve();
					child.once('exit', () => resolve());
					try { process.kill(-child.pid, 'SIGTERM'); } catch { try { child.kill('SIGTERM'); } catch {} }
					setTimeout(() => { try { child.kill('SIGKILL'); } catch {} }, 5000).unref();
				})};
			return server;
		} catch (e) {
			try { process.kill(-child.pid, 'SIGKILL'); } catch {}
			if (port || attempt >= 2) throw e;
		}
	}
}

module.exports = {warmUp, blockOutbound, HOST, CLOSED_LOGIN_URL, PS_DIR, commitOf, freePort, settingsFor, writeSettings, run, waitListening,
	startServer};
