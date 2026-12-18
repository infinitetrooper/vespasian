'use strict';
// Builds Showdown's own page from the pinned client copy, offline (Phase 8, Part B; reading 3).
//
//   node engine/tools/bot_pagebuild.js --client DIR --server DIR --out DIR
//
// The client's own build (node build) compiles with Babel and needs the network (git clone, npm install, a
// news feed). This does the same steps from the files already on disk:
//   1. the pinned client source is copied into <out>/tree (the pinned copy itself is never written to);
//   2. the client's own data builders (build-indexes, build-learnsets, build-commands) run on the pinned server copy
//      (<out>/tree/caches/pokemon-showdown is a link to it; the line that runs `npm run build` there is cut out);
//   3. the TypeScript files are compiled with esbuild, one file each, as the client's compiler does with Babel
//      (imports and exports removed, JSX through preact.h), and the bundled files are written the way `update` does;
//   4. <out>/site is the folder to serve: the old client's index page with every address turned into one on the
//      same server, and no news.
// Prints one JSON line {"ok": true, "patches": [...], "skipped": [...], "esbuild": "x.y.z"}.

const fs = require('node:fs');
const path = require('node:path');
const cp = require('node:child_process');

// esbuild comes with the project's packages (a dependency of another tool) but is not listed in package.json, so it
// is found in pnpm's store folder; the version used goes into BUILD.json.
function loadEsbuild() {
	try { return require('esbuild'); } catch {}
	const store = path.join(__dirname, '..', '..', 'node_modules', '.pnpm');
	const dir = fs.readdirSync(store).filter(d => /^esbuild@\d/.test(d)).sort().pop();
	if (!dir) throw new Error('esbuild is not in node_modules/.pnpm');
	return require(path.join(store, dir, 'node_modules', 'esbuild'));
}
const esbuild = loadEsbuild();

function arg(name) { const i = process.argv.indexOf(`--${name}`); return i >= 0 ? process.argv[i + 1] : null; }
const CLIENT = path.resolve(arg('client'));
const SERVER = fs.realpathSync(path.resolve(arg('server')));
const OUT = path.resolve(arg('out'));
const TREE = path.join(OUT, 'tree');
const SITE = path.join(OUT, 'site');
const patches = [];
const skipped = [];

const PLAY = 'play.pokemonshowdown.com';
const ps = (...p) => path.join(TREE, PLAY, ...p);

function copyTree() {
	fs.rmSync(OUT, {recursive: true, force: true});
	fs.mkdirSync(TREE, {recursive: true});
	const keep = [PLAY, 'build-tools', 'lib', 'translations', 'config', 'package.json'];
	for (const k of keep) {
		fs.cpSync(path.join(CLIENT, k), path.join(TREE, k), {recursive: true, filter: s => !s.includes(`${path.sep}.git${path.sep}`) && !s.endsWith(`${path.sep}.git`)});
	}
	// caches/pokemon-showdown: links to the pinned server copy, except tools/, which is copied (Node will not strip
	// the types of a .mts file that sits inside node_modules)
	const cache = path.join(TREE, 'caches', 'pokemon-showdown');
	fs.mkdirSync(cache, {recursive: true});
	for (const d of fs.readdirSync(SERVER)) {
		if (d === 'node_modules' || d === 'tools') continue;
		fs.symlinkSync(path.join(SERVER, d), path.join(cache, d));
	}
	fs.cpSync(path.join(SERVER, 'tools'), path.join(cache, 'tools'), {recursive: true});
	fs.mkdirSync(ps('data'), {recursive: true});
}

function patchBuildIndexes() {
	const f = path.join(TREE, 'build-tools', 'build-indexes');
	let s = fs.readFileSync(f, 'utf8');
	const before = s;
	s = s.replace(/child_process\.execSync\('npm run build', \{ cwd: 'caches\/pokemon-showdown' \}\);/, '/* the pinned server copy is already built */');
	if (s === before) throw new Error('build-indexes: the line that builds the server was not found; the client commit changed?');
	fs.writeFileSync(f, s);
	patches.push('build-indexes: the `npm run build` of the server copy is skipped (it is already built)');
}

function run(script, args = [], must = true) {
	const r = cp.spawnSync(process.execPath, [path.join(TREE, 'build-tools', script), ...args], {cwd: TREE, encoding: 'utf8'});
	if (r.status !== 0) {
		const msg = `${script} failed (${r.status}): ${(r.stderr || r.stdout).slice(-600)}`;
		if (must) throw new Error(msg);
		skipped.push(msg);
	}
	return r.status === 0;
}

