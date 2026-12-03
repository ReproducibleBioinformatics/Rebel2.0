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

// A package A has no fitting version: step back the package B whose constraint
// blocks every usable A, to the newest older B whose own need on A can be met.
// Requested packages are never stepped back; a hint says which version would work.
function unblock(name, cands, known, selected, roots, byName, banned, rVersion, downgrades, hints, learned, ok) {
  const usable = cands.filter((a) => ok(a, []));
  if (!usable.length) return false;
  const reqsOn = known.get(name) || [];
  const blockers = reqsOn.filter(({ req }) => !usable.some((a) => satisfiesVersion(a.version, req.op, req.version)));
  for (const { req, src: blocker } of blockers) {
    const current = selected.get(blocker);
    if (!current) continue;
    const others = reqsOn.filter((x) => x.src !== blocker).map((x) => x.req);
    const viable = usable.filter((a) => others.every((r) => satisfiesVersion(a.version, r.op, r.version)));
    if (!viable.length) continue;
    const blockerReqs = (known.get(blocker) || []).map((x) => x.req);
    const bannedB = banned.get(blocker) || new Set();
    const older = (byName.get(blocker) || []).filter((c) => compareVersions(c.version, current.version) < 0);
    let found = null;
    for (const o of older) {
      if (bannedB.has(o.version) || !ok(o, blockerReqs)) continue;
      const needs = o.deps.concat(learned.get(`${o.name}@${o.version}`) || []).filter((d) => d.name === name);
      if (viable.some((a) => needs.every((r) => satisfiesVersion(a.version, r.op, r.version)))) { found = o; break; }
    }
    if (found) {
      const why = `${blocker} ${current.version} needs ${name} ${req.op} ${req.version}, which no version usable with R ${rVersion} provides`;
      if (roots.has(blocker)) { hints.push(`requested ${blocker} would need to go back to ${found.version}`); return false; }
      if (!banned.has(blocker)) banned.set(blocker, new Set());
      for (const c of byName.get(blocker)) if (compareVersions(c.version, found.version) > 0) banned.get(blocker).add(c.version);
      const head = `${blocker}: ${current.version} -> ${found.version} `;
      if (!downgrades.some((d) => d.startsWith(head))) downgrades.push(`${head}(${why})`);
      return true;
    }
    const limits = (known.get(blocker) || []).filter((x) => x.req.op).map((x) => `${x.req.op} ${x.req.version} from ${x.src}`).join(", ") || "none";
    hints.push(`no older ${blocker} solves it (constraints on ${blocker}: ${limits})`);
  }
  return false;
}

// One level deep: can every dependency of c be met by some version usable with R?
function depsSatisfiable(c, byName, rVersion) {
  return c.deps.every((d) => BASE_PACKAGES.has(d.name) || !byName.has(d.name) ||
    byName.get(d.name).some((o) => fits(o, [d], rVersion)));
}

function resolve(byName, request, platform, learned = new Map(), preferred = {}, maxRounds = 25) {
  // preferred: name -> version verified on the platform (the safe path), {} to always take the newest
  // request: [{name, ecosystem|null}]; learned: "name@version" -> [{name, op, version}] (constrain, never add)
  const roots = new Map(request.map((s) => [s.name, s]));
  const rVersion = platform.r_version;
  // learned constraints on R itself (undeclared in DESCRIPTION) apply to the candidate
  const learnedR = new Map(), learnedDeps = new Map();
  for (const [k, v] of learned) {
    learnedR.set(k, v.filter((d) => d.name === "R"));
    learnedDeps.set(k, v.filter((d) => d.name !== "R"));
  }
  learned = learnedDeps;
  const ok = (c, reqs) => fits(c, reqs, rVersion) &&
    (learnedR.get(`${c.name}@${c.version}`) || []).every((r) => satisfiesVersion(rVersion, r.op, r.version));
  let selected = new Map();
  let known = new Map(); // name -> [{req, src}]
  const banned = new Map();
  const downgrades = [];
  let result;
  for (let round = 0; round < maxRounds; round++) {
    const missing = new Map(), conflicts = [];
    const constraints = new Map(), requiredBy = new Map();
    const add = (m, k, v) => { if (!m.has(k)) m.set(k, []); m.get(k).push(v); };
    const fresh = new Map();
    let steppedBack = false;
    const queue = [...roots.keys()];
    while (queue.length) {
      const name = queue.shift();
      if (fresh.has(name) || BASE_PACKAGES.has(name) || missing.has(name)) continue;
      let cands = byName.get(name) || [];
      const root = roots.get(name);
      if (root && root.ecosystem) cands = cands.filter((c) => c.ecosystem === root.ecosystem);
      if (!cands.length) { missing.set(name, requiredBy.get(name) || []); continue; }
      const reqs = (known.get(name) || []).map((x) => x.req);
      const bannedN = banned.get(name) || new Set();
      const fit = cands.filter((c) => !bannedN.has(c.version) && ok(c, reqs));
      const prev = selected.get(name);
      const safe = fit.find((c) => c.version === preferred[name]) || null;
      let pick = prev && fit.includes(prev) ? prev : (safe || fit[0] || null);
      if (!pick) {
        const hints = [];
        if (unblock(name, cands, known, selected, roots, byName, banned, rVersion, downgrades, hints, learned, ok)) steppedBack = true;
        const c = explain(name, cands, reqs, requiredBy.get(name) || [], rVersion);
        if (hints.length) c.reason += "; " + hints.join("; ");
        conflicts.push(c);
        pick = cands[0];
      }
      fresh.set(name, pick);
      for (const d of pick.deps) {
        if (BASE_PACKAGES.has(d.name)) continue;
        add(constraints, d.name, { req: d, src: pick.name });
        add(requiredBy, d.name, pick.name);
        queue.push(d.name);
      }
      for (const d of learned.get(`${pick.name}@${pick.version}`) || []) add(constraints, d.name, { req: d, src: pick.name });
    }
    const sameSel = fresh.size === selected.size && [...fresh].every(([k, v]) => selected.get(k) === v);
    const key = (m) => JSON.stringify([...m].map(([k, v]) => [k, v.map((x) => [x.req.name, x.req.op, x.req.version, x.src])]).sort());
    const stable = sameSel && key(constraints) === key(known) && !steppedBack;
    selected = fresh;
    known = constraints;
    result = { missing, conflicts, requiredBy };
    if (stable) break;
  }
  const { order, waves } = topoWaves(selected);
  const held = [];
  for (const c of order) {
    if (preferred[c.name] !== c.version) continue;
    const reqs = (known.get(c.name) || []).map((x) => x.req);
    const bannedN = banned.get(c.name) || new Set();
    const newer = (byName.get(c.name) || []).filter((o) => compareVersions(o.version, c.version) > 0 &&
      !bannedN.has(o.version) && ok(o, reqs) && depsSatisfiable(o, byName, rVersion));
    if (newer.length) held.push(`${c.name}: verified ${c.version} kept (newer untested: ${newer[0].version})`);
  }
  const rb = new Map([...result.requiredBy].map(([k, v]) => [k, [...new Set(v)].sort()]));
  return {
    ok: !result.missing.size && !result.conflicts.length,
    packages: order, waves, requiredBy: rb, downgrades, held,
    missing: result.missing, conflicts: result.conflicts,
  };
}

if (typeof module !== "undefined") {
  module.exports = { parseVersion, compareVersions, satisfiesVersion, expandIndex, resolve, sourceUrls };
}
