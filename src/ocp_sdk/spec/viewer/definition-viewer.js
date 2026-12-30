/**
 * Shows one OCP Problem Definition to a person: its base, constraints, objectives and lock, each on its own, and the
 * whole definition put together. One file, no dependencies, no build step. See README.md.
 *
 *   import { fromRegistry, mount } from "./definition-viewer.js";
 *   mount(document.querySelector("#here"), await fromRegistry("https://registry.example/v0", "routing.vehicles", "0.3.0"));
 *
 * Everything shown comes from the definition's own files, which a publisher wrote: it is inserted as text, never as
 * HTML. The numbers are the ones its cases state; the viewer measures nothing, except that it counts people per shift
 * for a drawing and leaves the drawing out when its count and the case's differ.
 *
 * `page(model, view)` builds a view as plain objects, so it can be tested without a browser; `mount` puts it on a page.
 */

// --- Text ---------------------------------------------------------------------------------------------------------

/** Every sentence the viewer adds. A labels file may replace any of them (`text`). */
export const TEXT = {
  package: "Package",
  base: "Base",
  constraints: "Constraints",
  objectives: "Objectives",
  lock: "Lock",
  whole: "Whole definition",
  example: "Example",
  input: "Input",
  solution: "Solution",
  rules: "Rules",
  combined: "Combined objective",
  metrics: "Metrics",
  cases: "Cases",
  files: "Evaluator and digests",

  packageLead: "This definition is not written as one piece: it is put together from the pieces below. Select a piece to see it alone.",
  lockShort: "Which pieces, at which versions. Whoever assembles this list gets the same definition.",
  objectivesShort: "What makes one solution better than another. Each is a part of its own.",
  constraintsShort: "What a solution can be asked to satisfy. Each is a part of its own.",
  baseShort: "The shape of the problem. Every part is written for it.",
  baseInput: "Input: {fields}, and optional fields",
  baseSolution: "Solution: {title}",
  baseRules: "Rules: {n}",
  partsKey: "Filled pieces are {prefix}'s own parts, and their full ID starts with {prefix}/. Outlined pieces are published with the base.",
  wholeLead: "Every piece put together. This is what a server says it implements and what a request names.",

  baseLead: "The shape of the problem: what the input and the solution look like, the rules every solution follows, and how the combined objective is computed.",
  baseHasNone: "A base has no constraints and no objectives; parts add them one by one. A problem whose input or solution has another shape needs another base.",
  inputLead: "The data you send with a request. Always needed: {fields}. Send the rest when you have it.",
  partInputLead: "What this part adds to the input. The base alone does not have it.",
  solutionLead: "What you get back.",
  rulesLead: "Nobody selects a rule and nobody can leave one out. A solution that breaks one is not a solution of this problem, so its constraints and objectives are not measured.",
  validity: "Always applies.",
  input_data: "Applies when the input has {fields}.",
  constraintsLead: "Conditions a solution can satisfy. A request selects the ones it needs and makes each hard or soft. The same constraint can be selected more than once with other parameters. A server may support only some of them.",
  hard: "Must be satisfied. A solution that breaks it cannot be used.",
  soft: "May be broken, at a cost: penalty × weight goes into the combined objective.",
  violation: "How much the constraint is broken.",
  penalty: "What a soft constraint costs, before its weight. It equals the violation unless the constraint says otherwise.",
  objectivesLead: "What makes one solution better than another. A metric is a number computed from the input and the solution; an objective minimizes or maximizes one.",
  otherMetrics: "Metrics without an objective",
  otherMetricsLead: "They cannot be selected as an objective, but every result reports them.",
  combinedLead: "The one value a server minimizes, computed from the selected objectives and soft constraints. The weights are in the request, not in the definition.",
  oneOf: "A request uses one of these forms.",
  casesLead: "Examples with the answer written down. The Evaluator, the code that measures a solution, must give these answers.",
  lockLead: "One base and {n} parts, each named by its exact version and the SHA-256 digest of its document. The digests make sure that whoever assembles the list gets the same definition.",
  lockChange: "To add a constraint, write one part and add one line here, in a new version. The other pieces stay as they are.",
  noLock: "This version was published whole, before definitions were built from a base and parts, so it has no lock.",
  notTaken: "Parts not taken",
  notTakenLead: "The definition published with this base has them; this one does not.",

  find: "Find a constraint",
  findHint: "a word from its name or description",
  nothingFound: "No constraint matches. Try another word. If none fits, this definition may not cover that rule.",
  all: "All",
  published: "Published",
  allConstraints: "All constraints",
  allObjectives: "All objectives",
  onlyThis: "Show only this part",
  moreCases: "{n} more cases",
  oneMoreCase: "1 more case",
  noCase: "No case measures it alone.",
  loading: "Loading examples…",
  failed: "The examples could not be loaded.",
  notDrawn: "The drawing was left out: {why}",

  name: "Name",
  kind: "Kind",
  id: "ID",
  version: "Version",
  digest: "Digest",
  meaning: "Meaning",
  unit: "Unit",
  from: "From",
  field: "Field",
  answer: "Answer",
  tests: "Tests",
  parameters: "Parameters",
  noParameters: "None. What it needs is in the input.",
  noneShort: "none",
  required: "required",
  optional: "optional",
  mustBeGiven: "must be given",
  byDefault: "default {value}",
  mayBeEmpty: "may be left out",
  violationUnit: "Unit of the violation",
  number: "no unit",
  penaltySame: "same as the violation",
  whenSoft: "Penalty when soft",
  metric: "Metric",
  direction: "Direction",
  definedIn: "defined in",
  thisPart: "This part",
  writtenFor: "Written for base",
  addsInput: "Adds to the input",
  addsNothing: "Nothing: it measures the base's input.",
  needsBase: "Needs from the base",
  onlySoft: " (when soft)",
  where: "Where it is broken",
  satisfiedWithin: "Counts as satisfied up to",
  vendorAt: "Vendor data on {path}. Read by {parts}.",
  requiredBy: "Required when {parts} is selected.",
  requiredWhenSoft: "Required when {parts} is soft.",
  whenAbsent: "When absent: {text}",
  whenEmpty: "When empty: {text}",
  each: "Each has {fields}.",
  has: "Has {fields}.",
  schema: "JSON Schema",
  fields: "Fields",
  assembler: "Assembler",
  assemblerIs: "the tool that puts the pieces together",
  combinations: "Combination cases",
  combinationsAre: "cases that select several parts at once",
  lockDigest: "Digest of the lock",
  lockDigestIs: "It is also the definition's digest.",
  module: "Module and cases",
  issueCodes: "Issue codes this definition adds",
  caseCount: "All cases ({n})",
  evaluator: "Evaluator",
  tolerance: "Two values agree within",
  relative: "relative {n}",
  absolute: "absolute {n}",
  unitFrom: "the currency in {path}",
  unitPer: "{money} per {per}",

  measured: "One solution, measured with this definition",
  hardHead: "Hard constraints: one broken is enough to reject the solution",
  softHead: "Objectives and soft constraints: lower is better",
  kept: "satisfied",
  broken: "broken",
  pick: "Select a name to see only what it marks.",
  rejected: "{n} hard constraints are broken, so this solution cannot be used.",
  rejectedOne: "1 hard constraint is broken, so this solution cannot be used.",
  usable: "Every hard constraint is satisfied.",
  isViolation: "violation",
  isPenalty: "soft, weight {weight}: penalty {penalty} × {weight} = {cost}",
  notASolution: "not a solution of this problem",
  infeasible: "no solution satisfies the hard constraints",
  accepted: "accepted",
  theInput: "The input of this case",
  at: "at {path}",
  noValue: "no value",

  weighted_sum: "Weighted sum",
  lexicographic: "Lexicographic",

  amount: "{n} {unit}",
  shiftHours: "{shifts}.",
  pastDates: "Hatched dates are before the horizon.",
  asked: "asked",
  people: "{n}",
  exactly: "{n}",
  atLeast: "at least {n}",
  between: "{a} to {b}",
  weekdays: "Sun Mon Tue Wed Thu Fri Sat",
  units: { d: "days", h: "hours", min: "minutes", s: "seconds", 1: "" },
  perUnits: { d: "day", h: "hour", min: "minute", s: "second" },
};

