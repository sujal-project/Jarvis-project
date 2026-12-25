import assert from 'node:assert/strict';
const calls = [];
let upstream = () => ({ status: 200, json: async () => ({ reply: 'hello sir', audio_base64: 'AAA' }) });
globalThis.fetch = async (url, opts) => { calls.push({ url, opts }); return upstream(url, opts); };
process.env.RENDER_PROXY_URL = 'https://proxy.example.onrender.com';
process.env.RELAY_RETRY_DELAY_MS = '2'; process.env.RELAY_TOTAL_BUDGET_MS = '60'; // fast retries for the tests
process.env.GATEWAY_SHARED_SECRET = 'gw-secret';
const { POST } = await import('./route.ts');
const mk = (body, ip = '1.2.3.4', extra = {}) => ({
  headers: { get: (k) => ({ 'x-forwarded-for': ip, ...extra })[k.toLowerCase()] ?? null },
  json: async () => { if (body === '__bad__') throw new Error('bad json'); return body; },
});
let n = 0; const ok = (name) => console.log('  ok   ' + name);
let ip = () => '10.0.0.' + (++n);

// happy path: only whitelisted fields are forwarded, secret header is sent, upstream reply passes through
let r = await POST(mk({ text: 'lock my laptop', audio_base64: 'QUJD', evil: 'x', source: 'hacker' }, ip(), { 'x-vercel-ip-country': 'IN', 'x-vercel-ip-city': 'Mumbai' }));
assert.equal(r.status, 200); assert.equal((await r.json()).reply, 'hello sir');
let sent = JSON.parse(calls.at(-1).opts.body);
assert.equal(calls.at(-1).url, 'https://proxy.example.onrender.com/relay');
assert.equal(calls.at(-1).opts.headers['X-Gateway-Secret'], 'gw-secret');
assert.equal(sent.source, 'web-portal'); assert.equal(sent.evil, undefined); assert.equal(sent.geo, 'IN/Mumbai');
ok('happy path: whitelist, secret header, forced source=web-portal, geo');

// validation
for (const [label, body] of [['bad json', '__bad__'], ['null', null], ['list', []], ['no text', {}], ['text number', { text: 5 }], ['text blank', { text: '   ' }],
  ['text too long', { text: 'a'.repeat(501) }], ['audio too big', { text: 'hi', audio_base64: 'A'.repeat(3_000_001) }]]) {
  r = await POST(mk(body, ip())); assert.equal(r.status, 400, label);
}
ok('8 bad inputs all answered 400');

// upstream problems
upstream = () => ({ status: 502, json: async () => { throw new Error('html page'); } });
r = await POST(mk({ text: 'hi' }, ip())); assert.equal(r.status, 503); assert.match((await r.json()).reply, /waking up/);
upstream = () => { throw new Error('network down'); };
r = await POST(mk({ text: 'hi' }, ip())); assert.equal(r.status, 503);
upstream = () => ({ status: 401, json: async () => ({ reply: 'unauthorized' }) });
r = await POST(mk({ text: 'hi' }, ip())); assert.equal(r.status, 401);
ok('proxy down / HTML error / wrong secret: clean JSON, correct status');

// sleeping relay: Render drops the connection, then answers with an HTML wake-up page, then wakes up -> the visitor just gets the answer
let tries = 0; calls.length = 0;
upstream = () => { tries++; if (tries === 1) throw new Error('fetch failed'); if (tries === 2) return { status: 503, headers: { get: () => 'text/html' }, json: async () => { throw new Error('html'); } }; return { status: 200, headers: { get: () => 'application/json' }, json: async () => ({ reply: 'awake' }) }; };
r = await POST(mk({ text: 'hi' }, ip())); assert.equal(r.status, 200); assert.equal((await r.json()).reply, 'awake'); assert.equal(calls.length, 3);
ok('sleeping relay: retried until it woke up, visitor got the real answer');

// a real JSON answer is final: never retried, so a command can never run twice
calls.length = 0;
upstream = () => ({ status: 502, headers: { get: () => 'application/json' }, json: async () => ({ reply: 'Brain unreachable.' }) });
r = await POST(mk({ text: 'hi' }, ip())); assert.equal(r.status, 502); assert.equal(calls.length, 1);
upstream = () => ({ status: 401, headers: { get: () => 'application/json' }, json: async () => ({ reply: 'unauthorized' }) });
calls.length = 0; r = await POST(mk({ text: 'hi' }, ip())); assert.equal(r.status, 401); assert.equal(calls.length, 1);
ok('JSON answers (even errors) are final and not retried');

