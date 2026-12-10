// Observation only: preserve update/render arguments, return values and exceptions.
import { InputSystem, PanelUISystem, TransformSystem, type World } from "@iwsdk/core";
import { useAppStore } from "../lib/store";

let probe = "normal";
export function setXRProbe(value: unknown) { probe = value === "hold-video-textures" ? value : "normal"; }
export function holdVideoTextures() { return probe === "hold-video-textures"; }

type Frame = {
 start: number; probe: string; mode: string; videos: string[]; intervalMs: number | null; outsideMs: number | null;
 updateCpuMs: number; renderCpuMs: number; cpuSpanMs: number; systems: Record<string, number>;
 uploadCpuMs: number; uploadCalls: number; calls: number; triangles: number;
};
type TimerExtension = { TIME_ELAPSED_EXT: number; GPU_DISJOINT_EXT: number };
let readProfile: (() => unknown) | null = null;
export function takeXRProfile() { return readProfile?.() ?? null; }
const stats = (values: number[]) => {
 if (!values.length) return null;
 const v = values.slice().sort((a, b) => a - b);
 return { n: v.length, min: v[0], p50: v[Math.floor((v.length - 1) * .5)],
  p95: v[Math.floor((v.length - 1) * .95)], max: v[v.length - 1] };
};