// ---- TypeScript to plain scripts ---------------------------------------------------------------------------
function stripModules(src) {
	return src
		.replace(/^import\s+[^;'"]*?from\s*['"][^'"]+['"]\s*;?[ \t]*(?:\/\/.*)?$/gm, '')
		.replace(/^import\s*['"][^'"]+['"]\s*;?[ \t]*(?:\/\/.*)?$/gm, '')
		.replace(/^export\s+(?:type\s+)?\{[^}]*\}(\s*from\s*['"][^'"]+['"])?\s*;?[ \t]*(?:\/\/.*)?$/gm, '')
		.replace(/^export\s+\*\s+from\s*['"][^'"]+['"]\s*;?[ \t]*(?:\/\/.*)?$/gm, '')
		.replace(/^export\s+default\s+/gm, '')
		.replace(/^export\s+(?=(?:declare|const|let|var|function|class|abstract|interface|type|enum|async|namespace)\b)/gm, '');
}

function compileText(src, file, tsx) {
	const isTs = /\.tsx?$/.test(file);
	const code = isTs ? stripModules(src) : src;
	if (!isTs) return code;
	const out = esbuild.transformSync(code, {
		loader: tsx || file.endsWith('.tsx') ? 'tsx' : 'ts', jsx: 'transform', jsxFactory: 'preact.h', jsxFragment: 'preact.Fragment',
		target: 'es2017', sourcefile: file, minify: false, legalComments: 'none',
	});
	// top-level const/let become var, as Babel's block-scoping did: the files are plain scripts that share one global
	// scope, and the client's files declare the same helper names more than once
	// and top-level classes become `var X = class X`, which is what Babel's class transform gave: a class used before
	// its definition is undefined, where a plain class declaration would throw
	return out.code.replace(/^(const|let) /gm, 'var ').replace(/^class (\w+)/gm, 'var $1 = class $1');
}

function compileDir(srcDir, destDir, ignore = []) {
	fs.mkdirSync(destDir, {recursive: true});
	let n = 0;
	for (const f of fs.readdirSync(srcDir)) {
		if (!/\.tsx?$/.test(f) || f.endsWith('.d.ts') || ignore.includes(f)) continue;
		const out = compileText(fs.readFileSync(path.join(srcDir, f), 'utf8'), f);
		fs.writeFileSync(path.join(destDir, f.replace(/\.tsx?$/, '.js')), out);
		n++;
	}
	return n;
}

function compileToFile(files, dest) {
	const parts = files.map(f => compileText(fs.readFileSync(f, 'utf8'), f));
	fs.mkdirSync(path.dirname(dest), {recursive: true});
	fs.writeFileSync(dest, parts.join('\n'));
}

function compileAll() {
	const src = ps('src');
	const js = ps('js');
	const serverJs = path.join(js, 'server');
	fs.mkdirSync(serverJs, {recursive: true});
	for (const f of [['server', 'chat-formatter.ts'], ['sim', 'teams.ts']]) {
		fs.writeFileSync(path.join(serverJs, f[1].replace('.ts', '.js')), compileText(fs.readFileSync(path.join(SERVER, ...f), 'utf8'), f[1]));
	}
	// the two animation files are bundled into data/graphics.js, as `update` does; the rest one file each
	compileDir(src, js, ['battle-animations.ts', 'battle-animations-moves.ts']);
	compileToFile([path.join(src, 'battle-animations.ts'), path.join(src, 'battle-animations-moves.ts')], ps('data', 'graphics.js'));
	// battledata.js: the dex, teams, text and log code in the order `update` joins them
	const en = ps('data', 'text', 'en.js');
	const parts = [path.join(src, 'battle-dex.ts'), path.join(src, 'battle-teams.ts'), path.join(src, 'battle-dex-data.ts'), path.join(src, 'battle-log.ts'),
		path.join(src, 'battle-log-misc.js'), path.join(serverJs, 'chat-formatter.js'), en, path.join(src, 'battle-text-parser.ts')];
	fs.writeFileSync(ps('js', 'battledata.js'), parts.map(f => {
		const raw = fs.readFileSync(f, 'utf8');
		return /\.tsx?$/.test(f) ? compileText(raw, f) : raw;
	}).join('\n'));
	fs.cpSync(path.join(src, 'oldclient'), path.join(js, 'oldclient'), {recursive: true});
}

// ---- the site ------------------------------------------------------------------------------------------------
function assemble() {
	fs.mkdirSync(SITE, {recursive: true});
	for (const d of ['js', 'data', 'style', 'fx']) {
		fs.cpSync(ps(d), path.join(SITE, d), {recursive: true, filter: s => !s.endsWith('.map')});
	}
	for (const f of ['favicon.ico', 'favicon-256.png', 'pokemonshowdownbeta.png', 'pokemonshowdownbeta@2x.png', 'iconbeta.png', 'manifest.json']) {
		if (fs.existsSync(ps(f))) fs.copyFileSync(ps(f), path.join(SITE, f));
	}
	let html = fs.readFileSync(ps('index-old.html'), 'utf8');
	html = html.replace(/<!--\s*\n[\s\S]*?-->\s*\n?/, '');   // the banner comment
	html = html.replace(/(["'(=])\/\/play\.pokemonshowdown\.com\//g, '$1/');
	html = html.replace(/\?"/g, '"');
	html = html.replace('<!-- newsid -->', '0').replace('<!-- news -->', '<p>Showdown on this Mac. Challenge Vespasian in gen9championsvgc2026regmd or gen9championsvgc2026regmdbo3.</p>');
	html = html.replace('<!-- config/head-custom.html -->', '');
	html = html.replace(/<script src="\/js\/oldclient\/clean-cookies\.php"[^>]*><\/script>\s*/, '');   // cleans play.pokemonshowdown.com cookies (PHP)
	// A few lines of the client's own script assume the page is on play.pokemonshowdown.com (names, storage) or that
	// the server speaks SockJS. Each is changed with an exact-text replacement that fails the build when the text is
	// not found, and is listed in BUILD.json.
	const patch = (file, from, to, why) => {
		const f = path.join(SITE, 'js', 'oldclient', file);
		const t = fs.readFileSync(f, 'utf8');
		if (!t.includes(from)) throw new Error(`${file}: text to change not found (${why}); the client commit changed?`);
		fs.writeFileSync(f, t.replace(from, to));
		patches.push(`oldclient/${file}: ${why}`);
	};
	patch('client.js', 'hostname === Config.routes.client ||', "hostname === Config.routes.client || hostname === '127.0.0.1' ||",
		'the page on 127.0.0.1 opens the main menu like play.pokemonshowdown.com (not the lobby, which does not exist here)');
	patch('client.js', 'if (this.get(\'userid\') !== userid) {', 'if (false) {',
		'a name change is a plain /trn NAME (no login-server round trip: there is no login server on this Mac)');
	patch('storage.js', "Storage.origin = 'https://' + Config.routes.client;", "Storage.origin = location.protocol + '//' + location.hostname;",
		'the page is its own origin, so preferences and teams come from localStorage (no iframe to another site)');
	html = html.replace(/<small>[\s\S]*?<\/small>/, '');   // the footer links (Pokedex, Replays, Forum, ...) lead off this Mac
	html = html.replace(/<!--\[if lte IE 8\]>[\s\S]*?<!\[endif\]-->\s*/, '');
	html = html.replace(/<!DOCTYPE html>/i, '<!DOCTYPE html>\n<html lang="en">') + '\n</html>\n';
	fs.writeFileSync(path.join(SITE, 'index.html'), html);
	// every address of the client's own host in a style sheet or a script is turned into one on this page's server
	// (sprites and trainer sheets: not part of the pinned copy, so they answer 404 here; nothing goes off this Mac)
	const own = /(?:https?:)?\/\/play\.pokemonshowdown\.com\//g;
	const walk = d => fs.readdirSync(d, {withFileTypes: true}).forEach(e => {
		const f = path.join(d, e.name);
		if (e.isDirectory()) return walk(f);
		if (!/\.(css|js)$/.test(e.name)) return;
		const t = fs.readFileSync(f, 'utf8');
		const u = t.replace(own, '/');
		if (u !== t) fs.writeFileSync(f, u);
	});
	for (const d of ['js', 'style', 'data']) walk(path.join(SITE, d));
	patches.push("every address of play.pokemonshowdown.com in the client's scripts and style sheets is turned into a path on the page's own server");
}

function main() {
	if (process.argv.includes('--reuse-data') && fs.existsSync(ps('data', 'pokedex.js'))) {
		// development only: keep <out>/tree and its data, redo the compile and the site
		for (const d of ['js', 'site']) fs.rmSync(d === 'js' ? ps('js') : SITE, {recursive: true, force: true});
		fs.cpSync(path.join(CLIENT, PLAY, 'js'), ps('js'), {recursive: true});
	} else {
		copyTree();
		patchBuildIndexes();
		run('build-indexes', ['--no-update']);
		run('build-learnsets', [], false);
		run('build-commands', [], false);
	}
	if (!fs.existsSync(ps('data', 'commands.js'))) fs.writeFileSync(ps('data', 'commands.js'), 'window.BattleChatCommands = window.BattleChatCommands || {};\n');
	for (const f of ['pokedex-mini.js', 'pokedex-mini-bw.js']) {
		if (!fs.existsSync(ps('data', f))) { fs.writeFileSync(ps('data', f), `exports.${f.includes('bw') ? 'BattlePokemonSpritesBW' : 'BattlePokemonSprites'} = {};\n`.replace(/^exports\./, 'window.')); skipped.push(`${f}: needs the sprite sheets, which are not part of the pinned copy; an empty table is written`); }
	}
	compileAll();
	assemble();
	process.stdout.write(JSON.stringify({ok: true, patches, skipped, esbuild: esbuild.version}) + '\n');
}

try { main(); } catch (e) { process.stderr.write(String(e && e.stack || e) + '\n'); process.exit(1); }