const PLAIN = { string: "text", integer: "whole number", number: "number", boolean: "true or false", object: "object", null: "null" };
const CORE = "https://optimizationcontextprotocol.io/schemas/";
/** Patterns that have a name people know. The JSON Schema below each table has them as written. */
const PATTERNS = { "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$": "ID", "^([01][0-9]|2[0-3]):[0-5][0-9]$": "HH:MM" };

// --- A small tree -------------------------------------------------------------------------------------------------

/** One element. Attributes that start with `on` are event handlers; `lazy` fills a `details` when it is opened. */
function h(tag, attrs, ...kids) {
  return { tag, attrs: attrs || {}, kids: kids.flat(Infinity).filter(k => k !== null && k !== undefined && k !== false && k !== "") };
}
const p = (...kids) => h("p", {}, kids);
const code = text => h("code", {}, String(text));
const list = (items, between = ", ") => items.flatMap((x, i) => (i ? [between, x] : [x]));
/** Text whose `code` spans are shown as code. */
const rich = text => String(text ?? "").split(/`([^`]+)`/).map((s, i) => (i % 2 ? code(s) : s));
const table = (cls, head, rows) =>
  h("div", { class: "v-scroll" }, h("table", { class: cls }, head && h("thead", {}, h("tr", {}, head.map(t => h("th", {}, t)))), h("tbody", {}, rows)));
const row = (...cells) => h("tr", {}, cells.map(c => h("td", {}, c)));

/** A template's `{name}`s filled in; a value may be a tree. */
function fill(template, values) {
  return template.split(/\{(\w+)\}/).map((s, i) => (i % 2 ? (typeof values[s] === "number" ? String(values[s]) : (values[s] ?? "")) : s));
}

/** The text of a tree, for search and tests. Folded parts are included. */
export function textOf(node) {
  if (node === null || node === undefined || node === false) return "";
  if (Array.isArray(node)) return node.map(textOf).join(" ");
  if (typeof node !== "object") return String(node);
  if (node.later) return textOf(node.render());
  return textOf([node.kids, node.attrs.lazy ? node.attrs.lazy() : null]);
}

// --- Reading a package --------------------------------------------------------------------------------------------

const stem = path => path.split("/").pop().replace(/\.json$/, "");
const prefixOf = id => (id.includes("/") ? id.split("/")[0] : null);
const number = v => (typeof v === "number" ? String(Number(v.toPrecision(8))) : String(v));
const isObject = v => typeof v === "object" && v !== null && !Array.isArray(v);

/**
 * What a page needs, from a package:
 *
 *   {definition, lock, documents: {base, constraints, objectives}, notTaken, cases: {name: file}, load, served, labels}
 *
 * Only `definition` is needed. Without `lock` the definition was published whole and only the whole is shown; with a
 * lock but not every document it pins, the lock and the whole. `load`
 * gets a case file by name when `cases` does not have it. `served` gives addresses for links. An item is named as the
 * Knowledge extension names it: `constraint:coverage`, `input:/visits/-/demand/weight`.
 */
export function read(pkg) {
  const labels = pkg.labels || {};
  const d = pkg.definition, lock = pkg.lock || null, documents = pkg.documents || {};
  const m = {
    d, lock, labels,
    t: { ...TEXT, ...(labels.text || {}), units: { ...TEXT.units, ...(labels.text?.units || {}) }, perUnits: { ...TEXT.perUnits, ...(labels.text?.perUnits || {}) } },
    cases: { ...(pkg.cases || {}) }, served: pkg.served || {}, notTaken: pkg.notTaken || [],
    problems: [], base: null, parts: [], from: new Map(), caseFrom: new Map(), codeFrom: new Map(),
  };
  const piece = (kind, pin, doc) => {
    const ref = kind === "base" ? "base" : `${kind}:${pin.id}`;
    for (const f of doc?.inputFields || []) m.from.set(f.path, ref);
    for (const c of doc?.cases || []) m.caseFrom.set(stem(c.path), ref);
    for (const c of doc?.issueCodes || []) if (!m.codeFrom.has(c.code)) m.codeFrom.set(c.code, ref);
    return { ref, kind, id: pin.id, version: pin.version, digest: pin.digest.sha256, doc: doc || null };
  };
  if (lock) {
    m.base = piece("base", lock.base, documents.base);
    for (const kind of ["constraint", "objective"])
      for (const pin of lock[`${kind}s`]) m.parts.push(piece(kind, pin, (documents[`${kind}s`] || []).find(x => x.id === pin.id)));
    for (const c of lock.cases || []) m.caseFrom.set(stem(c.path), "lock");
  }
  m.pieces = m.base !== null && [m.base, ...m.parts].every(x => x.doc);  // each can be shown alone
  m.layers = new Map(d.cases.map(c => [stem(c.path), c.layer]));
  m.names = [...m.layers.keys()];
  const waiting = new Map();
  m.load = names => Promise.all(names.filter(n => !m.cases[n]).map(n => {
    if (!waiting.has(n)) waiting.set(n, Promise.resolve(pkg.load(n)).then(file => { m.cases[n] = file; }).catch(e => { waiting.delete(n); throw e; }));
    return waiting.get(n);
  }));
  return m;
}

const label = (m, ref) => m.labels.labels?.[ref] || {};
const idOf = ref => ref.slice(ref.indexOf(":") + 1);
const titled = (m, ref) => label(m, ref).title || null;
/** An item's title in the reader's language, or its ID. */
const name = (m, ref) => titled(m, ref) || (ref === "base" ? m.t.base : ref === "lock" ? m.t.lock : code(idOf(ref)));
/** An item's meaning: the translation, if there is one, above the definition's own words. */
function words(m, ref, original) {
  const own = label(m, ref).summary;
  return [own && p(rich(own)), h("p", { class: own ? "v-original" : null, lang: "en" }, rich(original))];
}
const refsOf = (m, ids) => ids.map(id => (m.d.objectives.some(o => o.id === id) ? `objective:${id}` : `constraint:${id}`));
const path = ref => {
  const [kind, id] = [ref.slice(0, ref.indexOf(":")), idOf(ref)];
  return ref === "base" || ref === "lock" ? `#/${ref}` : `#/${kind}s/${id}`;
};
/** A link to an item alone, or to its place on the page when the definition has no pieces to show alone. */
const link = (m, ref) => h("a", { href: m.pieces ? path(ref) : `#v-${ref}` }, name(m, ref));
const outside = (href, ...kids) => (href && /^(https?:\/\/|\/(?!\/))/.test(href) ? h("a", { href, rel: "noopener noreferrer" }, kids) : kids);

function unit(m, u, ref) {
  if (ref && m.labels.units?.[ref] !== undefined) return m.labels.units[ref];
  // A code ("kg"), the input field that holds the code, or an amount of money per something (Core's `Unit`).
  if (isObject(u) && u.fromInput) return textOf(fill(m.t.unitFrom, { path: u.fromInput })).replace(/ +/g, " ");
  if (isObject(u) && u.currency) return textOf(fill(m.t.unitPer, { money: unit(m, u.currency), per: m.t.perUnits[u.per] ?? String(u.per) })).replace(/ +/g, " ");
  if (isObject(u)) return JSON.stringify(u);
  return u === null || u === undefined ? "" : (m.t.units[u] ?? String(u));
}
const withUnit = (m, value, u) => (u ? m.t.amount.replace("{n}", number(value)).replace("{unit}", u) : number(value));

/** Content that needs case files: shown at once when they are here, else when they have come. */
const later = (names, render) => ({ later: names, render });

// --- Fields -------------------------------------------------------------------------------------------------------

function resolved(schema, root) {
  if (typeof schema?.$ref !== "string" || !schema.$ref.startsWith("#/")) return schema || {};
  let at = root;
  for (const part of schema.$ref.slice(2).split("/")) at = at?.[part.replace(/~1/g, "/").replace(/~0/g, "~")];
  return at || schema;
}

/** A type's word for many of it: "list of numbers", "lists of IDs". */
const many = word => (word.startsWith("list of ") ? word.replace("list of ", "lists of ") : /(object|number|ID)$/.test(word) ? `${word}s` : word);

