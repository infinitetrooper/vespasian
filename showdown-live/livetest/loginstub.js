'use strict';
// A login server for tests of live mode (checks 8.11e, 8.12): listens on 127.0.0.1 only, makes an RSA key for this
// run, and signs the assertion Showdown's login step expects. The local server is started trusting this key.
// It accepts any password and never reads, keeps or logs it.
//
//   new LoginStub({userType}) ; await stub.start() -> {port, url, keyId, publicKey}      stub.close()
//   POST /action.php  act=login&name=NAME&pass=...&challstr=KEYID|CHALLENGE -> "]" + {"actionsuccess": true, "assertion"}
//   POST /action.php  act=upkeep&challstr=...                               -> "]" + {"loggedin": false}

const crypto = require('node:crypto');
const http = require('node:http');

const KEY_ID = 4;

class LoginStub {
	/** userType: Showdown's kind of account, 2 a registered one, 10 one in its bot registry (pinned server/users.ts) */
	constructor({userType = 2} = {}) {
		this.userType = userType;
		const {publicKey, privateKey} = crypto.generateKeyPairSync('rsa', {modulusLength: 2048});
		this.publicKey = publicKey.export({type: 'spki', format: 'pem'});
		this.privateKey = privateKey;
		this.keyId = KEY_ID;
		this.server = null;
		this.port = null;
		this.logins = 0;
	}

	assertion(name, challstr) {
		const challenge = String(challstr).split('|').slice(1).join('|');
		const userid = String(name).toLowerCase().replace(/[^a-z0-9]+/g, '');
		const data = `${challenge},${userid},${this.userType},${Math.floor(Date.now() / 1000)},localhost`;
		const sig = crypto.createSign('RSA-SHA1').update(data).sign(this.privateKey, 'hex');
		return `${data};${sig}`;
	}

	start() {
		return new Promise((resolve, reject) => {
			this.server = http.createServer((req, res) => {
				let body = '';
				req.on('data', d => { body += d; });
				req.on('end', () => {
					const form = new URLSearchParams(body);     // 'pass' is never read
					let out;
					if (form.get('act') === 'login' && form.get('name') && form.get('challstr')) {
						this.logins++;
						out = {actionsuccess: true, assertion: this.assertion(form.get('name'), form.get('challstr')),
							curuser: {loggedin: true, userid: String(form.get('name')).toLowerCase().replace(/[^a-z0-9]+/g, '')}};
					} else if (form.get('act') === 'upkeep') {
						out = {loggedin: false};
					} else {
						out = {actionsuccess: false, actionerror: 'unsupported'};
					}
					res.writeHead(200, {'content-type': 'text/plain'});
					res.end(']' + JSON.stringify(out));
				});
			});
			this.server.once('error', reject);
			this.server.listen(0, '127.0.0.1', () => {
				this.port = this.server.address().port;
				resolve({port: this.port, url: `http://127.0.0.1:${this.port}/action.php`, keyId: this.keyId, publicKey: this.publicKey});
			});
		});
	}

	close() {
		return new Promise(resolve => (this.server ? this.server.close(() => resolve()) : resolve()));
	}
}

module.exports = {LoginStub, KEY_ID};