// rate limit: 10 per minute per IP, then 429; another visitor unaffected
upstream = () => ({ status: 200, json: async () => ({ reply: 'ok' }) });
const same = '9.9.9.9'; let last;
for (let i = 0; i < 11; i++) last = await POST(mk({ text: 'hi' }, same));
assert.equal(last.status, 429); assert.equal(last.headers['Retry-After'], '60');
r = await POST(mk({ text: 'hi' }, '8.8.8.8')); assert.equal(r.status, 200);
ok('11th request in a minute -> 429, other visitors unaffected');

// panel_open ping
calls.length = 0;
r = await POST(mk({ event: 'panel_open' }, ip())); assert.equal(r.status, 200);
await new Promise((res) => setTimeout(res, 20));
assert.ok(calls.some((c) => c.url.endsWith('/event')), 'panel_open must reach the proxy /event');
ok('panel_open reaches proxy /event');

// missing config
delete process.env.RENDER_PROXY_URL;
r = await POST(mk({ text: 'hi' }, ip())); assert.equal(r.status, 500); assert.match((await r.json()).reply, /not configured/);
ok('missing env vars -> clear 500 message');
console.log('ALL ROUTE TESTS PASSED');

// ---- round 2: new behaviour ----
process.env.RENDER_PROXY_URL = ' https://proxy.example.onrender.com/// ';
upstream = () => ({ status: 200, json: async () => ({ reply: 'ok' }) });
calls.length = 0;
r = await POST(mk({ text: 'hi' }, ip())); assert.equal(calls.at(-1).url, 'https://proxy.example.onrender.com/relay');
ok('trailing slashes / spaces in RENDER_PROXY_URL are cleaned');

// panel_open is AWAITED before the route replies
let finished = false;
upstream = () => new Promise((res) => setTimeout(() => { finished = true; res({ status: 200, json: async () => ({}) }); }, 60));
r = await POST(mk({ event: 'panel_open' }, ip())); assert.equal(finished, true);
ok('panel_open ping is awaited (not lost when Vercel freezes the function)');

// slow upstream -> our own clean 504 (AbortSignal fires)
upstream = (url, opts) => new Promise((_, rej) => opts.signal.addEventListener('abort', () => { const e = new Error('t'); e.name = 'TimeoutError'; rej(e); }));
const realTimeout = AbortSignal.timeout; AbortSignal.timeout = () => { const c = new AbortController(); setTimeout(() => c.abort(), 30); return c.signal; };
r = await POST(mk({ text: 'hi' }, ip())); AbortSignal.timeout = realTimeout;
assert.equal(r.status, 504); assert.match((await r.json()).reply, /took too long/);
ok('slow upstream -> clean 504 JSON message');
console.log('ALL ROUTE TESTS PASSED (round 2)');

// ---- round 3: phones send a recording WITHOUT text; the server transcribes it ----
process.env.RENDER_PROXY_URL = 'https://proxy.example.onrender.com';
upstream = () => ({ status: 200, json: async () => ({ reply: 'It is ten past ten, sir.' }) });
calls.length = 0;
r = await POST(mk({ audio_base64: 'A'.repeat(5000) }, ip()));
assert.equal(r.status, 200);
sent = JSON.parse(calls.at(-1).opts.body);
assert.equal(sent.text, ''); assert.equal(sent.audio_base64.length, 5000); assert.equal(sent.source, 'web-portal');
ok('a recording alone (no text) is forwarded with empty text');

r = await POST(mk({ text: '   ', audio_base64: 'A'.repeat(5000) }, ip())); assert.equal(r.status, 200);
ok('blank text plus a recording is accepted as a recording');

for (const [label, body] of [['nothing at all', {}], ['tiny recording only', { audio_base64: 'A'.repeat(500) }],
  ['text AND oversized audio', { text: 'hi', audio_base64: 'A'.repeat(3_000_001) }], ['audio is not a string', { audio_base64: 12345 }]]) {
  r = await POST(mk(body, ip())); assert.equal(r.status, 400, label);
}
ok('empty requests, tiny recordings and oversized audio are still refused');

calls.length = 0;
r = await POST(mk({ text: 'what time is it' }, ip())); assert.equal(r.status, 200);
assert.equal(JSON.parse(calls.at(-1).opts.body).audio_base64, undefined);
ok('text without a recording still works as before');
upstream = () => ({ status: 200, json: async () => ({ reply: 'ok', heard: 'what time is it' }) });
r = await POST(mk({ audio_base64: 'A'.repeat(5000) }, ip()));
assert.equal((await r.json()).heard, 'what time is it');
ok('what the server heard is passed back to the screen');
console.log('ALL ROUTE TESTS PASSED (round 3)');