/** A schema's type and limits, in words. */
function typeOf(schema, root) {
  const s = resolved(schema, root);
  if (s.$ref) return [s.$ref.startsWith(CORE) ? `Core ${s.$ref.split("/").pop()}` : s.$ref];
  const out = [];
  const types = [s.type].flat().filter(Boolean);
  if (types.includes("array")) out.push(`list of ${many(typeOf(s.items, root)[0] || "values")}`);
  else if (s.enum) out.push(`one of ${s.enum.map(v => JSON.stringify(v)).join(", ")}`);
  else if (s.const !== undefined) out.push(`always ${JSON.stringify(s.const)}`);
  else if (PATTERNS[s.pattern]) out.push(types.includes("null") ? `${PATTERNS[s.pattern]} or null` : PATTERNS[s.pattern]);
  else if (s.format) out.push(types.includes("null") ? `${s.format} or null` : s.format);
  else out.push(types.map(t => PLAIN[t] || t).join(" or ") || "any value");
  const limit = (key, word) => { if (s[key] !== undefined) out.push(word.replace("#", s[key])); };
  limit("minimum", "≥ #"); limit("exclusiveMinimum", "> #"); limit("maximum", "≤ #"); limit("exclusiveMaximum", "< #");
  limit("minItems", "at least #"); limit("maxItems", "at most #"); if (s.minLength === 1) out.push("not empty"); else limit("minLength", "at least # characters"); limit("maxLength", "at most # characters");
  limit("multipleOf", "a multiple of #"); if (!PATTERNS[s.pattern]) limit("pattern", "pattern #");
  if (s.uniqueItems) out.push("no repeats");
  if (s.default !== undefined) out.push(`default ${JSON.stringify(s.default)}`);
  return out;
}

/**
 * The fields of a schema, in its order, each with what the definition says of it. Fields the definition does not
 * describe are named with their type in the row of the field that holds them. `full` names each by its whole path, for
 * fields seen without the ones that hold them.
 */
function fieldRows(m, schema, fields, kind, vendorData = [], full = false) {
  const said = new Map(fields.map(f => [f.path, f])), rows = [];
  const told = at => fields.some(f => f.path === at || f.path.startsWith(at + "/"));
  const walk = (s, at, depth, from) => {
    for (const [key, raw] of Object.entries(s.properties || {})) {
      const here = `${at}/${key}`, field = said.get(here);
      if (key === "vendorData" || (depth && !told(here))) continue;
      const child = resolved(raw, schema), isList = child.type === "array";
      const inner = isList ? resolved(child.items, schema) : child, inside = isList ? `${here}/-` : here;
      const mine = m.from.get(here) || from, must = (s.required || []).includes(key), ref = `${kind}:${here}`;
      const bare = Object.entries(inner.properties || {}).filter(([k]) => k !== "vendorData" && !told(`${inside}/${k}`))
        .map(([k, v]) => [code(k), ` (${typeOf(v, schema).join(", ")}${(inner.required || []).includes(k) ? "" : `, ${m.t.optional}`})`]);
      const absent = !must && (label(m, ref).whenAbsent || field?.whenAbsent);
      const needs = (ids, template) => ids?.length > 0 && h("p", { class: "v-assembled" }, fill(template, { parts: list(refsOf(m, ids).map(r => link(m, r))) }));
      const u = field ? unit(m, field.unit) : "";
      rows.push({
        from: [mine], depth, at: here,
        node: h("tr", { class: `v-d${full ? 0 : Math.min(depth, 3)}` },
          h("td", {}, label(m, ref).title ? [h("b", {}, label(m, ref).title), " ", code(full ? here : key)] : h("b", {}, code(full ? here : key))),
          kind === "input" && h("td", { class: "v-need" }, must ? m.t.required : m.t.optional),
          h("td", {}, field && words(m, ref, field.description), h("p", { class: "v-type" }, [...typeOf(child, schema), u].filter(Boolean).join(", ")),
            bare.length > 0 && p(fill(isList ? m.t.each : m.t.has, { fields: list(bare) })),
            absent && p(fill(m.t.whenAbsent, { text: rich(absent) })), field?.whenEmpty && p(fill(m.t.whenEmpty, { text: rich(field.whenEmpty) })),
            needs(field?.requiredBy, m.t.requiredBy), needs(field?.requiredWhenSoft, m.t.requiredWhenSoft)),
          kind === "input" && m.pieces && h("td", {}, mine === "base" ? m.t.base : link(m, mine))),
      });
      if (isObject(inner)) walk(inner, inside, depth + 1, mine);
      for (const v of vendorData.filter(v => v.at === inside)) {
        const readers = refsOf(m, v.readBy), gone = label(m, `input:${v.key}`).whenAbsent;
        rows.push({
          from: readers, depth: depth + 1, at: v.key,
          node: h("tr", { class: `v-d${full ? 0 : Math.min(depth + 1, 3)}` },
            h("td", {}, titled(m, `input:${v.key}`) ? [h("b", {}, titled(m, `input:${v.key}`)), " ", code(v.key)] : h("b", {}, code(v.key))), h("td", { class: "v-need" }, m.t.optional),
            h("td", {}, words(m, `input:${v.key}`, v.definition), v.schema && h("p", { class: "v-type" }, typeOf(v.schema, v.schema).join(", ")),
              gone && p(fill(m.t.whenAbsent, { text: gone })),
              p(fill(m.t.vendorAt, { path: code(inside), parts: list(readers.map(r => link(m, r))) }))),
            m.pieces && h("td", {}, list(readers.map(r => link(m, r))))),
        });
      }
    }
  };
  walk(resolved(schema, schema), "", 0, "base");
  return rows;
}
const inputRows = (m, only) =>
  fieldRows(m, m.d.inputSchema, m.d.inputFields, "input", m.d.vendorData, Boolean(only) && only !== "base").filter(r => !only || r.from.includes(only));
const inputTable = (m, rows) =>
  table("v-fields", [m.t.field, "", m.t.meaning, ...(m.pieces ? [m.t.from] : [])], rows.map(r => r.node));
const rawSchema = (m, schema) => h("details", { lazy: () => h("pre", {}, JSON.stringify(schema, null, 2)) }, h("summary", {}, m.t.schema));

// --- Cases --------------------------------------------------------------------------------------------------------

/** The places a case's answer marks, by JSON Pointer into {input, solution}. */
function marksOf(expected) {
  const marks = new Map();
  const add = (at, mark) => marks.set(at, [...(marks.get(at) || []), mark]);
  for (const c of expected.constraints || []) for (const l of c.locations) add(l.path, { tag: c.instanceId, amount: l.amount, detail: l.detail });
  for (const i of expected.issues || []) if (i.path) add(i.path, { tag: "", amount: null });
  return marks;
}
const marked = (attrs, found) => (found?.length ? { ...attrs, class: `${attrs.class || ""} v-bad`.trim(), "data-m": JSON.stringify(found.map(f => f.tag)) } : attrs);

