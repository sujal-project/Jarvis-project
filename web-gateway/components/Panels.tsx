'use client';

/**
 * Panels for the hidden terminal. The brain returns a `ui` object with every
 * reply that has something to show (only after the voice check passed); this
 * file turns that object into a dashboard, log table, chart, graph, file
 * viewer, timeline, switch list or diagnostic tree. Plain SVG/CSS — no
 * chart library to load.
 */
import React from 'react';

type Ui = any;

function BarChart({ labels, values, title }: { labels: string[]; values: number[]; title: string }) {
  const max = Math.max(1, ...values);
  const W = 480, H = 180, pad = 28;
  const bw = (W - pad * 2) / Math.max(1, values.length);
  return (
    <div className="panel-block">
      <div className="panel-title">{title}</div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={title}>
        {values.map((v, i) => {
          const h = ((H - pad * 2) * v) / max;
          const x = pad + i * bw + bw * 0.15;
          return (
            <g key={i}>
              <rect x={x} y={H - pad - h} width={bw * 0.7} height={h} className="bar" rx="3" />
              <text x={x + bw * 0.35} y={H - pad - h - 4} textAnchor="middle" className="bar-val">{v}</text>
              <text x={x + bw * 0.35} y={H - 8} textAnchor="middle" className="bar-lbl">{labels[i]}</text>
            </g>
          );
        })}
        <line x1={pad} y1={H - pad} x2={W - pad} y2={H - pad} className="axis" />
      </svg>
    </div>
  );
}

function Lines({ series }: { series: { times: string[]; cpu: number[]; ram: number[] } }) {
  if (!series || series.cpu.length < 2) {
    return <div className="panel-note">Graph fills in as the server collects samples (every 30 seconds).</div>;
  }
  const W = 480, H = 140;
  const pts = (arr: number[]) => arr.map((v, i) => `${(i / (arr.length - 1)) * (W - 20) + 10},${H - 10 - (Math.min(100, v) / 100) * (H - 20)}`).join(' ');
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="CPU and RAM history">
      <polyline points={pts(series.cpu)} className="line cpu" fill="none" />
      <polyline points={pts(series.ram)} className="line ram" fill="none" />
      <text x="12" y="14" className="bar-lbl">CPU (green) · RAM (amber) — last {series.cpu.length} samples</text>
    </svg>
  );
}

function Tree({ nodes, depth = 0 }: { nodes: any[]; depth?: number }) {
  return (
    <ul className="tree" style={{ paddingLeft: depth ? 18 : 0 }}>
      {nodes.map((n, i) => (
        <li key={i}>
          <span>{n.name}</span>
          {n.status && <span className={`pill ${/offline|unreach|fail/i.test(n.status) ? 'bad' : 'good'}`}>{n.status}</span>}
          {n.children && <Tree nodes={n.children} depth={depth + 1} />}
        </li>
      ))}
    </ul>
  );
}

export default function Panels({ ui }: { ui: Ui }) {
  if (!ui) return null;
  switch (ui.type) {
    case 'dashboard':
      return (
        <div className="panel">
          <div className="panel-title big">{ui.title}</div>
          <div className="cards">
            {ui.cards.map((c: any, i: number) => (
              <div className="card" key={i}>
                <div className="card-label">{c.label}</div>
                <div className="card-value">{c.value}</div>
                <div className="card-sub">{c.sub}</div>
              </div>
            ))}
          </div>
          {ui.chart && <BarChart labels={ui.chart.labels} values={ui.chart.values} title={ui.chart.title} />}
          {ui.events?.length > 0 && (
            <table className="grid">
              <tbody>{ui.events.map((r: string[], i: number) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
            </table>
          )}
        </div>
      );
    case 'logs':
      return (
        <div className="panel">
          <div className="panel-title big">{ui.title}</div>
          <div className="scroll">
            <table className="grid">
              <thead><tr>{ui.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{ui.rows.map((r: string[], i: number) => (
                <tr key={i} className={r[3] === 'denied' ? 'row-bad' : ''}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>
              ))}</tbody>
            </table>
          </div>
        </div>
      );
    case 'bar_chart':
      return <div className="panel"><BarChart labels={ui.labels} values={ui.values} title={ui.title} /></div>;
    case 'gauges':
      return (
        <div className="panel">
          <div className="panel-title big">{ui.title}</div>
          {ui.gauges.map((g: any) => (
            <div key={g.label} className="gauge">
              <span>{g.label}</span>
              <div className="gauge-track"><div className={`gauge-fill ${g.value > 85 ? 'hot' : ''}`} style={{ width: `${Math.min(100, g.value)}%` }} /></div>
              <span>{Math.round(g.value)}{g.unit}</span>
            </div>
          ))}
          <Lines series={ui.series} />
        </div>
      );
    case 'file':
      return (
        <div className="panel">
          <div className="panel-title big">{ui.title}</div>
          <pre className="viewer">{ui.text}</pre>
        </div>
      );
    case 'timeline':
      return (
        <div className="panel">
          <div className="panel-title big">{ui.title}</div>
          {ui.items.length === 0 && <div className="panel-note">Nothing has moved between devices yet.</div>}
          <ol className="timeline">
            {ui.items.map((it: any, i: number) => (
              <li key={i}><span className="t-time">{it.time}</span><span className="t-label">{it.label}</span><span className="t-sub">{it.sub}</span></li>
            ))}
          </ol>
        </div>
      );
    case 'switches':
      return (
        <div className="panel">
          <div className="panel-title big">{ui.title}</div>
          <div className="cards">
            {ui.items.map((it: any) => (
              <div className="card" key={it.name}>
                <div className="card-label">{it.name}</div>
                <div className={`card-value ${it.state === 'on' ? 'on' : 'off'}`}>{String(it.state).toUpperCase()}</div>
              </div>
            ))}
          </div>
        </div>
      );
    case 'tree':
      return (
        <div className="panel">
          <div className="panel-title big">{ui.title}</div>
          <Tree nodes={ui.nodes} />
        </div>
      );
    default:
      return null;
  }
}
