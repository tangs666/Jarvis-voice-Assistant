"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const M = require(path.resolve(__dirname, "../../src/jarvis/web_ui/static/brain_math.js"));

// 1. Baseline & monotonic growthTargets
assert.deepEqual(M.growthTargets(0), { somas: 28, fibers: 480, synNodes: 64 });

const g1 = M.growthTargets(1);
const g12 = M.growthTargets(12);
const g80 = M.growthTargets(80);
const g150 = M.growthTargets(150);
const gCap = M.growthTargets(10000);

assert.ok(g1.somas > 28, `expected g1.somas > 28, got ${g1.somas}`);
assert.ok(g12.somas > g1.somas);
assert.ok(g80.somas > g12.somas);
assert.ok(g150.somas > g80.somas);

assert.ok(g1.fibers > 480);
assert.ok(g12.fibers > g1.fibers);
assert.ok(g80.fibers > g12.fibers);
assert.ok(g150.fibers >= g80.fibers);

assert.ok(g1.synNodes > 64);
assert.ok(g12.synNodes > g1.synNodes);
assert.ok(g80.synNodes > g12.synNodes);
assert.ok(g150.synNodes >= g80.synNodes);

assert.deepEqual(gCap, { somas: 160, fibers: 960, synNodes: 160 });

// 2. Dynamic buildNeuronSpecs scaling
const n28 = M.buildNeuronSpecs(28, 424242);
assert.equal(n28.somas.length, 28);
assert.equal(n28.axons.length, 106);

const n43 = M.buildNeuronSpecs(43, 424242);
assert.equal(n43.somas.length, 43);
assert.ok(n43.axons.length > 106 && n43.axons.length <= 480, `unexpected n43 axons: ${n43.axons.length}`);

const n160 = M.buildNeuronSpecs(160, 424242);
assert.equal(n160.somas.length, 160);
assert.ok(n160.axons.length <= 480, `axons exceeded cap: ${n160.axons.length}`);
assert.ok(n160.dendrites.length < 4000, `dendrites exceeded density cap: ${n160.dendrites.length}`);

// 3. Scaled fiber & synapse generation
const f528 = M.buildFiberSpecs(528, 20261227);
assert.equal(f528.length, 528);

const s74 = M.buildSynapseLinks(74, 9001);
assert.equal(s74.nodes.length, 74);
assert.ok(s74.edges.length >= 90 && s74.edges.length <= 600, `unexpected s74 edges: ${s74.edges.length}`);

console.log("brain_growth smoke ok");
