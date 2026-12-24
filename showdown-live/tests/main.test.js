'use strict';
// src/main.js as a process: its exit codes, and the password on standard input. Nothing listens at the addresses used.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const net = require('node:net');
const {spawnSync} = require('node:child_process');

const MAIN = path.join(__dirname, '../src/main.js');

async function closedPort() {
	const s = net.createServer();
	await new Promise(r => s.listen(0, '127.0.0.1', r));
	const {port} = s.address();
	await new Promise(r => s.close(r));
	return port;
}

const run = (args, input = '') => spawnSync(process.execPath, [MAIN, ...args], {input, encoding: 'utf8', timeout: 60000});

test('no connection: exit 75, and nothing of the password in what it prints', async () => {
	const url = `127.0.0.1:${await closedPort()}`;
	const r = run(['--url', `ws://${url}/showdown/websocket`, '--name', 'V', '--login-server', `http://${url}/`, '--password-stdin',
		'--login-only'], 'planted-secret\n');
	assert.equal(r.status, 75, r.stderr);
	assert.match(r.stderr, /cannot connect/);
	assert.ok(!(r.stdout + r.stderr).includes('planted-secret'));
});

test('no password on standard input: exit 1 before anything connects', () => {
	const r = run(['--url', 'ws://127.0.0.1:1/', '--name', 'V', '--password-stdin', '--login-only']);
	assert.equal(r.status, 1);
	assert.match(r.stderr, /no password/);
});

test('a ladder session needs a team file', () => {
	const r = run(['--url', 'ws://127.0.0.1:1/', '--name', 'V', '--ladder', 'gen9championsvgc2026regmd', '--random-brain']);
	assert.equal(r.status, 1);
	assert.match(r.stderr, /--team/);
});