/** Any value as tables, the marked places outlined. What every solution without a drawing of its own gets. */
function asTable(value, at, marks) {
  const found = marks.get(at);
  if (Array.isArray(value)) {
    const rows = value.filter(isObject);
    if (!value.length) return h("span", marked({}, found), "[ ]");
    if (rows.length !== value.length) return h("span", marked({}, found), list(value.map((v, i) => (Array.isArray(v) ? ["[", asTable(v, `${at}/${i}`, marks), "]"] : asTable(v, `${at}/${i}`, marks)))));
    const keys = [...new Set(rows.flatMap(Object.keys))];
    return h("table", marked({ class: "v-data" }, found), h("thead", {}, h("tr", {}, keys.map(k => h("th", {}, k)))),
      h("tbody", {}, value.map((v, i) => h("tr", marked({}, marks.get(`${at}/${i}`)),
        keys.map(k => h("td", {}, k in v ? asTable(v[k], `${at}/${i}/${k}`, marks) : ""))))));
  }
  if (isObject(value)) {
    const entries = Object.entries(value);
    return h("table", marked({ class: "v-data" }, found), h("tbody", {}, entries.map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", {}, asTable(v, `${at}/${k}`, marks))))));
  }
  return found ? h("span", marked({}, found), String(value)) : String(value);
}

/** Drawings by base: each base decides the shape of its solutions, so one drawing serves every definition built on it. */
const DRAWINGS = { "scheduling.shifts": drawShifts };

function draw(m, file, notes) {
  const { input, solution } = file.request, marks = marksOf(file.expected);
  const drawing = DRAWINGS[m.base?.id ?? m.d.id];
  if (drawing && solution) {
    try {
      const drawn = drawing(m, file, notes || {});
      if (drawn) return drawn;
    } catch (e) {
      m.problems.push(`${file.name}: ${e.message}`);
      return [h("p", { class: "v-note" }, fill(m.t.notDrawn, { why: e.message })), h("div", { class: "v-scroll" }, asTable(solution, "/solution", marks))];
    }
  }
  const results = file.expected.constraints || [], instances = new Map(file.request.constraints.map(c => [c.instanceId, c]));
  const places = results.flatMap(c => c.locations.map(l => ({ ...l, ref: `constraint:${instances.get(c.instanceId).id}` })));
  const amount = l => withUnit(m, l.amount, unit(m, m.d.constraints.find(c => `constraint:${c.id}` === l.ref)?.unit, l.ref));
  return [
    solution !== undefined && h("div", { class: "v-scroll" }, asTable(solution, "/solution", marks)),
    places.length > 0 && h("ul", { class: "v-places" }, places.map(l => h("li", {}, results.length > 1 && [name(m, l.ref), ": "], amount(l), " ", fill(m.t.at, { path: code(l.path) }), l.detail && `, ${Object.entries(l.detail).map(([k, v]) => `${k} ${v}`).join(", ")}`))),
    input && h("details", { lazy: () => h("div", { class: "v-scroll" }, asTable(input, "/input", marks)) }, h("summary", {}, m.t.theInput)),
  ];
}

/**
 * A schedule: employees down the side, dates across, with the shifts worked before the horizon and how many people
 * each shift has. `labels.drawing` may name vendor data to show: `leave` and `asked` ({key, text}), and `counts`, a
 * constraint that asks for people as `coverage` does.
 */
function drawShifts(m, file, notes) {
  const { input, solution, constraints } = file.request, t = m.t, hints = m.labels.drawing || {};
  const rows = solution?.schedule;
  if (!Array.isArray(rows) || !input.horizon || !Array.isArray(input.shiftTypes) || !rows.every(r => "employee" in r && Array.isArray(r.days))) return null;
  const day = 86400000, at = s => Date.parse(`${s}T00:00:00Z`), iso = n => new Date(n).toISOString().slice(0, 10);
  const { start, end } = input.horizon, history = input.history || [];
  const first = history.reduce((a, x) => (x.date < a ? x.date : a), start), dates = [], inside = [];
  for (let n = at(first); n <= at(end); n += day) { dates.push(iso(n)); if (iso(n) >= start) inside.push(iso(n)); }
  const past = new Map(history.map(x => [`${x.employee} ${x.date}`, x.shift])), begins = new Map(input.shiftTypes.map(s => [s.id, s.start]));
  const vendor = (o, hint) => (hint ? o.vendorData?.[hint.key] : undefined);
  const leave = new Set((input.fixed || []).filter(f => vendor(f, hints.leave)).map(f => `${f.employee} ${f.date}`));
  const asked = new Map();
  for (const e of input.employees) for (const x of vendor(e, hints.asked) || []) asked.set(`${e.id} ${x}`, hints.asked.text || t.asked);
  for (const r of input.requests || []) asked.set(`${r.employee} ${r.date}`, `${t.asked}: ${r.shift ?? "·"}`);

  const cells = new Map(), whole = new Map(), short = new Map();
  const mark = (map, key, tag) => map.set(key, [...(map.get(key) || []), { tag }]);
  const span = (n, { from, to }, tag) => dates.filter(x => x >= from && x <= to).forEach(x => mark(cells, `${n} ${x}`, tag));
  for (const c of file.expected.constraints || []) for (const l of c.locations) {
    const [side, what, n, , k] = l.path.split("/").slice(1), tag = c.instanceId;
    if (what === "schedule" && k !== undefined) mark(cells, `${n} ${rows[n].days[k].date}`, tag);
    else if (what === "schedule") { mark(whole, n, tag); if (l.detail?.from) span(n, l.detail, tag); }
    else if (what === "requests") { const r = input.requests[n]; mark(cells, `${rows.findIndex(x => x.employee === r.employee)} ${r.date}`, tag); }
    else if (what === "coverage" || what === "shiftTypes") short.set(`${tag} ${n} ${l.detail.date}`, l.amount);
    else throw new Error(`no place for /${side}/${what}`);
  }
  for (const i of file.expected.issues || []) {
    const [side, what, n, , k] = (i.path || "").split("/").slice(1);
    if (side === "solution" && what === "schedule" && k !== undefined) mark(cells, `${n} ${rows[n].days[k]?.date}`, "");
    else if (side === "solution" && what === "schedule" && n !== undefined) mark(whole, n, "");
  }

  const part = shift => (shift === null || shift === undefined ? "" : !begins.has(shift) ? "v-other" : begins.get(shift) < "12:00" ? "v-day" : begins.get(shift) < "20:00" ? "v-evening" : "v-night");
  const cell = (n, who, date, shift) => {
    const wish = asked.get(`${who} ${date}`), away = leave.has(`${who} ${date}`), text = away ? hints.leave.text : (shift ?? "·");
    return h("td", marked({ class: `${part(shift)}${date < start ? " v-past" : ""}${text.length > 2 ? " v-wide" : ""}` }, cells.get(`${n} ${date}`)),
      h("b", {}, text), wish && h("sup", { title: wish }, t.asked));
  };
  const long = dates.length > 9, noted = !long && rows.some(r => notes[r.employee]);
  const weekdays = t.weekdays.split(" ");
  const head = h("tr", {}, h("th", {}), dates.map(x => h("th", { class: x < start ? "v-past" : null },
    `${Number(x.slice(5, 7))}/${Number(x.slice(8))}`, h("small", {}, weekdays[new Date(at(x)).getUTCDay()]))), noted && h("th", {}));
  const body = rows.map((r, n) => {
    const shifts = new Map(r.days.map(x => [x.date, x.shift]));
    return h("tr", {}, h("th", marked({}, whole.get(String(n))), r.employee),
      dates.map(x => cell(n, r.employee, x, x < start ? past.get(`${r.employee} ${x}`) : shifts.get(x))), noted && h("td", { class: "v-note" }, notes[r.employee] || ""));
  });

  const people = (shift, date, who) => rows.filter(r => !who?.length || who.includes(r.employee)).flatMap(r => r.days).filter(x => x.date === date && x.shift === shift).length;
  // Only what the case measured: a solution that breaks a rule has no constraint results to compare a count with.
  const results = new Set((file.expected.constraints || []).map(c => c.instanceId));
  const counts = constraints.filter(c => results.has(c.instanceId)).flatMap(c => {
    if (c.id === "coverage") return (input.coverage || []).map((r, k) => ({ tag: c.instanceId, k, shift: r.shiftType, low: r.min, high: r.max, when: r.dates }));
    if (c.id !== hints.counts) return [];
    const { shiftTypes, employees, min = 0, max, dates: when } = c.parameters;
    return shiftTypes.map(s => ({ tag: c.instanceId, k: input.shiftTypes.findIndex(x => x.id === s), shift: s, low: min, high: max, when, who: employees }));
  }).map(({ tag, k, shift, low, high, when, who }) => {
    const need = high === low ? t.exactly.replace("{n}", low) : high === undefined || high === null ? t.atLeast.replace("{n}", low) : t.between.replace("{a}", low).replace("{b}", high);
    return h("tr", { class: "v-count" }, h("th", {}, `${shift}${who?.length ? ` (${who.join(", ")})` : ""} ${need}`), dates.map(x => {
      if (x < start || (when?.length && !when.includes(x))) return h("td", {});
      const have = people(shift, x, who), off = Math.max(low - have, 0) + (high === undefined || high === null ? 0 : Math.max(have - high, 0));
      const stated = short.get(`${tag} ${k} ${x}`) || 0;
      if (off !== stated) throw new Error(`${shift} on ${x} is off by ${off} here and by ${stated} in the case`);
      return h("td", marked({}, off ? [{ tag }] : null), t.people.replace("{n}", have));
    }), noted && h("td", {}));
  });
  return [
    h("div", { class: "v-scroll" }, h("table", { class: `v-plan${long ? " v-long" : ""}` }, h("thead", {}, head), h("tbody", {}, body, counts))),
    long && Object.keys(notes).length > 0 && h("ul", { class: "v-places" }, Object.entries(notes).map(([k, v]) => h("li", {}, h("b", {}, k), ` ${v}`))),
    h("p", { class: "v-note" }, fill(t.shiftHours, { shifts: input.shiftTypes.map(s => `${s.id} ${s.start}–${s.end}`).join(", ") }), dates.length > inside.length && ` ${t.pastDates}`),
  ];
}

const metricOf = (m, id) => m.d.metrics.find(x => x.id === id);
/** The base or part a metric comes from, when that is not the item it is shown with. */
function metricFrom(m, metric, shown) {
  const by = metric?.definedBy, ref = by && (by.kind === "base" ? "base" : `${by.kind}:${by.id}`);
  return ref && ref !== shown && ref !== "lock" ? ref : null;
}

/** One case: what it shows, its solution, and the answer. */
function exampleOf(m, file, ref) {
  const { request, expected } = file, own = m.labels.cases?.[file.name] || {}, sums = [];
  const instance = id => request.constraints.find(c => c.instanceId === id);
  const constraint = id => m.d.constraints.find(c => c.id === instance(id).id);
  for (const c of expected.constraints || []) {
    const i = instance(c.instanceId), u = unit(m, constraint(c.instanceId)?.unit, `constraint:${i.id}`);
    sums.push([m.t.isViolation, " ", c.violation === null ? m.t.noValue : h("strong", {}, withUnit(m, c.violation, u)),
      i.hardness === "soft" && c.penalty !== null && [" · ", fill(m.t.isPenalty, { weight: number(i.weight), penalty: number(c.penalty), cost: number(c.penalty * i.weight) })]]);
  }
  if (!sums.length || ref?.startsWith("objective:")) {
    const wanted = new Set(m.d.objectives.filter(o => request.objectives.some(x => x.id === o.id)).map(o => o.metric));
    for (const x of expected.metrics || []) if (wanted.has(x.id)) sums.push([code(x.id), " ", x.value === null ? [m.t.noValue, x.reason && `: ${x.reason}`] : h("strong", {}, withUnit(m, x.value, unit(m, metricOf(m, x.id)?.unit)))]);
  }
  for (const i of expected.issues || []) sums.push([i.rule ? [m.t.notASolution, ": "] : null, code(i.code)]);
  const href = m.served.file?.(`cases/${file.name}.json`);
  return h("figure", {},
    h("p", {}, own.text ? rich(own.text) : h("span", { lang: "en" }, rich(file.source)), href && [" ", outside(href, code(`${file.name}.json`))]),
    draw(m, file, own.rows), sums.length > 0 && h("figcaption", {}, list(sums, h("br"))));
}

/** The cases that measure one item alone, those that break it first. */
function examplesOf(m, ref) {
  const [kind, id] = [ref.split(":")[0], idOf(ref)];
  const names = m.names.filter(n => m.layers.get(n) === "problem_definition_evaluation" && (!m.pieces || m.caseFrom.get(n) === ref));
  return later(names, () => {
    const found = names.map(n => m.cases[n]).filter(({ request: r, expected: e }) => {
      if (r.solution === undefined || e.issues?.length) return false;
      const [mine, others] = kind === "constraint" ? [r.constraints, r.objectives] : [r.objectives, r.constraints];
      return mine.length === 1 && mine[0].id === id && (kind === "objective" || !others.length);
    });
    const size = c => (kind === "constraint" ? c.expected.constraints.reduce((n, x) => n + (x.violation || 0), 0) : 1);
    const places = c => (c.expected.constraints || []).reduce((n, x) => n + x.locations.length, 0);
    const dull = c => /left-out|absent|empty/.test(c.name);
    found.sort((a, b) => !size(a) - !size(b) || dull(a) - dull(b) || places(b) - places(a) || (a.name < b.name ? -1 : 1));
    if (!found.length) return h("p", { class: "v-note" }, m.t.noCase);
    const more = found.length - 1;
    return [exampleOf(m, found[0], ref), more > 0 && h("details", { lazy: () => found.slice(1).map(c => exampleOf(m, c, ref)) },
      h("summary", {}, more === 1 ? m.t.oneMoreCase : fill(m.t.moreCases, { n: more })))];
  });
}

// --- Sections -----------------------------------------------------------------------------------------------------

const section = (id, title, ...body) => h("section", { id: `v-${id}` }, title && h("h2", {}, title), body);
const definitionTerms = pairs => h("dl", { class: "v-terms" }, pairs.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));

function inputSection(m, only) {
  const t = m.t, rows = inputRows(m, only), part = only && only !== "base";
  if (!rows.length) return null;
  const needed = m.d.inputSchema.required || [];
  const schema = only === "base" ? m.base.doc?.inputSchema : part ? null : m.d.inputSchema;
  return section("input", t.input,
    part ? p(t.partInputLead) : p(fill(t.inputLead, { fields: list(needed.map(k => titled(m, `input:/${k}`) || code(k))) })),
    inputTable(m, rows), schema && rawSchema(m, schema));
}

function solutionSection(m) {
  const t = m.t, s = m.d.solutionSchema;
  const pick = m.names.filter(n => m.layers.get(n) === "problem_definition_evaluation" && (!m.pieces || m.caseFrom.get(n) === "base"));
  return section("solution", t.solution, p(t.solutionLead), s.description && words(m, "solution", s.description),
    later(pick, () => {
      const good = pick.map(n => m.cases[n]).find(c => c.request.solution !== undefined && c.expected.valid && !c.expected.infeasible);
      return good ? h("div", { class: "v-narrow" }, draw(m, good)) : null;
    }),
    table("v-fields", [t.field, t.meaning], fieldRows(m, s, m.d.solutionFields, "solution").map(r => r.node)), rawSchema(m, s));
}

function rulesSection(m) {
  const names = m.names.filter(n => m.layers.get(n) === "problem_definition_evaluation" && (!m.pieces || m.caseFrom.get(n) === "base"));
  return section("rules", m.t.rules, p(m.t.rulesLead), m.d.rules.map(r => {
    const fields = list((r.fields || []).map(code));
    return h("article", {}, h("div", {}, h("h3", {}, name(m, `rule:${r.id}`)), titled(m, `rule:${r.id}`) && h("p", { class: "v-id" }, code(r.id)),
      words(m, `rule:${r.id}`, r.description), r.kind && p(code(r.kind), " ", fill(m.t[r.kind] || "", { fields }))),
    h("div", {}, later(names, () => {
      const broken = names.map(n => m.cases[n]).find(c => (c.expected.issues || []).some(i => i.rule === r.id));
      return broken ? exampleOf(m, broken) : null;
    })));
  }));
}

function parameters(m, item) {
  const t = m.t, schema = item.parametersSchema || {};
  if (!item.parameterFields?.length) return p(t.noParameters);
  return h("table", { class: "v-small" }, h("tbody", {}, item.parameterFields.map(f => {
    const s = schema.properties?.[f.name] || {}, own = m.labels.parameters?.[`${item.id}.${f.name}`] || m.labels.parameters?.[f.name];
    const absent = f.whenAbsent && (m.labels.whenAbsent?.[f.whenAbsent] || f.whenAbsent);
    const need = (schema.required || []).includes(f.name) ? t.mustBeGiven
      : absent ? fill(t.whenAbsent, { text: rich(absent) })
      : s.default === undefined || (Array.isArray(s.default) && !s.default.length) ? t.mayBeEmpty : fill(t.byDefault, { value: typeof s.default === "string" ? s.default : JSON.stringify(s.default) });
    const type = typeOf({ ...s, default: undefined }, schema);
    return row(code(f.name), [own ? rich(own) : h("span", { lang: "en" }, rich(f.description)), h("span", { class: "v-type" }, [...type, unit(m, f.unit)].filter(Boolean).join(", "))], need);
  })));
}

/** What is only worth showing when one part is seen alone. */
function partFacts(m, item, ref) {
  const t = m.t, part = m.parts.find(x => x.ref === ref);
  if (!part) return null;
  const input = part.doc?.input || {}, rows = [[t.version, part.version]];
  if (part.doc) {
    const adds = [...(input.fields || []).map(f => f.path), ...(input.vendorData || []).map(v => v.key)];
    const needs = [...(input.requires || []).map(x => [code(x.path || x)]), ...(input.requiresWhenSoft || []).map(x => [code(x.path || x), t.onlySoft])];
    rows.push([t.writtenFor, [code(part.doc.base.id), " ", part.doc.base.version]], [t.addsInput, adds.length ? list(adds.map(code)) : t.addsNothing]);
    if (needs.length) rows.push([t.needsBase, list(needs)]);
  }
  if (item.location) rows.push([t.where, h("span", { lang: "en" }, rich(item.location))]);
  if (item.satisfiedWithin) rows.push([t.satisfiedWithin, number(item.satisfiedWithin)]);
  rows.push([t.digest, outside(m.served.document?.(part.digest), code(part.digest))]);
  return [h("h4", {}, t.thisPart), h("table", { class: "v-small v-facts" }, h("tbody", {}, rows.map(r => row(...r))))];
}

function itemArticle(m, item, kind, alone) {
  const t = m.t, ref = `${kind}:${item.id}`, metric = kind === "objective" ? metricOf(m, item.metric) : null;
  const u = kind === "constraint" ? unit(m, item.unit, ref) : unit(m, metric?.unit);
  const original = item.description || metric?.description || "";
  const facts = kind === "constraint"
    ? [[t.violationUnit, u || t.number], [t.whenSoft, item.penalty ? h("span", { lang: label(m, ref).penalty ? null : "en" }, rich(label(m, ref).penalty || item.penalty)) : t.penaltySame]]
    : [[t.metric, [code(item.metric), u && ` (${u})`, metricFrom(m, metric, ref) && [", ", t.definedIn, " ", metricFrom(m, metric, ref) === "base" ? t.base : link(m, metricFrom(m, metric, ref))]]], [t.direction, code(item.direction)]];
  return h("article", { id: `v-${ref}`, "data-find": textOf([label(m, ref).title, label(m, ref).summary, label(m, ref).aliases || [], item.id, original]).toLowerCase(), "data-own": prefixOf(item.id) ? "own" : "published" },
    h("div", {}, h("h3", {}, name(m, ref)), titled(m, ref) && h("p", { class: "v-id" }, code(item.id)), words(m, ref, original),
      h("h4", {}, t.parameters), parameters(m, item), h("table", { class: "v-small v-facts" }, h("tbody", {}, facts.map(r => row(...r)))),
      alone ? partFacts(m, item, ref) : m.pieces && p(h("a", { href: path(ref) }, t.onlyThis))),
    h("div", {}, examplesOf(m, ref)));
}

function constraintsSection(m) {
  const t = m.t, all = m.d.constraints, translated = all.some(c => titled(m, `constraint:${c.id}`));
  const prefixes = [...new Set(all.map(c => prefixOf(c.id)).filter(Boolean))], mixed = prefixes.length > 0 && all.some(c => !prefixOf(c.id));
  const rows = all.map(c => h("tr", { "data-for": `v-constraint:${c.id}` },
    h("td", {}, h("a", { href: `#v-constraint:${c.id}` }, name(m, `constraint:${c.id}`))), translated && h("td", {}, code(c.id)),
    h("td", {}, c.parameterFields?.length ? list(c.parameterFields.map(f => code(f.name))) : t.noneShort), h("td", {}, unit(m, c.unit, `constraint:${c.id}`) || t.number)));
  return section("constraints", t.constraints, p(t.constraintsLead), definitionTerms(["hard", "soft", "violation", "penalty"].map(k => [k, t[k]])),
    all.length > 5 && h("div", { class: "v-tools" }, h("label", {}, t.find, h("input", { type: "search", placeholder: m.labels.searchHint || t.findHint, autocomplete: "off", "data-role": "find" })),
      mixed && h("div", { class: "v-side", role: "group" }, [["", t.all], ["published", t.published], ["own", prefixes.join(", ")]].map(([k, text]) => h("button", { type: "button", "data-side": k, "aria-pressed": String(!k) }, text)))),
    h("p", { class: "v-none", hidden: true }, t.nothingFound),
    table("v-index", [t.name, ...(translated ? [t.id] : []), t.parameters, t.violationUnit], rows), all.map(c => itemArticle(m, c, "constraint")));
}

function objectivesSection(m) {
  const t = m.t, used = new Set(m.d.objectives.map(o => o.metric)), rest = m.d.metrics.filter(x => !used.has(x.id));
  return section("objectives", t.objectives, p(t.objectivesLead), m.d.objectives.map(o => itemArticle(m, o, "objective")),
    rest.length > 0 && [h("h3", {}, t.otherMetrics), p(t.otherMetricsLead), table("", [t.metric, t.meaning, t.unit, ...(m.pieces ? [t.from] : [])], rest.map(x => row(name(m, `metric:${x.id}`), words(m, `metric:${x.id}`, x.description), unit(m, x.unit) || t.number, ...(m.pieces ? [metricFrom(m, x) ? link(m, metricFrom(m, x)) : ""] : []))))]);
}

function combinedSection(m) {
  const forms = m.d.combinedObjectiveForms || [m.d.combinedObjective];
  return section("combined", m.t.combined, p(m.t.combinedLead, forms.length > 1 && ` ${m.t.oneOf}`), h("div", { class: "v-two" }, forms.map(f =>
    h("div", {}, h("h3", {}, m.t[f.form] || code(f.form)), h("p", { class: "v-id" }, code(f.form)), words(m, `form:${f.form}`, f.description)))));
}

function answerOf(m, file) {
  const e = file.expected;
  if (e.issues?.length) return list([...new Set(e.issues.map(i => i.code))].map(code));
  if (e.infeasible) return m.t.infeasible;
  if (file.request.solution === undefined) return m.t.accepted;
  return list([...e.constraints.map(c => `${c.instanceId} ${c.violation === null ? m.t.noValue : number(c.violation)}`),
    ...(e.combinedObjective === null || !e.combinedObjective ? [] : [`${m.t.combined} ${[e.combinedObjective].flat().map(number).join(", ")}`])]) || m.t.accepted;
}

function casesSection(m, only) {
  const t = m.t, names = m.names.filter(n => !only || m.caseFrom.get(n) === only), codes = m.d.issueCodes.filter(c => !only || (m.codeFrom.get(c.code) || "base") === only);
  if (!names.length && !codes.length) return null;
  const tests = n => (m.layers.get(n) === "problem_definition_input" ? t.input : t.solution);
  const rows = () => names.map(n => {
    const file = m.cases[n], from = m.caseFrom.get(n);
    return row(outside(m.served.file?.(`cases/${n}.json`), code(n)), tests(n), !only && m.pieces ? (from ? link(m, from) : "") : null, answerOf(m, file), h("span", { lang: "en" }, rich(m.labels.cases?.[n]?.text || file.source)));
  });
  const head = [t.name, t.tests, ...(!only && m.pieces ? [t.from] : [""]), t.answer, t.meaning];
  const ev = m.d.evaluator, tolerance = m.d.tolerance;
  return section("cases", t.cases, p(t.casesLead),
    names.length > 0 && h("details", { lazy: () => later(names, () => table("", head, rows())) }, h("summary", {}, fill(t.caseCount, { n: names.length }))),
    codes.length > 0 && h("details", {}, h("summary", {}, `${t.issueCodes} (${codes.length})`), table("", null, codes.map(c => row(code(c.code), h("span", { lang: "en" }, rich(c.description)))))),
    !only && h("details", {}, h("summary", {}, t.files), h("table", { class: "v-small v-facts" }, h("tbody", {},
      row(t.evaluator, [outside(m.served.file?.(ev.path), code(ev.path)), " ", ev.command && code(ev.command.join(" ")), h("br"), code(ev.digest.sha256)]),
      m.d.lock && row(t.lockDigest, [code(m.d.lock.digest.sha256), h("br"), t.lockDigestIs]),
      tolerance && row(t.tolerance, [fill(t.relative, { n: number(tolerance.relative) }), ", ", fill(t.absolute, { n: number(tolerance.absolute) })])))));
}

/** One solution measured by many parts at once: a combination case of the lock. */
function exampleSection(m) {
  const names = m.labels.example ? [m.labels.example] : m.names.filter(n => m.caseFrom.get(n) === "lock" && m.layers.get(n) === "problem_definition_evaluation");
  if (!names.length) return null;
  return section("example", null, later(names, () => {
    const file = names.map(n => m.cases[n]).filter(c => typeof c.expected.combinedObjective === "number" && c.request.solution !== undefined)
      .sort((a, b) => b.request.constraints.length + b.request.objectives.length - a.request.constraints.length - a.request.objectives.length)[0];
    return file ? measured(m, file) : null;
  }));
}

function measured(m, file) {
  const t = m.t, { request: r, expected: e } = file, hard = [], costs = [];
  let sum = 0;
  for (const o of r.objectives) {
    const own = m.d.objectives.find(x => x.id === o.id), value = e.metrics.find(x => x.id === own.metric)?.value, scale = o.parameters?.scale;
    const sign = own.direction === "maximize" ? -1 : 1, cost = (sign * value / (scale ?? 1)) * o.weight;
    sum += cost;
    costs.push([name(m, `objective:${o.id}`), `${sign < 0 ? "−" : ""}${number(value)}${scale !== undefined && scale !== 1 ? ` ÷ ${number(scale)}` : ""} × ${number(o.weight)} = ${number(cost)}`]);
  }
  for (const c of r.constraints) {
    const result = e.constraints.find(x => x.instanceId === c.instanceId), called = m.labels.instances?.[c.instanceId] || name(m, `constraint:${c.id}`);
    const shown = result.locations.length ? h("button", { type: "button", "data-pick": c.instanceId, "aria-pressed": "false" }, called) : h("span", {}, called);
    if (c.hardness === "hard") { hard.push([shown, result.violation ? t.broken : t.kept, result.violation]); continue; }
    sum += result.penalty * c.weight;
    costs.push([shown, `${number(result.penalty)} × ${number(c.weight)} = ${number(result.penalty * c.weight)}`]);
  }
  const adds = Math.abs(sum - e.combinedObjective) <= 1e-9 * Math.max(1, Math.abs(sum));
  if (!adds) m.problems.push(`${file.name}: the terms add to ${sum}, the case says ${e.combinedObjective}`);
  const broken = hard.filter(x => x[2]).length, line = ([a, b]) => h("li", {}, a, h("b", {}, b));
  return h("div", { class: "v-measured" },
    h("div", {}, h("h2", {}, t.measured), draw(m, file, m.labels.cases?.[file.name]?.rows), e.constraints.some(c => c.locations.length) && h("p", { class: "v-note" }, t.pick)),
    h("div", {}, hard.length > 0 && [h("h3", {}, t.hardHead), h("ul", {}, hard.map(line))], h("h3", {}, t.softHead),
      h("ul", {}, adds && costs.map(line), h("li", { class: "v-sum" }, t.combined, h("b", {}, number(e.combinedObjective)))),
      h("p", { class: "v-verdict" }, broken === 1 ? t.rejectedOne : broken ? fill(t.rejected, { n: broken }) : t.usable)));
}

// --- Views --------------------------------------------------------------------------------------------------------

function packageView(m) {
  const t = m.t, prefixes = [...new Set(m.parts.map(x => prefixOf(x.id)).filter(Boolean))], one = prefixes.length === 1 ? prefixes[0] : null;
  const short = id => (one && prefixOf(id) === one ? id.slice(one.length + 1) : id);
  const brick = x => h("a", { class: prefixOf(x.id) ? "v-own" : "v-pub", href: path(x.ref) }, titled(m, x.ref) ? [titled(m, x.ref), h("small", {}, code(short(x.id)), " ", x.version)] : [code(short(x.id)), h("small", {}, x.version)]);
  const layer = kind => {
    const found = m.parts.filter(x => x.kind === kind).sort((a, b) => !prefixOf(a.id) - !prefixOf(b.id));
    return found.length > 0 && h("div", { class: "v-layer" }, h("div", {}, h("h3", {}, h("a", { href: `#/${kind}s` }, `${t[`${kind}s`]} ${found.length}`)), p(t[`${kind}sShort`])), h("div", { class: "v-bricks" }, found.map(brick)));
  };
  const solution = titled(m, "solution");
  return section("package", t.package, p(t.packageLead), h("div", { class: "v-frame" },
    h("div", { class: "v-layer" }, h("div", {}, h("h3", {}, h("a", { href: "#/lock" }, t.lock))), p(t.lockShort)), layer("objective"), layer("constraint"),
    h("div", { class: "v-layer v-base" }, h("div", {}, h("h3", {}, h("a", { href: "#/base" }, t.base)), p(t.baseShort)), h("div", {}, p(code(m.base.id), " ", m.base.version),
      p(fill(t.baseInput, { fields: list((m.d.inputSchema.required || []).map(k => titled(m, `input:/${k}`) || k)) })), solution && p(fill(t.baseSolution, { title: solution })), p(fill(t.baseRules, { n: m.d.rules.length }))))),
  one && h("p", { class: "v-note" }, fill(t.partsKey, { prefix: one })), h("p", { class: "v-whole" }, h("a", { href: "#/whole" }, t.whole), " ", t.wholeLead));
}

const baseView = m => [
  section("base", m.t.base, p(outside(m.served.document?.(m.base.digest), code(m.base.id)), " ", m.base.version), p(m.t.baseLead), p(m.t.baseHasNone)),
  inputSection(m, "base"), solutionSection(m), rulesSection(m), combinedSection(m), casesSection(m, "base")];

function lockView(m) {
  const t = m.t, l = m.lock, a = l.assembler, served = sha => m.served.document?.(sha);
  const translated = m.parts.some(x => titled(m, x.ref));
  const inside = x => {
    const files = [x.doc.module && { path: x.doc.module.path, sha: x.doc.module.digest.sha256 }, ...x.doc.cases.map(c => ({ path: c.path, sha: c.digest.sha256 }))].filter(Boolean);
    return h("details", {}, h("summary", {}, files.length), h("ul", { class: "v-places" }, files.map(f => h("li", {}, outside(served(f.sha), code(f.path))))));
  };
  return section("lock", t.lock, p(outside(m.served.file?.("lock.json"), code(l.id)), " ", l.version), p(fill(t.lockLead, { n: m.parts.length })), p(t.lockChange),
    table("", [t.kind, t.id, ...(translated ? [t.name] : []), t.version, t.digest, ...(m.pieces ? [t.module] : [])], [m.base, ...m.parts].map(x => row(x.kind, m.pieces ? h("a", { href: path(x.ref) }, code(x.id)) : code(x.id), ...(translated ? [titled(m, x.ref) || ""] : []), x.version, outside(served(x.digest), h("code", { title: x.digest }, x.digest.slice(0, 12))), ...(m.pieces ? [inside(x)] : [])))),
    h("table", { class: "v-small v-facts" }, h("tbody", {}, row(t.assembler, [outside(served(a.digest.sha256), code(a.id)), ` ${a.version}: `, t.assemblerIs]),
      (l.cases || []).length > 0 && row(t.combinations, [list(l.cases.map(c => outside(served(c.digest.sha256), code(stem(c.path))))), `: ${t.combinationsAre}`]),
      (l.parts || []).map(x => row(x.kind, [code(x.id), " ", x.version])), row(t.lockDigest, [code(m.d.lock.digest.sha256), h("br"), t.lockDigestIs]))),
    m.notTaken.length > 0 && [h("h3", {}, t.notTaken), p(t.notTakenLead), h("div", { class: "v-ghosts" }, m.notTaken.map(x => h("i", {}, x.id)))]);
}

const wholeView = m => [exampleSection(m), inputSection(m), solutionSection(m), rulesSection(m), constraintsSection(m), objectivesSection(m), combinedSection(m), casesSection(m)];

function partView(m, ref) {
  const kind = ref.split(":")[0], item = m.d[`${kind}s`].find(x => x.id === idOf(ref));
  return [h("p", { class: "v-up" }, h("a", { href: `#/${kind}s` }, kind === "constraint" ? m.t.allConstraints : m.t.allObjectives)), h("div", { class: "v-alone" }, itemArticle(m, item, kind, true)), inputSection(m, ref), casesSection(m, ref)];
}

/** The views a definition has: `whole` alone when it was published whole. */
export const viewsOf = m => (m.lock && !m.pieces ? ["whole", "lock"] : m.lock ? ["package", "base", "constraints", "objectives", "lock", "whole"] : ["whole"]);

/** A view from its address (`base`, `constraints/ai.example/night_gap`), or null when there is none. */
export function viewAt(m, address) {
  if (viewsOf(m).includes(address)) return address;
  const [, kind, id] = /^(constraint|objective)s\/(.+)$/.exec(address) || [];
  return m.pieces && kind && m.d[`${kind}s`].some(x => x.id === id) ? `${kind}:${id}` : null;
}

/** One view, as a tree. */
export function page(m, view) {
  const t = m.t, views = viewsOf(m), at = view.includes(":") ? `${view.split(":")[0]}s` : view;
  const count = { constraints: m.d.constraints.length, objectives: m.d.objectives.length, rules: m.d.rules.length };
  const body = view.includes(":") ? partView(m, view)
    : { package: packageView, base: baseView, constraints: constraintsSection, objectives: objectivesSection, lock: lockView, whole: wholeView }[view](m);
  const jumps = view === "base" || view === "whole" ? [body].flat().filter(s => s && s.attrs.id !== "v-base").map(s => s.attrs.id.slice(2)) : [];
  const called = k => (count[k] === undefined ? t[k] : `${t[k]} ${count[k]}`);
  return h("div", { class: `ocp-viewer v-at-${at}`, lang: m.labels.language || "en" },
    (views.length > 1 || jumps.length > 0) && h("nav", { class: "v-nav" }, views.length > 1 && h("div", { class: "v-tabs" }, views.map(v => h("a", { href: `#/${v}`, "aria-current": v === at ? "page" : null }, called(v)))),
      jumps.length > 0 && h("div", { class: "v-jumps" }, jumps.map(k => h("a", { href: `#v-${k}` }, called(k))))), body);
}

// --- On a page ----------------------------------------------------------------------------------------------------

function toDOM(node, m) {
  if (Array.isArray(node)) { const all = document.createDocumentFragment(); for (const n of node) if (n !== null && n !== undefined && n !== false && n !== "") all.append(toDOM(n, m)); return all; }
  if (typeof node !== "object") return document.createTextNode(String(node));
  if (node.later) {
    if (node.later.every(n => m.cases[n])) return toDOM([node.render()].flat(), m);
    const wait = toDOM(h("p", { class: "v-note" }, m.t.loading), m);
    m.load(node.later).then(() => wait.replaceWith(toDOM([node.render()].flat(), m)), () => { wait.textContent = m.t.failed; });
    return wait;
  }
  const made = document.createElement(node.tag);
  for (const [k, v] of Object.entries(node.attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "lazy") made.addEventListener("toggle", () => { if (made.open) made.append(toDOM([v()].flat(), m)); }, { once: true });
    else made.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of node.kids) made.append(toDOM(kid, m));
  return made;
}

/**
 * Shows a package in `container`. The view is in the address (`#/base`, `#/constraints/coverage`), so it can be linked
 * and the back button works.
 */
export function mount(container, pkg) {
  const m = read(pkg), scrolled = new Map(), find = { text: "", side: "" };
  let root = null, address = "";
  const asked = () => { try { return decodeURIComponent(location.hash).replace(/^#\/?/, ""); } catch { return ""; } };

  const filter = () => {
    const words = find.text.trim().toLowerCase().split(/\s+/).filter(Boolean), items = root.querySelectorAll("#v-constraints article");
    let n = 0;
    for (const a of items) {
      const ok = (!find.side || a.dataset.own === find.side) && words.every(w => a.dataset.find.includes(w));
      a.hidden = !ok; n += ok;
      for (const r of root.querySelectorAll("tr[data-for]")) if (r.dataset.for === a.id) r.hidden = !ok;
    }
    for (const b of root.querySelectorAll("[data-side]")) b.setAttribute("aria-pressed", String(b.dataset.side === find.side));
    const none = root.querySelector(".v-none"), field = root.querySelector("[data-role=find]");
    if (none) none.hidden = n > 0;
    if (field && field.value !== find.text) field.value = find.text;
  };

  const show = to => {
    if (root) scrolled.set(address, scrollY);
    address = viewAt(m, to) ? to : viewsOf(m)[0];
    const made = toDOM(page(m, viewAt(m, address)), m);
    container.replaceChildren(made);
    root = made;
    if (root.querySelector("#v-constraints")) filter();
  };

  container.addEventListener("click", event => {
    const button = event.target.closest("button"), a = event.target.closest('a[href^="#"]');
    if (button?.dataset.side !== undefined) { find.side = button.dataset.side; filter(); return; }
    if (button?.dataset.pick !== undefined) {
      const on = button.getAttribute("aria-pressed") !== "true", box = button.closest(".v-measured");
      for (const b of box.querySelectorAll("[data-pick]")) b.setAttribute("aria-pressed", String(b === button && on));
      box.classList.toggle("v-picking", on);
      for (const c of box.querySelectorAll("[data-m]")) c.classList.toggle("v-on", on && JSON.parse(c.dataset.m).includes(button.dataset.pick));
      return;
    }
    if (!a || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const href = a.getAttribute("href");
    if (!href.startsWith("#/")) {
      const target = document.getElementById(href.slice(1));
      if (target?.hidden) { find.text = ""; find.side = ""; filter(); }
      target?.scrollIntoView();
      return;
    }
    const inTabs = a.closest(".v-nav");
    show(href.slice(2));
    try { history.pushState(null, "", href); } catch { /* a sandboxed frame may refuse; the view still changes */ }
    const top = container.getBoundingClientRect().top;
    if (top < 0) scrollBy(0, top);
    const to = inTabs ? root.querySelector("[aria-current]") : root.querySelector(".v-alone h3, h2");
    if (to) { if (!inTabs) to.tabIndex = -1; to.focus({ preventScroll: true }); }
  });
  container.addEventListener("input", event => { if (event.target.dataset.role === "find") { find.text = event.target.value; filter(); } });
  const back = () => {
    if (!container.isConnected) { removeEventListener("popstate", back); return; }
    if (location.hash && !location.hash.startsWith("#/")) return;  // a link of the page around it
    show(asked());
    scrollTo(0, scrolled.get(address) || 0);
  };
  addEventListener("popstate", back);
  show(asked());
  return m;
}

// --- Getting a package --------------------------------------------------------------------------------------------

async function getJSON(url) {
  const answer = await fetch(url, { headers: { accept: "application/json" } });
  if (!answer.ok) throw new Error(`${url}: HTTP ${answer.status}`);
  return answer.json();
}

/**
 * A package from an OCP registry's read API (`api`, such as https://registry.example/v0). The pieces come at once and
 * the case files when a view needs them. `get` fetches one address as JSON.
 */
export async function fromRegistry(api, id, version, { get = getJSON, labels = null } = {}) {
  const enc = encodeURIComponent, of = (i, v) => `${api}/definitions/${enc(i)}/versions/${enc(v)}/files`, files = of(id, version);
  const file = at => `${files}/${at.split("/").map(enc).join("/")}`, document_ = sha => `${files}/documents/${sha}`;
  const definition = await get(file("definition.json"));
  const lock = definition.lock ? await get(file("lock.json")) : null;
  let documents = null, notTaken = [];
  if (lock) {
    const all = pins => Promise.all(pins.map(x => get(document_(x.digest.sha256))));
    const [[base], constraints, objectives, published] = await Promise.all([all([lock.base]), all(lock.constraints), all(lock.objectives),
      lock.base.id === lock.id ? null : get(`${of(lock.base.id, lock.base.version)}/lock.json`).catch(() => null)]);
    documents = { base, constraints, objectives };
    const taken = new Set([...lock.constraints, ...lock.objectives].map(x => x.id));
    notTaken = published ? [...published.constraints, ...published.objectives].filter(x => !taken.has(x.id)) : [];
  }
  return { definition, lock, documents, notTaken, labels, load: n => get(file(`cases/${n}.json`)), served: { file, document: document_ } };
}
