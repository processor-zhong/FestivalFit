"use strict";

const $ = (id) => document.getElementById(id);
const terminal = new Set(["COMPLETED", "NO_SOLUTION", "INCOMPLETE", "FAILED", "CANCELLED"]);
let sessionId = localStorage.getItem("festivalfit-session");
let snapshot, source, selected, watched, busy = false;
let selectedTitle = "";
let refreshSequence = 0;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function safeUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : null;
  } catch { return null; }
}
function money(cents) { return "S$" + (cents / 100).toFixed(2); }
function showError(error) {
  $("error").hidden = !error;
  $("error").textContent = error?.message || "";
}
async function api(path, body) {
  const response = await fetch("/api/sessions" + path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error);
  return value;
}
async function create() {
  const session = await api("", {});
  source?.close();
  source = watched = selected = null;
  selectedTitle = "";
  sessionId = session.id;
  snapshot = session;
  localStorage.setItem("festivalfit-session", sessionId);
  $("config").reset();
  render();
}
async function refresh() {
  const current = sessionId;
  const sequence = ++refreshSequence;
  const value = await api("/" + current);
  if (sessionId !== current || sequence !== refreshSequence) return;
  snapshot = value;
  render();
}
function requestFromForm() {
  const input = new FormData($("config"));
  const optional = (name) => input.get(name) || null;
  const number = (name) => optional(name) === null ? null : Number(input.get(name));
  return {
    date_start: input.get("date_start"), date_end: optional("date_end"),
    earliest_start: optional("earliest_start"), latest_end: optional("latest_end"),
    budget_cents: number("budget") === null ? null : Math.round(number("budget") * 100),
    film_count: number("film_count"), buffer_minutes: number("buffer_minutes"),
    genres: input.getAll("genres"), genre_mode: input.has("genre_only") ? "only" : "prefer",
    transport: input.get("transport"),
    required_titles: input.get("required_titles").split(/[,，]/).map((x) => x.trim()).filter(Boolean),
    notes: input.get("notes").trim()
  };
}
function fillForm(req) {
  const controls = $("config").elements;
  for (const key of ["date_start","date_end","earliest_start","latest_end","film_count","transport","buffer_minutes","notes"]) {
    controls.namedItem(key).value = req[key] ?? "";
  }
  controls.namedItem("budget").value = req.budget_cents === null ? "" : req.budget_cents / 100;
  controls.namedItem("required_titles").value = req.required_titles.join(", ");
  controls.namedItem("genre_only").checked = req.genre_mode === "only";
  for (const input of $("config").querySelectorAll("[name=genres]")) input.checked = req.genres.includes(input.value);
}
function planCard(plan) {
  const card = element("article", undefined, "result");
  card.append(element("h3", plan.title), element("p", money(plan.total_price_cents) + " · " + plan.reason));
  for (const film of plan.screenings) {
    const row = element("div", undefined, "screening");
    const placeholder = element("span", "无海报", "poster-placeholder");
    const url = safeUrl(film.poster_url);
    if (url) {
      const poster = element("img", undefined, "poster");
      poster.alt = film.title + " 海报";
      poster.addEventListener("error", () => poster.replaceWith(placeholder), {once:true});
      poster.src = url;
      row.append(poster);
    } else row.append(placeholder);
    const info = element("div");
    const detail = [film.date, film.start + "–" + film.end + (film.end_time_basis ? "（预计）" : ""), film.venue, film.hall, film.address,
      Number.isInteger(film.price_cents) ? money(film.price_cents) : "票价未知",
      film.availability || "库存未确认"].filter(Boolean).join(" · ");
    info.append(element("strong", film.title + (film.genre ? " · " + film.genre : "")), element("div", detail, "muted"));
    if (film.end_time_basis) info.append(element("div", film.end_time_basis, "muted"));
    const link = safeUrl(film.source_url);
    if (link) {
      const anchor = element("a", "场次来源");
      anchor.href = link;
      anchor.target = "_blank";
      anchor.rel = "noopener noreferrer";
      info.append(anchor);
    }
    row.append(info);
    card.append(row);
  }
  for (const leg of plan.transfers || []) {
    card.append(element("p", leg.from + " → " + leg.to + " · " + leg.mode + " " + leg.minutes +
      " 分钟 · 缓冲 " + leg.buffer_minutes + " 分钟 · 余量 " + leg.margin_minutes + " 分钟", "muted"));
  }
  let sourceText = [plan.validation_summary, plan.source_scope].filter(Boolean).join(" · ");
  if (plan.queried_at) sourceText += " · " + new Date(plan.queried_at).toLocaleString("zh-SG", {timeZone:"Asia/Singapore"});
  const choose = element("button", "引用这个方案");
  choose.addEventListener("click", () => {
    selected = plan.id;
    selectedTitle = plan.title;
    renderReference();
    $("feedback").elements.namedItem("text").focus();
  });
  card.append(element("p", sourceText, "muted"), choose);
  return card;
}
function renderReference() {
  const ref = $("reference");
  ref.textContent = selected ? "引用方案 · " + selectedTitle + " " : "";
  if (selected) {
    const clear = element("button", "取消引用");
    clear.type = "button";
    clear.onclick = () => { selected = null; renderReference(); };
    ref.append(clear);
  }
}
function render() {
  renderAgentInput();
  const run = snapshot.runs.at(-1);
  $("activity").replaceChildren();
  $("history").replaceChildren();
  $("feedback").hidden = !run;
  $("cancel").hidden = !run || terminal.has(run.state);
  $("start").textContent = run ? "按面板条件重新规划" : "开始规划";
  renderReference();
  for (const message of snapshot.messages.filter((item) => item.version === 0)) {
    const block = element("div", undefined, "message");
    block.append(element("strong", message.role === "user" ? "你" : "FestivalFit"), element("div", message.text));
    $("history").append(block);
  }
  if (!run) {
    $("activity").append(element("p", "选择日期后，进度与方案会显示在这里。"));
    return;
  }
  const details = element("details");
  details.open = true;
  details.append(element("summary", "本轮活动"), ...run.events.map((e) => element("div", e.message)));
  $("activity").append(element("strong", run.events.at(-1)?.message), details);
  if (run.retrieval) {
    const retrieved = run.retrieval;
    const listing = element("details");
    listing.open = !run.plans.length;
    listing.append(element("summary", "官网在线检索记录 · " + retrieved.total_count + " 个场次"));
    listing.append(element("p", retrieved.scope, "muted"));
    if (retrieved.queried_at) listing.append(element("p", "查询时间：" + new Date(retrieved.queried_at).toLocaleString(), "muted"));
    for (const film of retrieved.screenings) {
      const row = element("div", undefined, "result");
      row.append(element("strong", film.title));
      row.append(element("p", [film.date, film.start + "–" + film.end,
        Number.isInteger(film.price_cents) ? money(film.price_cents) : "票价未确认",
        film.availability, film.end_time_basis].filter(Boolean).join(" · "), "muted"));
      const url = safeUrl(film.booking_url || film.source_url);
      if (url) {
        const link = element("a", "查看官网场次");
        link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
        row.append(link);
      }
      for (const note of film.verification_notes || []) row.append(element("p", note, "muted"));
      listing.append(row);
    }
    $("activity").append(listing);
  }
  if (run.state === "WAITING_FOR_USER") {
    const form = element("form", undefined, "question");
    const input = element("input");
    input.type = "number";
    input.step = ".01";
    input.min = "0";
    input.required = true;
    input.setAttribute("aria-label", "新的预算（S$）");
    input.placeholder = "新的预算（S$）";
    form.append(element("strong", "等待你的决定"), element("p", run.question.message + " · " + run.question.scope),
      input, element("button", "确认新预算", "primary"));
    form.onsubmit = (event) => act(event, async () => {
      await api("/" + sessionId + "/runs/" + run.id + "/answers", {
        question_id: run.question.id, version: run.version,
        patch: {budget_cents: Math.round(Number(input.value) * 100)}
      });
      await refresh();
      fillForm(snapshot.versions.at(-1));
    });
    $("activity").append(form);
  }
  for (const previous of snapshot.runs) {
    if (previous.plans.length) {
      const section = element("details");
      section.open = previous.id === run.id;
      section.append(element("summary", "第 " + previous.version + " 轮 · " + previous.plans.length + " 个方案"));
      section.append(...previous.plans.map(planCard));
      $("history").append(section);
    }
    for (const message of snapshot.messages.filter((item) => item.version === previous.version)) {
      const block = element("div", undefined, "message");
      block.append(element("strong", message.role === "user" ? "你" : "FestivalFit"), element("div", message.text));
      $("history").append(block);
    }
  }
  if (!terminal.has(run.state) && watched !== run.id) watch(run);
  if (terminal.has(run.state)) {
    source?.close();
    watched = null;
  }
}
function watch(run) {
  source?.close();
  watched = run.id;
  const stream = new EventSource("/api/sessions/" + sessionId + "/runs/" + run.id + "/events");
  source = stream;
  stream.onmessage = async () => {
    if (source !== stream) return;
    try { await refresh(); } catch (error) { showError(error); }
  };
  stream.addEventListener("end", () => stream.close());
  stream.onerror = () => {
    if (source === stream && !terminal.has(snapshot.runs.at(-1)?.state)) {
      showError(new Error("进度连接中断，正在重连。"));
    }
  };
  stream.onopen = () => { if (source === stream) showError(null); };
}
async function act(event, fn) {
  event?.preventDefault();
  if (busy) return;
  busy = true;
  showError(null);
  const buttons = document.querySelectorAll("button");
  buttons.forEach((button) => { button.disabled = true; });
  try { await fn(); } catch (error) { showError(error); }
  finally { busy = false; buttons.forEach((button) => { button.disabled = false; }); }
}
function renderAgentInput() {
  let form = $("agent-input");
  const enabled = ["gemini-offline", "gemini-live"].includes(snapshot.mode);
  const live = snapshot.mode === "gemini-live";
  if (enabled) {
    const multi = snapshot.online_sources?.includes("shaw-plq-live");
    document.querySelector("header span").textContent = live ? (multi ? "新加坡 · Filmhouse + Shaw PLQ 在线查询" : "新加坡 · Filmhouse 在线查询") : "新加坡 · 离线联调";
    document.querySelector(".intro p").textContent = live
      ? (multi ? "在线查询 Filmhouse Golden Mile Tower 和 Shaw PLQ 普通数字2D厅。" : "在线查询 Filmhouse Golden Mile Tower。")
        + "普通成人票，不含另收在线交易费；库存是查询时状态，未锁座。散场时间为估计。"
        + (multi ? (snapshot.online_routes_configured ? "已配置OneMap，跨影院路线按实际补查结果校验。" : "未配置OneMap：可查询两家影院，但不能交付跨影院组合。") : "")
      : "Gemini 理解自然语言并调用规划工具；当前电影场次与路线仍为离线样例。";
  }
  if (form) { form.hidden = !enabled; return; }
  if (!enabled) return;
  form = element("form");
  form.id = "agent-input";
  const label = element("label", "用自然语言开始规划或修改条件");
  const input = element("textarea");
  input.rows = 3;
  input.required = true;
  input.maxLength = 6000;
  input.placeholder = live ? "例如：2026年12月5日看两部电影，票价总预算50新元。请使用官网片名。"
    : "例如：2026年12月5日看两部，40新元内，必看黑球，偏好悬疑。";
  label.append(input);
  const button = element("button", "发送给 Gemini", "primary");
  const status = element("p", "", "muted");
  status.setAttribute("role", "status");
  form.append(label, button, status);
  $("activity").before(form);
  form.onsubmit = (event) => act(event, async () => {
    status.textContent = "Gemini 正在理解要求并选择工具，请稍候……";
    try {
      const reply = await api("/" + sessionId + "/messages", {text: input.value, plan_id: selected});
      if (reply.run) selected = null;
      input.value = "";
      await refresh();
      if (reply.run) fillForm(snapshot.versions.at(-1));
    } finally { status.textContent = ""; }
  });
}
$("new").onclick = (event) => act(event, create);
$("config").onsubmit = (event) => act(event, async () => {
  await api("/" + sessionId + "/runs", {request: requestFromForm(), request_id: crypto.randomUUID()});
  selected = null;
  await refresh();
});
$("feedback").onsubmit = (event) => act(event, async () => {
  const field = $("feedback").elements.namedItem("text");
  const reply = await api("/" + sessionId + "/messages", {text: field.value, plan_id: selected});
  field.value = "";
  if (reply.run) selected = null;
  await refresh();
  if (reply.run) fillForm(snapshot.versions.at(-1));
});
$("cancel").onclick = (event) => act(event, async () => {
  await api("/" + sessionId + "/runs/" + snapshot.runs.at(-1).id + "/cancel", {});
  await refresh();
});
(async () => {
  try {
    if (!sessionId) await create();
    else {
      try { await refresh(); } catch { await create(); }
      if (snapshot.versions.length) fillForm(snapshot.versions.at(-1));
    }
  } catch (error) { showError(error); }
})();