export function installXRProfile(world: World, namedSystems: Map<object | undefined, string>) {
 const renderer = world.renderer, gl = renderer.getContext() as WebGL2RenderingContext;
 const active = () => renderer.xr.isPresenting && renderer.xr.getSession()?.visibilityState === "visible";
 const known = new Map<object | undefined, string>([
  [world.getSystem(InputSystem), "InputSystem"], [world.getSystem(PanelUISystem), "PanelUISystem"],
  [world.getSystem(TransformSystem), "TransformSystem"], ...namedSystems,
 ]);
 let frames: Frame[] = [], gpu: { ms: number; mode: string; videos: string[] }[] = [];
 let longTasks: { start: number; duration: number }[] = [];
 let current: Frame | null = null, lastStart: number | null = null, lastEnd: number | null = null;
 let droppedFrames = 0, disjointQueries = 0, skippedQueries = 0, renderDepth = 0, renderCompletions = 0;
 const ext = gl.getExtension("EXT_disjoint_timer_query_webgl2") as TimerExtension | null;
 const pending: { query: WebGLQuery; mode: string; videos: string[] }[] = [];
 const debug = gl.getExtension("WEBGL_debug_renderer_info");
 const device = { userAgent: navigator.userAgent, pixelRatio: renderer.getPixelRatio(),
  vendor: gl.getParameter(gl.VENDOR), renderer: gl.getParameter(gl.RENDERER),
  unmaskedRenderer: debug ? gl.getParameter(debug.UNMASKED_RENDERER_WEBGL) : null,
  contextAttributes: gl.getContextAttributes(), maxSamples: renderer.capabilities.maxSamples,
  gpuTimerSupported: ext !== null, multiviewAvailable: renderer.extensions.has("OVR_multiview2") };
 const pollGpu = () => {
  if (!ext || !pending.length) return;
  if (gl.getParameter(ext.GPU_DISJOINT_EXT)) {
   disjointQueries += pending.length;
   for (const p of pending) gl.deleteQuery(p.query);
   pending.length = 0; return;
  }
  while (pending.length && gl.getQueryParameter(pending[0].query, gl.QUERY_RESULT_AVAILABLE)) {
   const p = pending.shift()!, ms = Number(gl.getQueryParameter(p.query, gl.QUERY_RESULT)) / 1e6;
   if (Number.isFinite(ms)) { gpu.push({ ms, mode: p.mode, videos: p.videos }); if (gpu.length > 180) gpu.shift(); }
   gl.deleteQuery(p.query);
  }
 };
 const restorers: (() => void)[] = [];
 for (const [index, system] of world.getSystems().entries()) {
  const original = system.update, name = known.get(system) ?? `system-${index}:${system.constructor.name}`;
  system.update = function(delta, time) {
   const frame = current;
   if (!frame) return original.call(this, delta, time);
   const begin = performance.now();
   try { return original.call(this, delta, time); }
   finally { frame.systems[name] = (frame.systems[name] ?? 0) + performance.now() - begin; }
  };
  restorers.push(() => { system.update = original; });
 }
 const originalUpdate = world.update;
 world.update = function(delta, time) {
  current = null;
  if (!active()) { lastStart = lastEnd = null; return originalUpdate.call(this, delta, time); }
  const now = performance.now(), state = useAppStore.getState();
  current = { start: now, probe, mode: state.headDisplay.mode,
   videos: (["head", "wrist_left", "wrist_right"] as const).filter(key => state.connectionStatus === "connected" && state.getCameraEnabled(key)),
   intervalMs: lastStart === null ? null : now - lastStart, outsideMs: lastEnd === null ? null : now - lastEnd,
   updateCpuMs: 0, renderCpuMs: 0, cpuSpanMs: 0, systems: {}, uploadCpuMs: 0, uploadCalls: 0, calls: 0, triangles: 0 };
  lastStart = now;
  const frame = current;
  try { return originalUpdate.call(this, delta, time); }
  finally { frame.updateCpuMs = performance.now() - now; }
 };
 restorers.push(() => { world.update = originalUpdate; });
 // CPU time spent issuing texture uploads; GPU time is measured separately.
 const originalImage = gl.texImage2D;
 gl.texImage2D = ((...args: Parameters<typeof originalImage>) => {
  const begin = performance.now(), frame = current;
  try { return originalImage.apply(gl, args); }
  finally { if (frame) { frame.uploadCpuMs += performance.now() - begin; frame.uploadCalls++; } }
 }) as typeof originalImage;
 restorers.push(() => { gl.texImage2D = originalImage; });
 const originalSub = gl.texSubImage2D;
 gl.texSubImage2D = ((...args: Parameters<typeof originalSub>) => {
  const begin = performance.now(), frame = current;
  try { return originalSub.apply(gl, args); }
  finally { if (frame) { frame.uploadCpuMs += performance.now() - begin; frame.uploadCalls++; } }
 }) as typeof originalSub;
 restorers.push(() => { gl.texSubImage2D = originalSub; });
 const originalRender = renderer.render;
 renderer.render = function(scene, camera) {
  const frame = current;
  if (!frame || renderDepth) return originalRender.call(this, scene, camera);
  pollGpu();
  let query: WebGLQuery | null = null;
  // Sample one in ten renders; never wait for a GPU result or force a finish.
  if (ext && renderCompletions % 10 === 0) {
   if (pending.length < 8 && !gl.getQuery(ext.TIME_ELAPSED_EXT, gl.CURRENT_QUERY)) {
    query = gl.createQuery(); if (query) gl.beginQuery(ext.TIME_ELAPSED_EXT, query);
   } else skippedQueries++;
  }
  const begin = performance.now(); renderDepth++;
  try { return originalRender.call(this, scene, camera); }
  finally {
   const end = performance.now(); renderDepth--; renderCompletions++;
   frame.renderCpuMs = end - begin; frame.cpuSpanMs = end - frame.start;
   frame.calls = renderer.info.render.calls; frame.triangles = renderer.info.render.triangles;
   if (query && ext) { gl.endQuery(ext.TIME_ELAPSED_EXT); pending.push({ query, mode: frame.mode, videos: frame.videos }); }
   frames.push(frame); if (frames.length > 180) { frames.shift(); droppedFrames++; }
   lastEnd = performance.now(); current = null;
  }
 };
 restorers.push(() => { renderer.render = originalRender; });
 const observer = typeof PerformanceObserver !== "undefined" && PerformanceObserver.supportedEntryTypes.includes("longtask")
  ? new PerformanceObserver(list => {
   if (!active()) return;
   for (const entry of list.getEntries()) longTasks.push({ start: entry.startTime, duration: entry.duration });
   longTasks = longTasks.slice(-180);
  }) : null;
 observer?.observe({ type: "longtask" });
 readProfile = () => {
  const rows = frames; frames = [];
  const timers = gpu; gpu = [];
  const tasks = longTasks; longTasks = [];
  const session = renderer.xr.getSession() as (XRSession & { frameRate?: number }) | null;
  const numeric = ["intervalMs", "outsideMs", "updateCpuMs", "renderCpuMs", "cpuSpanMs", "uploadCpuMs", "uploadCalls", "calls", "triangles"] as const;
  return { version: 2, probe, device, sessionFrameRate: session?.frameRate ?? null,
   drawingBuffer: [gl.drawingBufferWidth, gl.drawingBufferHeight], contextLost: gl.isContextLost(),
   metrics: Object.fromEntries(numeric.map(key => [key, stats(rows.flatMap(r => r[key] === null ? [] : [r[key] as number]))])),
   systems: Object.fromEntries([...new Set(rows.flatMap(r => Object.keys(r.systems)))].map(key =>
    [key, stats(rows.flatMap(r => r.systems[key] === undefined ? [] : [r.systems[key]]))])),
   gpuRenderMs: stats(timers.map(r => r.ms)), gpuSamples: timers, gpuPending: pending.length,
   disjointQueries, skippedQueries, droppedFrames, longTasks: tasks, frames: rows.slice(-60) };
 };
 return () => {
  readProfile = null; probe = "normal"; observer?.disconnect();
  for (const restore of restorers.reverse()) restore();
  for (const p of pending) gl.deleteQuery(p.query);
  pending.length = 0; frames = []; gpu = []; current = null;
 };
}
