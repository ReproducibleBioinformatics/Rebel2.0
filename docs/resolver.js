// REBEL 2.0 prototype - browser port of src/rebel/resolver.py.
// Same algorithm, same inputs (the exported index), same plan.
"use strict";

const BASE_PACKAGES = new Set([
  "R", "base", "compiler", "datasets", "graphics", "grDevices", "grid",
  "methods", "parallel", "splines", "stats", "stats4", "tcltk", "tools", "utils",
]);

function parseVersion(v) {
  return String(v).trim().split(/[.-]/).filter(Boolean).map((p) => {
    const m = p.match(/^\d+/);
    return m ? parseInt(m[0], 10) : 0;
  });
}

function compareVersions(a, b) {
  const ta = parseVersion(a), tb = parseVersion(b);
  const n = Math.max(ta.length, tb.length);
  for (let i = 0; i < n; i++) {
    const x = ta[i] || 0, y = tb[i] || 0;
    if (x !== y) return x < y ? -1 : 1;
  }
  return 0;
}

function satisfiesVersion(version, op, wanted) {
  if (!op) return true;
  const c = compareVersions(version, wanted);
  switch (op) {
    case ">=": return c >= 0;
    case ">": return c > 0;
    case "<=": return c <= 0;
    case "<": return c < 0;
    case "==": case "=": return c === 0;
    case "!=": return c !== 0;
    default: return false;
  }
}

// A candidate: {name, version, ecosystem, repository, path, deps: [{name, op, version}]}
function expandIndex(index) {
  const byName = new Map();
  for (const [name, entries] of Object.entries(index.packages)) {
    const cands = entries.map(([version, repo, path, deps]) => ({
      name, version, path,
      ecosystem: index.repos[repo][0],
      repository: index.repos[repo][1],
      deps: deps.map(([n, op = "", v = ""]) => ({ name: n, op, version: v })),
    }));
    cands.sort((a, b) => compareVersions(b.version, a.version)); // stable: newest first
    byName.set(name, cands);
  }
  return byName;
}

function rRequirement(c) {
  return c.deps.find((d) => d.name === "R") || null;
}

function fits(c, reqs, rVersion) {
  const r = rRequirement(c);
  if (r && rVersion && !satisfiesVersion(rVersion, r.op, r.version)) return false;
  return reqs.every((q) => satisfiesVersion(c.version, q.op, q.version));
}

function sourceUrls(c, cranMirror) {
  const base = c.repository.replace(/\/$/, "") + (c.path ? "/" + c.path.replace(/^\/|\/$/g, "") : "");
  const file = `${c.name}_${c.version}.tar.gz`;
  const urls = [`${base}/${file}`];
  if (c.ecosystem === "cran") {
    for (const u of [`${cranMirror}/src/contrib/${file}`, `${cranMirror}/src/contrib/Archive/${c.name}/${file}`]) {
      if (!urls.includes(u)) urls.push(u);
    }
  }
  return urls;
}

function explain(name, cands, reqs, requiredBy, rVersion) {
  const rReqs = cands.map(rRequirement);
  let reason;
  if (rVersion && rReqs.every((r) => r && !satisfiesVersion(rVersion, r.op, r.version))) {
    const lowest = rReqs.reduce((a, b) => (compareVersions(a.version, b.version) <= 0 ? a : b));
    reason = `every available version needs R ${lowest.op} ${lowest.version} or newer; platform has R ${rVersion}`;
  } else {
    const wanted = reqs.filter((q) => q.op).map((q) => `${q.op} ${q.version}`).join(", ") || "any";
    reason = `no version satisfies [${wanted}] with R ${rVersion}; available: ${cands.map((c) => c.version).join(", ")}`;
  }
  return { package: name, reason, requiredBy: [...new Set(requiredBy)].sort() };
}

function topoWaves(selected) {
  const names = [...selected.keys()];
  const deps = new Map(names.map((n) => [n, new Set(
    selected.get(n).deps.map((d) => d.name).filter((d) => selected.has(d) && d !== n))]));
  const done = new Set();
  const waves = [];
  while (done.size < names.length) {
    let wave = names.filter((n) => !done.has(n) && [...deps.get(n)].every((d) => done.has(d))).sort();
    if (!wave.length) wave = [names.filter((n) => !done.has(n)).sort()[0]];
    waves.push(wave);
    wave.forEach((n) => done.add(n));
  }
  return { order: waves.flat().map((n) => selected.get(n)), waves };
}

function resolve(byName, request, platform, maxRounds = 25) {
  // request: [{name, ecosystem|null}]
  const roots = new Map(request.map((s) => [s.name, s]));
  let selected = new Map();
  let known = new Map();
  let result;
  for (let round = 0; round < maxRounds; round++) {
    const missing = new Map(), conflicts = [];
    const constraints = new Map(), requiredBy = new Map();
    const add = (m, k, v) => { if (!m.has(k)) m.set(k, []); m.get(k).push(v); };
    const fresh = new Map();
    const queue = [...roots.keys()];
    while (queue.length) {
      const name = queue.shift();
      if (fresh.has(name) || BASE_PACKAGES.has(name) || missing.has(name)) continue;
      let cands = byName.get(name) || [];
      const root = roots.get(name);
      if (root && root.ecosystem) cands = cands.filter((c) => c.ecosystem === root.ecosystem);
      if (!cands.length) { missing.set(name, requiredBy.get(name) || []); continue; }
      const reqs = known.get(name) || [];
      const fit = cands.filter((c) => fits(c, reqs, platform.r_version));
      const prev = selected.get(name);
      let pick = prev && fit.includes(prev) ? prev : (fit[0] || null);
      if (!pick) {
        conflicts.push(explain(name, cands, reqs, requiredBy.get(name) || [], platform.r_version));
        pick = cands[0];
      }
      fresh.set(name, pick);
      for (const d of pick.deps) {
        if (BASE_PACKAGES.has(d.name)) continue;
        add(constraints, d.name, d);
        add(requiredBy, d.name, pick.name);
        queue.push(d.name);
      }
    }
    const sameSel = fresh.size === selected.size && [...fresh].every(([k, v]) => selected.get(k) === v);
    const key = (m) => JSON.stringify([...m].map(([k, v]) => [k, v.map((d) => [d.name, d.op, d.version])]).sort());
    const stable = sameSel && key(constraints) === key(known);
    selected = fresh;
    known = constraints;
    result = { missing, conflicts, requiredBy };
    if (stable) break;
  }
  const { order, waves } = topoWaves(selected);
  const rb = new Map([...result.requiredBy].map(([k, v]) => [k, [...new Set(v)].sort()]));
  return {
    ok: !result.missing.size && !result.conflicts.length,
    packages: order, waves, requiredBy: rb,
    missing: result.missing, conflicts: result.conflicts,
  };
}

if (typeof module !== "undefined") {
  module.exports = { parseVersion, compareVersions, satisfiesVersion, expandIndex, resolve, sourceUrls };
}
