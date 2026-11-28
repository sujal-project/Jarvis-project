import HiddenTerminal from '@/components/HiddenTerminal';

/**
 * Drop this into your existing portfolio-resume-nu-nine site:
 *   1. Copy components/HiddenTerminal.tsx into your project.
 *   2. Add `<HiddenTerminal />` once, near the bottom of your root layout.
 *   3. Add `data-jarvis-logo` to your name/logo element for the triple-tap trigger.
 *   4. Set RENDER_PROXY_URL and GATEWAY_SHARED_SECRET in Vercel's env settings.
 */
export default function Home() {
  return (
    <main style={{ padding: '4rem 2rem', maxWidth: 720, margin: '0 auto' }}>
      <h1 data-jarvis-logo style={{ cursor: 'default' }}>Sujal Gaikwad</h1>
      <p>Software Engineer — Python, Go, TypeScript, Next.js</p>
      <p style={{ opacity: 0.5, fontSize: 12 }}>
        (this demo page shows where the hidden entry point attaches — triple-click the name above,
        or type "openjarvis" anywhere on the page)
      </p>
      <HiddenTerminal />
    </main>
  );
}
