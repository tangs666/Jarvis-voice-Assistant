"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const M = require(path.resolve(__dirname, "../../src/jarvis/web_ui/static/brain_math.js"));

function assertClose(actual, expected, eps, msg) {
  assert.ok(Math.abs(actual - expected) <= eps, `${msg || "mismatch"}: got ${actual}, expected ${expected}`);
}

// 1. Matrix multiply, column-major translation, lookAt, perspective, projectToScreen
const view = M.mat4LookAt([0, 0, 8], [0, 0, 0], [0, 1, 0]);
const proj = M.mat4Perspective((45 * Math.PI) / 180, 800 / 600, 0.1, 100.0);
const vp = M.mat4Multiply(proj, view);
assert.equal(vp.length, 16);

const pView = M.mat4MulVec4(view, [1, 2, 0, 1]);
assertClose(pView[0], 1, 1e-5, "view x");
assertClose(pView[1], 2, 1e-5, "view y");
assertClose(pView[2], -8, 1e-5, "view z");

const pClip = M.mat4MulVec4(vp, [0, 0, 0, 1]);
assertClose(pClip[3], 8, 1e-5, "clip w");

const scr = M.projectToScreen([0, 0, 0], view, proj, 800, 600);
assert.equal(scr.behind, false);
assertClose(scr.x, 400, 1e-4, "screen center x");
assertClose(scr.y, 300, 1e-4, "screen center y");

// Column-major translation check
const tr = new Float32Array([
  1, 0, 0, 0,
  0, 1, 0, 0,
  0, 0, 1, 0,
  5, -3, 2, 1,
]);
const trOut = M.mat4MulVec4(tr, [1, 2, 3, 1]);
assert.deepEqual(trOut, [6, -1, 5, 1]);

// 2. rayFromScreen & raySphere
const ray = M.rayFromScreen(400, 300, 800, 600, [0, 0, 8], [0, 0, 0], (45 * Math.PI) / 180);
assertClose(ray.dir[0], 0, 1e-6, "ray dir x");
assertClose(ray.dir[1], 0, 1e-6, "ray dir y");
assertClose(ray.dir[2], -1, 1e-6, "ray dir z");

const tHit = M.raySphere([0, 0, 8], [0, 0, -1], [0, 0, 0], 2);
assert.notEqual(tHit, null);
assertClose(tHit, 6, 1e-6, "raySphere hit t");
assert.equal(M.raySphere([0, 0, 8], [1, 0, 0], [0, 0, 0], 2), null);

// 3. rayPlane
const planeHit = M.rayPlane([0, 0, 5], [0, 0, -1], [0, 0, 0], [0, 0, 1]);
assert.notEqual(planeHit, null);
assertClose(planeHit[0], 0, 1e-6);
assertClose(planeHit[1], 0, 1e-6);
assertClose(planeHit[2], 0, 1e-6);
assert.equal(M.rayPlane([0, 0, 5], [1, 0, 0], [0, 0, 0], [0, 0, 1]), null);

// 4. bezier3 & segmentBezierOnPaths
assert.deepEqual(M.bezier3([0, 0, 0], [1, 1, 1], [2, 0, 0], 0), [0, 0, 0]);
assert.deepEqual(M.bezier3([0, 0, 0], [1, 1, 1], [2, 0, 0], 1), [2, 0, 0]);
const p1a = [0, 0, 0], p1b = [1, 2, 0], p1c = [2, 0, 0];
const p2a = [2, 0, 0], p2b = [3, -2, 0], p2c = [4, 0, 0];
assert.deepEqual(M.segmentBezierOnPaths(p1a, p1b, p1c, p2a, p2b, p2c, 0), p1a);
assert.deepEqual(M.segmentBezierOnPaths(p1a, p1b, p1c, p2a, p2b, p2c, 0.5), M.bezier3(p1a, p1b, p1c, 0.5));
assert.deepEqual(M.segmentBezierOnPaths(p1a, p1b, p1c, p2a, p2b, p2c, 1.0), p1c);
assert.deepEqual(M.segmentBezierOnPaths(p1a, p1b, p1c, p2a, p2b, p2c, 1.5), M.bezier3(p2a, p2b, p2c, 0.5));
assert.deepEqual(M.segmentBezierOnPaths(p1a, p1b, p1c, p2a, p2b, p2c, 2.0), p2c);

// 5. fibonacciSphere(96)
const fib = M.fibonacciSphere(96);
assert.equal(fib.length, 96);
const keys = new Set();
for (const p of fib) {
  assertClose(M.vLen(p), 1.0, 1e-6, "fib unit length");
  keys.add(`${p[0].toFixed(3)},${p[1].toFixed(3)},${p[2].toFixed(3)}`);
}
assert.equal(keys.size, 96);

// 6. coreDisplaceDir & mulberry32
assert.equal(M.coreDisplaceDir([1, 0, 0], 0, 0), 1);
const r1 = M.mulberry32(123);
const r2 = M.mulberry32(123);
for (let i = 0; i < 10; i++) {
  assert.equal(r1(), r2());
}

// 7. Batch 8 procedural geometry: bezier4, buildFiberSpecs, buildSynapseLinks, buildNeuronSpecs
assert.deepEqual(M.bezier4([0, 0, 0], [1, 2, 0], [2, -2, 0], [3, 0, 0], 0), [0, 0, 0]);
assert.deepEqual(M.bezier4([0, 0, 0], [1, 2, 0], [2, -2, 0], [3, 0, 0], 1), [3, 0, 0]);

const fibers = M.buildFiberSpecs(480, 20261227);
assert.equal(fibers.length, 480);
const kinds = new Set();
for (const f of fibers) {
  kinds.add(f.kind);
  for (const v of [f.p0, f.p1, f.c]) {
    assert.equal(v.length, 3);
    assert.ok(v.every((x) => Number.isFinite(x)), "fiber vector must be finite");
  }
}
assert.ok(kinds.has("core_through") && kinds.has("shell_arc") && kinds.has("outer_spike"));

const syn = M.buildSynapseLinks(64, 9001);
assert.equal(syn.nodes.length, 64);
assert.ok(syn.edges.length >= 90 && syn.edges.length <= 260, `unexpected syn edges: ${syn.edges.length}`);
const synSeen = new Set();
for (const [a, b] of syn.edges) {
  assert.notEqual(a, b, "no self-loop in synapse links");
  const key = `${Math.min(a, b)}_${Math.max(a, b)}`;
  assert.ok(!synSeen.has(key), "no duplicate undirected synapse link");
  synSeen.add(key);
}

const neu = M.buildNeuronSpecs(28, 424242);
assert.equal(neu.somas.length, 28);
assert.ok(neu.dendrites.some((d) => d.level === 1));
assert.ok(neu.dendrites.some((d) => d.level === 2));
assert.ok(neu.dendrites.some((d) => d.level === 3));
assert.ok(neu.axons.length >= 60 && neu.axons.length <= 120, `unexpected axon count: ${neu.axons.length}`);
const axSeen = new Set();
for (const ax of neu.axons) {
  assert.notEqual(ax.a, ax.b, "no self-loop in axons");
  const key = `${Math.min(ax.a, ax.b)}_${Math.max(ax.a, ax.b)}`;
  assert.ok(!axSeen.has(key), "no duplicate axon");
  axSeen.add(key);
}

console.log("brain_math smoke ok");
