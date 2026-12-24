'use strict';
// node showdown-live/livetest/bot_loginstub.js --runtime DIR
// Starts the login stub on 127.0.0.1, writes its public key to DIR/loginstub-key.pem and prints one JSON line
// {"ready": true, "port", "url", "key_id", "key_file"}. Stops on SIGTERM / SIGINT.

const fs = require('node:fs');
const path = require('node:path');
const {LoginStub} = require('./loginstub');

const i = process.argv.indexOf('--runtime');
const runtime = path.resolve(i >= 0 ? process.argv[i + 1] : '.');

(async () => {
	const stub = new LoginStub();
	const info = await stub.start();
	fs.mkdirSync(runtime, {recursive: true});
	const keyFile = path.join(runtime, 'loginstub-key.pem');
	fs.writeFileSync(keyFile, info.publicKey);
	process.stdout.write(JSON.stringify({ready: true, port: info.port, url: info.url, key_id: info.keyId, key_file: keyFile}) + '\n');
	for (const sig of ['SIGTERM', 'SIGINT']) process.on(sig, () => { stub.close().then(() => process.exit(0)); });
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
