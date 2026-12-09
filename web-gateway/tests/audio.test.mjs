import assert from 'node:assert/strict';
import { isMobileBrowser, pickMimeType, rmsLevel, SilenceDetector } from './audioCapture.ts';

let n = 0; const ok = (name) => { n++; console.log('  ok   ' + name); };

// ---- phones vs desktops
const ANDROID = 'Mozilla/5.0 (Linux; Android 14; V2312) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36';
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1';
const WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36';
const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15';
assert.equal(isMobileBrowser(ANDROID, 5, 'Linux armv8l'), true);
assert.equal(isMobileBrowser(IPHONE, 5, 'iPhone'), true);
assert.equal(isMobileBrowser(MAC, 5, 'MacIntel'), true);        // an iPad that reports itself as a Mac (it has a touch screen)
assert.equal(isMobileBrowser(WINDOWS, 0, 'Win32'), false);
assert.equal(isMobileBrowser(WINDOWS, 10, 'Win32'), false);     // a Windows laptop with a touch screen is still a laptop
assert.equal(isMobileBrowser(MAC, 0, 'MacIntel'), false);
ok('phones and iPads record audio only; Windows and Mac laptops keep browser speech-to-text');

// ---- recording format
assert.equal(pickMimeType((t) => true), 'audio/webm;codecs=opus');
assert.equal(pickMimeType((t) => t === 'audio/mp4'), 'audio/mp4');                // iPhone Safari
assert.equal(pickMimeType((t) => t === 'audio/webm'), 'audio/webm');
assert.equal(pickMimeType(() => false), '');                                      // let the browser choose
ok('recording format: webm on Chrome, mp4 on iPhone, or the browser default');

// ---- loudness
assert.equal(rmsLevel([]), 0);
assert.equal(rmsLevel([0, 0, 0]), 0);
assert.ok(Math.abs(rmsLevel([0.5, -0.5, 0.5, -0.5]) - 0.5) < 1e-9);
ok('loudness measure');

// ---- finishing by itself after you stop speaking
function run(levels, opts = {}) {            // levels: array of [ms, level]
  const d = new SilenceDetector(opts, 0);
  for (const [ms, level] of levels) {
    const v = d.update(level, ms);
    if (v !== 'continue') return { verdict: v, at: ms, heard: d.heardSpeech };
  }
  return { verdict: 'continue', at: null, heard: d.heardSpeech };
}
const series = (from, to, level, step = 100) => { const out = []; for (let t = from; t < to; t += step) out.push([t, level]); return out; };

// quiet room (0.005), speaks from 0.5 s to 2.0 s, then quiet: should stop about 1.3 s after the speech ends (~3.3 s)
let r = run([...series(0, 500, 0.005), ...series(500, 2000, 0.12), ...series(2000, 6000, 0.006)]);
assert.equal(r.verdict, 'stop'); assert.ok(r.at >= 3200 && r.at <= 3500, r.at); assert.equal(r.heard, true);
ok('stops about 1.3 s after you stop speaking');

// a noisy room (0.05 steady): speech must stand out from it, silence is the steady noise
r = run([...series(0, 500, 0.05), ...series(500, 2000, 0.30), ...series(2000, 6000, 0.05)]);
assert.equal(r.verdict, 'stop'); assert.ok(r.at >= 3200 && r.at <= 3500, r.at);
r = run([...series(0, 9000, 0.05)]);
assert.notEqual(r.heard, true);                                                    // steady noise alone is never "speech"
ok('works in a noisy room: only louder-than-the-room counts as speech');

// nobody speaks: gives up with "nothing" after 6 s
r = run(series(0, 9000, 0.005));
assert.equal(r.verdict, 'nothing'); assert.ok(r.at >= 6000 && r.at < 6200, r.at); assert.equal(r.heard, false);
ok('nobody speaks: gives up after 6 s');

// a short pause between words does not cut you off
r = run([...series(0, 500, 0.005), ...series(500, 1200, 0.12), ...series(1200, 2000, 0.006), ...series(2000, 3000, 0.12), ...series(3000, 8000, 0.006)]);
assert.equal(r.verdict, 'stop'); assert.ok(r.at >= 4300 && r.at <= 4500, r.at);   // after the SECOND phrase, not the pause
ok('a 0.8 s pause inside a sentence does not cut you off');

// non-stop speech is cut at the hard limit
r = run(series(0, 12000, 0.2));
assert.equal(r.verdict, 'stop'); assert.ok(r.at >= 9000 && r.at < 9200, r.at);
ok('hard limit of 9 s');

// speaking AT ONCE (during the first 300 ms) must not be mistaken for room noise
r = run([[0, 0.3], [100, 0.3], [200, 0.3], ...series(300, 1500, 0.3), ...series(1500, 6000, 0.005)]);
assert.equal(r.verdict, 'stop'); assert.equal(r.heard, true); assert.ok(r.at >= 2700 && r.at <= 3000, r.at);
ok('speaking right after the tap is still heard');
console.log('ALL AUDIO TESTS PASSED (' + n + ')');
