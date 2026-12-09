#!/usr/bin/env bash
# Runs the Vercel route (app/api/log/route.ts) against fake Next.js + a fake network. Needs Node 22.6 or newer.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"
mkdir -p "$T/node_modules/next"
echo '{"type":"module"}' > "$T/package.json"
echo '{"name":"next","type":"module","exports":{"./server":"./server.js"}}' > "$T/node_modules/next/package.json"
cat > "$T/node_modules/next/server.js" <<'JS'
export class NextRequest {}
export class NextResponse {
  constructor(data, init = {}) { this._d = data; this.status = init.status || 200; this.headers = init.headers || {}; }
  static json(data, init) { return new NextResponse(data, init); }
  async json() { return this._d; }
}
JS
cp "$HERE/../app/api/log/route.ts" "$T/route.ts"
cp "$HERE/route.test.mjs" "$T/test.mjs"
cp "$HERE/../components/audioCapture.ts" "$T/audioCapture.ts"
cp "$HERE/audio.test.mjs" "$T/audio.test.mjs"
cd "$T" && node --experimental-strip-types --no-warnings test.mjs && node --experimental-strip-types --no-warnings audio.test.mjs
