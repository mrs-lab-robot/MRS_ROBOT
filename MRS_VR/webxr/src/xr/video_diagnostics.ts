import { takeXRProfile, setXRProbe, holdVideoTextures } from "./xr_profile";
// T1-T5 use performance.now(); T0 is ROS publish time in server epoch milliseconds.
// T5 is onBeforeRender submission, not GPU completion or physical scan-out.
export type FrameTiming = {
 view: string; t0: number; t1: number; t2: number | null; t3: number | null;
 t4: number | null; t5: number | null; queue: number; outcome: string;
 offsetMs: number | null; clockErrorMs: number | null; mode: string; renderMode: string | null;
};
const url = new URL('/samples', typeof location === 'undefined' ? 'https://localhost' : location.href);
url.port = '4444';
const clientId = typeof crypto === 'undefined' ? '' : Array.from(crypto.getRandomValues(new Uint32Array(2))).join('-');
let records: FrameTiming[] = [];
const latest = new Map<string, FrameTiming>();
let clock: { offset: number; error: number; at: number } | null = null;
let mode = 'unknown', timer: number | null = null, uploading = false, syncing = false;
let lastXR = 0, xrMode = '', xrIntervals: number[] = [], xrFrames = 0;
let discarded = 0, resets = 0, lastReport = 0, sequence = 0;
const request = async (path: string, init?: RequestInit) => {
 const endpoint = new URL(url); endpoint.pathname = path;
 const controller = new AbortController(), timeout = window.setTimeout(() => controller.abort(), 3000);
 try { return await fetch(endpoint, { ...init, cache: 'no-store', signal: controller.signal }); }
 finally { window.clearTimeout(timeout); }
};

async function syncClock() {
 if (syncing) return;
 syncing = true;
 try {
  let best: { offset: number; error: number; at: number } | null = null;
  for (let i = 0; i < 5; i++) {
   const c0 = performance.now(), response = await request('/clock');
   if (!response.ok) return;
   const value = await response.json(), c3 = performance.now();
   const network = (c3 - c0) - (value.sendMs - value.receiveMs);
   if (!Number.isFinite(network) || network < 0) continue;
   const sample = { offset: ((value.receiveMs - c0) + (value.sendMs - c3)) / 2, error: network / 2, at: c3 };
   if (!best || sample.error < best.error) best = sample;
  }
  if (best && timer !== null) clock = best;
 } catch { /* Diagnosis must never interrupt video/control. */ }
 finally { syncing = false; }
}

export function receivedVideoFrame(view: string, timestamp: number, queue: number, t1: number): FrameTiming {
 const valid = clock && t1 - clock.at < 60000 ? clock : null;
 const row: FrameTiming = { view, t0: timestamp / 1000, t1, t2: null, t3: null, t4: null, t5: null,
  queue, outcome: 'received', renderMode: null, offsetMs: valid?.offset ?? null, clockErrorMs: valid?.error ?? null, mode };
 records.push(row);
 if (records.length > 360) { records.shift(); discarded++; }
 return row;
}

export function canvasVideoFrame(row: FrameTiming) {
 row.outcome = 'canvas'; latest.set(row.view, row);
}
export function resetVideoDiagnostics(view: string) { latest.delete(view); resets++; }
export function submitVideoFrame(view: string) {
 if (holdVideoTextures()) return;
 const row = latest.get(view);
 if (row && row.t5 === null && row.t4 !== null) {
  row.t5 = performance.now(); row.renderMode = mode; row.outcome = 'render-submitted';
 }
}

export function tickVideoDiagnostics(nextMode: string, visibleXR: boolean) {
 const now = performance.now();
 mode = nextMode;
 if (xrMode !== mode) { xrIntervals = []; xrFrames = 0; xrMode = mode; }
 if (!visibleXR) lastXR = 0;
 if (!visibleXR) return;
 if (lastXR) xrIntervals.push(now - lastXR);
 if (xrIntervals.length > 360) xrIntervals.shift();
 lastXR = now; xrFrames++;
}

export function summarize(values: number[]) {
 const sorted = values.filter(Number.isFinite).sort((a, b) => a - b);
 if (!sorted.length) return null;
 const quantile = (p: number) => sorted[Math.floor((sorted.length - 1) * p)];
 return { n: sorted.length, min: sorted[0], p50: quantile(.5), p95: quantile(.95), max: sorted[sorted.length - 1] };
}

async function report() {
 if (uploading) return;
 const now = performance.now();
 if (!clock || now - clock.at > 30000) void syncClock();
 // Wait up to 2s for decode/render; preserve null for stages that never happened.
 const ready = records.filter(r => r.t5 !== null || now - r.t1 > 2000);
 records = records.filter(r => r.t5 === null && now - r.t1 <= 2000);
 const intervals = xrIntervals; xrIntervals = [];
 const frames = xrFrames; xrFrames = 0;
 const elapsed = now - lastReport; lastReport = now;
 if (!ready.length && !frames) return;
 const streams: Record<string, unknown> = {};
 for (const view of new Set(ready.map(r => `${r.view}/${r.mode}`))) {
  const rows = ready.filter(r => `${r.view}/${r.mode}` === view);
  const delta = (a: keyof FrameTiming, b: keyof FrameTiming) => summarize(rows.flatMap(r =>
   typeof r[a] === 'number' && typeof r[b] === 'number' ? [(r[b] as number) - (r[a] as number)] : []));
  streams[view] = { frames: rows.length, submitted: rows.filter(r => r.t5 !== null).length,
   receiveAgeMs: summarize(rows.flatMap(r => r.offsetMs === null ? [] : [r.t1 + r.offsetMs - r.t0])),
   submitDecodeMs: delta('t1', 't2'), decodeMs: delta('t2', 't3'), canvasMs: delta('t3', 't4'),
   waitRenderMs: delta('t4', 't5'), renderAgeMs: summarize(rows.flatMap(r =>
    r.offsetMs === null || r.t5 === null ? [] : [r.t5 + r.offsetMs - r.t0])),
   queue: summarize(rows.map(r => r.queue)) };
 }
 const packet = { clientId, sequence: ++sequence, mode, elapsedMs: elapsed,
  clientNow: now, clock: clock && { offsetMs: clock.offset, errorMs: clock.error, ageMs: now - clock.at },
  xr: { frames, fps: intervals.length ? 1000 * intervals.length / intervals.reduce((a, b) => a + b, 0) : null,
   intervalMs: summarize(intervals), gapsOver50ms: intervals.filter(v => v > 50).length },
  discarded, resets, streams, samples: ready, xrProfile: takeXRProfile() };
 uploading = true;
 try {
  const response = await request('/samples', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(packet) });
  if (response.ok) setXRProbe((await response.json()).xrProbe);
 }
 catch { /* Bounded, best-effort telemetry; never backlog video for logging. */ }
 finally { uploading = false; }
}

export function startVideoDiagnostics() {
 if (timer !== null) return;
 lastReport = performance.now(); void syncClock();
 timer = window.setInterval(() => void report(), 1000);
}
export function stopVideoDiagnostics() {
 if (timer !== null) window.clearInterval(timer);
 timer = null; records = []; latest.clear(); lastXR = 0; xrIntervals = []; xrFrames = 0; clock = null;
}
