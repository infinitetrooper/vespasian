'use strict';
// node showdown-live/src/play_page.js --server-port N --bot NAME --format ID --team PACKED [--port N] [--parent PID]
// The page `play` opens: Showdown's own page, served from this computer. Showdown's site is https, and browsers do not let
// such a page reach a game server on your own computer (or ask first); a page that comes from this computer may.
//
// Nothing of Showdown's is kept in this project: the page is fetched from play.pokemonshowdown.com when it is first asked
// for, and its scripts and pictures come from there. pageFor() changes these things in it: it runs in Showdown's own test
// mode (Config.testclient) against the server at --server-port; the visitor is named "Player" by that server, and
// Showdown's login service is never asked; the lent team is in the teambuilder; the challenge to the bot is open; and its
// visitor statistics and advertisements are taken out. When the page has changed so much that this is not possible, the visitor is sent to
// the server's own address, which opens Showdown's site as any Showdown server does.
//
//   pageFor(html, {serverPort, bot, format, team}) -> html, or null when a place to change is missing
//   start({port, ...}) -> Promise<http.Server>      on 127.0.0.1; prints {"ready": true, "port"} when run by itself

const http = require('node:http');

const HOST = '127.0.0.1';
const SITE = 'https://play.pokemonshowdown.com';
const LENT = 'Lent by Vespasian';

/* c8 ignore start: these four run in the browser */
function beforeClient(o) {
	Config.testclient = true;
	delete Config.roomsFirstOpenScript;            // it loads the site's advertisements and their trackers
	window.POKEMON_SHOWDOWN_TESTCLIENT_KEY = 'none';     // else the test mode asks for a developer's login key
	Config.server = {id: 'localhost', host: 'localhost', port: o.serverPort, httpport: o.serverPort, altport: o.serverPort, registered: false};
	try {
		const own = (localStorage.getItem('showdown_teams') || '').split('\n').filter(x => x && !x.includes(']' + o.lent + '|'));
		localStorage.setItem('showdown_teams', own.concat(o.format + ']' + o.lent + '|' + o.team).join('\n'));
	} catch (e) {}
}

function afterDex() {
	Dex.resourcePrefix = Dex.resourcePrefix.replace(/^\/\//, 'https://');
	Dex.fxPrefix = Dex.fxPrefix.replace(/^\/\//, 'https://');
}

function beforeApp() {
	Storage.whenAppLoaded(() => {                // there is no login here, and nothing of the visitor goes to Showdown's
		for (const how of ['get', 'post']) {
			const send = $[how];
			$[how] = (uri, ...rest) => (/action\.php/.test(uri) ? undefined : send(uri, ...rest));
		}
	});
}

function afterApp(o) {
	app.user.rename = name => app.send('/trn ' + name.replace(/[|,;]+/g, '') + ',0,');
	app.user.receiveChallstr = function (challstr) {
		this.challstr = challstr;
		this.loaded = true;                            // the name button waits for this
		app.topbar.updateUserbar();
		this.rename(this.get('named') ? this.get('name') : 'Player');
	};
	let players = 1;                                  // a second tab is "Player 2"
	const addPopup = app.addPopup;
	app.addPopup = function (type, data) {
		if (type === LoginPopup && data && data.error && !this.user.get('named') && players < 20) return this.user.rename('Player ' + ++players);
		return addPopup.apply(this, arguments);
	};
	const timer = setInterval(() => {
		if (!app.user.get('named') || !window.BattleFormats || !BattleFormats[o.format] || !app.rooms['']) return;
		clearInterval(timer);
		app.rooms[''].challenge(o.bot, o.format);
	}, 200);
}
/* c8 ignore stop */

function pageFor(html, o) {
	const run = f => `<script>(${f})(${JSON.stringify({...o, lent: LENT}).replace(/</g, '\\u003c')});</script>`;
	const config = /<script src="[^"]*\/config\/config\.js[^"]*"><\/script>/;
	const dex = /<script src="[^"]*\/js\/battledata\.js[^"]*"><\/script>/;
	const app = /<script>(?:(?!<\/script>)[\s\S])*app = new App\(\);[\s\S]*?<\/script>/;
	if (![config, dex, app].every(x => x.test(html))) return null;
	return html.replace(/<!-- Google Analytics -->[\s\S]*?<!-- End Google Analytics -->/, '<script>window.ga = function () {};</script>')
		.replace(/(["' ])\/\/play\.pokemonshowdown\.com\//g, `$1${SITE}/`)
		.replace(config, m => m + run(beforeClient))
		.replace(dex, m => m + run(afterDex))
		.replace(app, m => run(beforeApp) + m + run(afterApp));
}

async function start({port = 0, serverPort, bot, format, team, site = SITE}) {
	let page = null;
	const server = http.createServer(async (req, res) => {
		const {port: mine} = server.address();
		const to = where => { res.writeHead(302, {location: where, 'cache-control': 'no-store'}); res.end(); };
		if (![`localhost:${mine}`, `${HOST}:${mine}`].includes(req.headers.host)) { res.writeHead(403); return res.end(); }
		if (req.method !== 'GET' || req.url[0] !== '/' || /action\.php/.test(req.url)) { res.writeHead(403); return res.end(); }
		try {
			if (!/^\/(\?|$)/.test(req.url)) {        // the few things the page asks its own address for
				const r = await fetch(site + req.url, {signal: AbortSignal.timeout(20000)});
				res.writeHead(r.status, {'content-type': r.headers.get('content-type') || 'application/octet-stream'});
				return res.end(Buffer.from(await r.arrayBuffer()));
			}
			if (page === null) {
				const r = await fetch(site + '/', {signal: AbortSignal.timeout(20000)});
				if (!r.ok) throw new Error(`HTTP ${r.status}`);
				page = pageFor(await r.text(), {serverPort, bot, format, team}) || false;
			}
			if (page === false) return to(`http://localhost:${serverPort}/`);
			res.writeHead(200, {'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store'});
			res.end(page);
		} catch (e) {
			res.writeHead(502, {'content-type': 'text/plain; charset=utf-8'});
			res.end(`Showdown's page could not be loaded (${e.message}). It needs the internet: reload to try again.`);
		}
	});
	const listen = p => new Promise((resolve, reject) => {
		server.once('error', reject);
		server.listen(p, HOST, () => { server.removeListener('error', reject); resolve(server); });
	});
	try { return await listen(port); } catch (e) {
		if (e.code !== 'EADDRINUSE' || !port) throw e;
		return listen(0);                      // teams a visitor made are kept per address, so the usual port is tried first
	}
}

module.exports = {pageFor, start, LENT};

if (require.main === module) {
	const arg = (name, def = null) => {
		const i = process.argv.indexOf(`--${name}`);
		return i >= 0 ? process.argv[i + 1] : def;
	};
	const parent = arg('parent');
	if (parent) setInterval(() => { try { process.kill(+parent, 0); } catch { process.exit(0); } }, 2000);
	start({port: +arg('port', 0), serverPort: +arg('server-port'), bot: arg('bot'), format: arg('format'), team: arg('team')})
		.then(s => process.stdout.write(JSON.stringify({ready: true, port: s.address().port}) + '\n'))
		.catch(e => { console.error(e); process.exit(1); });
}
