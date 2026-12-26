// node --test reporter of tools/v2/regress.py: one JSON line per finished test, named by its path of suites.
// {"id": "a > b", "outcome": "passed" | "failed" | "skipped", "why"}. A suite that failed only because a test inside it
// failed is left out: the test itself is listed.
export default async function * report(source) {
	const stack = [];
	for await (const ev of source) {
		const d = ev.data;
		if (ev.type === 'test:start') {
			stack.length = d.nesting;
			stack[d.nesting] = d.name;
		} else if (ev.type === 'test:pass' || ev.type === 'test:fail') {
			stack.length = d.nesting;
			stack[d.nesting] = d.name;
			const e = d.details && d.details.error;
			if (ev.type === 'test:fail' && e && e.failureType === 'subtestsFailed') continue;
			const cause = e && (e.cause && (e.cause.message || String(e.cause)) || e.message) || '';
			yield JSON.stringify({id: stack.join(' > '), outcome: ev.type === 'test:fail' && d.todo === undefined ? 'failed' :
				d.skip !== undefined ? 'skipped' : 'passed', why: String(cause).slice(0, 2000)}) + '\n';
		}
	}
}
