const $ = (selector) => document.querySelector(selector);

function el(tag, options = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(options)) {
    if (key === "class") node.className = value;
    else node[key] = value;
  }
  node.append(...children); // strings become text, never HTML
  return node;
}

function show(value) {
  if (value === null) return "none";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") {
    const size = Math.abs(value);
    const precise = size >= 100 ? { maximumFractionDigits: 1 } : size >= 1 ? { maximumFractionDigits: 2 } : { maximumSignificantDigits: 3 };
    return value.toLocaleString("en", precise);
  }
  return value;
}

function table({ columns, rows }) {
  const numeric = columns.map((_, i) => rows.some((r) => typeof r[i] === "number"));
  const side = (i) => (numeric[i] ? "num" : "");
  const head = el("tr", {}, ...columns.map((c, i) => el("th", { class: side(i), scope: "col" }, c.replaceAll("_", " "))));
  const body = rows.map((r) => el("tr", {}, ...r.map((v, i) => el("td", { class: side(i) }, show(v)))));
  return el("div", { class: "scroll", tabIndex: 0 }, el("table", {}, el("thead", {}, head), el("tbody", {}, ...body)));
}

function steps(list) {
  return el("ol", { class: "steps" }, ...list.map((s) =>
    el("li", {}, el("details", {}, el("summary", {}, s.name.replaceAll("_", " ")), table(s)),
      el("span", { class: "count" }, s.count === null ? "no preview" : `${show(s.count)} ${s.count === 1 ? "row" : "rows"}`))));
}

function details(title, text) {
  return el("details", {}, el("summary", {}, title), el("pre", {}, text));
}

const HEADINGS = { clarify: "I need one detail first", unsupported: "This data can't answer that", failed: "No answer" };

function render(data) {
  const card = el("article", { class: "card" }, el("h3", {}, data.question));
  if (data.kind !== "query") {
    card.append(el("p", { class: "verdict" }, HEADINGS[data.kind]), el("p", {}, data.message));
    return card;
  }
  const r = data.result;
  if (r.rows.length < 2) card.append(el("p", { class: "verdict" }, r.answer));
  card.append(el("p", { class: "reading" }, `How I read it: ${r.reading}`));
  if (r.rows.length > 1) card.append(table(r));
  card.append(...r.notes.map((n) => el("p", { class: "note" }, n)));
  if (r.steps.length) card.append(el("h3", {}, "Steps, recomputed one at a time"), steps(r.steps));
  const used = `Read from: ${r.tables.join(", ")}.` + (r.dates.length ? ` Dates in the query: ${r.dates.join(", ")}.` : "");
  card.append(el("p", { class: "hint" }, used));
  if (data.attempts > 1) card.append(el("p", { class: "hint" }, `The first query failed its checks. Attempt ${data.attempts} passed.`));
  card.append(details("SQL that ran", r.sql));
  if (data.recorded) card.append(el("p", { class: "hint" }, `Query recorded from ${data.recorded}. The numbers were worked out just now.`));
  return card;
}

async function get(url, options) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That question couldn't be read. Use 3 to 300 characters.");
  return data;
}

async function answer(url, options) {
  const box = $("#answer");
  box.hidden = false;
  box.replaceChildren(el("p", { class: "hint" }, "Working on it…"));
  document.querySelectorAll("form button, .chips button").forEach((b) => (b.disabled = true));
  try {
    box.replaceChildren(render(await get(url, options)));
  } catch (error) {
    box.replaceChildren(el("p", { class: "note" }, error.message));
  }
  document.querySelectorAll(".chips button").forEach((b) => (b.disabled = false));
  $("form button").disabled = !live;
}

let live = false;

$("#ask").addEventListener("submit", (event) => {
  event.preventDefault();
  const question = $("#question").value;
  answer("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) });
});

function scores(results) {
  if (!results) return;
  $("#scores").hidden = false;
  $("#score-note").textContent = results.note;
  $("#score-more").textContent = results.caveat;
  $("#bars").replaceChildren(...results.bars.map((b) => {
    const fill = el("div", { class: b.ours ? "fill ours" : "fill" });
    fill.style.width = `${b.score}%`;
    return el("div", { class: "bar" }, el("span", {}, b.name), el("div", { class: "track" }, fill), el("strong", {}, `${b.score}%`));
  }));
}

const about = await get("/api/about");
live = about.live;
$("#dates").textContent = `${about.first_day} to ${about.last_day}`;
$("#mode").textContent = live ? `Questions go to ${about.model}. Don't type anything private.` : "Live questions are off here, so use the recorded examples below.";
$("#question").placeholder = "Which slow pages get the most visits?";
$("#question").disabled = $("form button").disabled = !live;
$("#examples").append(...about.examples.filter((e) => !e.pair).map((e) => {
  const button = el("button", { type: "button" }, e.question);
  button.addEventListener("click", () => answer(`/api/examples/${e.id}`));
  return button;
}));
scores(about.results);
const twins = await Promise.all(about.examples.filter((e) => e.pair).map((e) => get(`/api/examples/${e.id}`)));
$("#twins .pair").replaceChildren(...twins.map(render));
