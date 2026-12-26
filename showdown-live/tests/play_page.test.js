'use strict';
// The page `play` serves (src/play_page.js), against a stand-in for Showdown's site: no internet, no browser.

const test = require('node:test');
const assert = require('node:assert');
const http = require('node:http');
const vm = require('node:vm');
const {pageFor, start, LENT} = require('../src/play_page');

const O = {serverPort: 4321, bot: 'Vespasian', format: 'gen9x', team: 'A|||b|c,d||</script>|||50|'};
const PAGE = `<html><!-- Google Analytics --><script>track();</script><!-- End Google Analytics -->
<script src="//play.pokemonshowdown.com/config/config.js?1"></script>
<script src="//play.pokemonshowdown.com/js/battledata.js?2"></script>
<script>
	var app = new App();
</script></html>`;

const scripts = html => [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);

test('the page talks to this computer, holds the lent team once, and keeps the visitor\'s own', () => {
	const html = pageFor(PAGE, O);
	assert.ok(!html.includes('track()') && !/["' ]\/\/play\.pokemonshowdown/.test(html));
	const [, before] = scripts(html);
	const kept = {showdown_teams: `gen9y]Mine|Z\ngen9x]${LENT}|OLD`};
	const ctx = {Config: {roomsFirstOpenScript: () => {}}, localStorage: {getItem: k => kept[k], setItem: (k, v) => { kept[k] = v; }}};
	ctx.window = ctx;
	vm.runInNewContext(before, ctx);
	assert.ok(!ctx.Config.roomsFirstOpenScript);                 // no advertisements
	assert.equal(ctx.Config.server.port, 4321);
	assert.equal(ctx.Config.server.host, 'localhost');
	assert.equal(kept.showdown_teams, `gen9y]Mine|Z\ngen9x]${LENT}|${O.team}`);
});

test('the name is taken from the local server, never from Showdown\'s login service', () => {
	const own = scripts(pageFor(PAGE, O));
	const sent = [], asked = [];
	const loaded = [], bars = [], popups = [];
	const ctx = {
		Storage: {whenAppLoaded: f => loaded.push(f)}, setInterval: () => 0, clearInterval: () => {},
		$: {get: u => asked.push(u), post: u => asked.push(u)},
		App: function () { this.user = {get: () => ''}; this.send = m => sent.push(m); this.rooms = {};
			this.topbar = {updateUserbar: () => { bars.push(this.user.loaded); }}; this.addPopup = (type, data) => popups.push(data); },
		LoginPopup: 'login',
	};
	ctx.window = ctx;
	vm.runInNewContext(own.slice(3).join('\n'), ctx);       // before the app, the app, after the app
	loaded.forEach(f => f());
	ctx.app.user.receiveChallstr('4|abc');
	ctx.app.addPopup('login', {name: 'Player', error: 'taken'});       // a second tab
	ctx.app.addPopup('login');                                         // the visitor clicks the name button
	ctx.app.user.rename('A|b,c');
	ctx.$.post('/~~x/action.php', {});
	ctx.$.get('https://play.pokemonshowdown.com/action.php?act=x');
	ctx.$.get('/config/colors.json');
	assert.deepEqual(sent, ['/trn Player,0,', '/trn Player 2,0,', '/trn Abc,0,']);
	assert.deepEqual(bars, [true]);
	assert.deepEqual(popups, [undefined]);
	assert.deepEqual(asked, ['/config/colors.json']);
});

test('a page that changed too much is not half changed', () => {
	for (const part of ['config.js', 'battledata.js', 'new App()']) assert.equal(pageFor(PAGE.replace(part, 'x'), O), null);
});

test('it serves the page here only, passes files on, and says when the site cannot be reached', async t => {
	let body = PAGE;
	const site = http.createServer((q, r) => { if (body === null) return r.writeHead(503).end(); r.end(q.url === '/' ? body : `file ${q.url}`); });
	await new Promise(ok => site.listen(0, '127.0.0.1', ok));
	const options = {...O, site: `http://127.0.0.1:${site.address().port}`};
	const servers = [];
	const serve = async port => { const s = await start({...options, port}); servers.push(s); return s.address().port; };
	t.after(() => [site, ...servers].forEach(s => { s.close(); s.closeAllConnections(); }));
	const ask = (port, path, headers = {}, method = 'GET') => new Promise(ok => http.request({port, path, headers, method, host: '127.0.0.1'}, r => {
		let text = '';
		r.on('data', d => { text += d; }).on('end', () => ok({status: r.statusCode, text, to: r.headers.location}));
	}).end());

	const port = await serve(0);
	assert.match((await ask(port, '/')).text, /testclient = true/);
	assert.equal((await ask(port, '/data/a.js?1')).text, 'file /data/a.js?1');
	assert.equal((await ask(port, '/', {host: 'evil.example'})).status, 403);
	assert.equal((await ask(port, '/~~x/action.php')).status, 403);
	assert.equal((await ask(port, '/', {}, 'POST')).status, 403);
	assert.ok([400, 403].includes((await ask(port, '@evil.example/')).status));
	assert.notEqual(await serve(port), port);                 // a port in use: another one

	body = null;
	const down = await serve(0);
	const r = await ask(down, '/');
	assert.ok(r.status === 502 && r.text.includes('could not be loaded'));
	body = '<html>new design</html>';                         // it is asked again, and the server's own address takes over
	assert.equal((await ask(down, '/')).to, 'http://localhost:4321/');
});
