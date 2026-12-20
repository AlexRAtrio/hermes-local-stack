"use strict";
const KEY = document.querySelector('meta[name="console-key"]').content;
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (n) => (n == null ? "–" : Number(n).toLocaleString());
const when = (t) => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

async function api(path, body) {
  const opts = { headers: { "X-Console-Key": KEY } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({ error: r.statusText }));
  // The console restarted since this page loaded (new per-run key): reload once to pick up the new key.
  if (r.status === 403 && /stale page key/.test(data.error || "") && !sessionStorage.getItem("reloaded")) {
    sessionStorage.setItem("reloaded", "1");
    location.reload();
    return new Promise(() => {});
  }
  if (r.ok) sessionStorage.removeItem("reloaded");
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

function toast(msg, bad) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = bad ? "bad" : "";
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), bad ? 9000 : 5000);
}

// ------------------------------------------------------------------ tabs
const loaders = {};
function show(tab) {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === tab));
  location.hash = tab;
  document.body.classList.toggle("wide", tab === "hermes");
  if (tab === "chat") $("#tab-classic-chat").hidden = false;   // the classic chat, reachable at #chat
  loaders[tab]?.();
}
document.querySelectorAll("#tabs button").forEach((b) => (b.onclick = () => show(b.dataset.tab)));

// ------------------------------------------------------------------ backend toggle
const BACKEND_ERRORS = {
  no_credit: "Anthropic says the API credit is used up.",
  invalid_key: "Anthropic refused the API key.",
  month_limit: "This month's limit is reached: Anthropic calls are refused.",
};
const usd = (n) => "$" + Number(n || 0).toFixed(2);
let switching = false;

function showBackend(b) {
  if (!b || switching) return;
  document.querySelectorAll("#backend button").forEach((el) => {
    const on = el.dataset.backend === b.backend, key = b.keys[el.dataset.backend];
    el.setAttribute("aria-checked", on);
    el.disabled = !key;
    el.title = key ? b.models[el.dataset.backend] || "" : `No key yet: add ${el.dataset.backend.toUpperCase()}_API_KEY to the delegate's .env and run push-token.ps1`;
  });
  const a = b.anthropic, problem = BACKEND_ERRORS[a.last_error?.kind] || "";
  $("#spend").hidden = !b.keys.anthropic || (b.backend !== "anthropic" && !a.usd);
  $("#spend").textContent = `${usd(a.usd)} of ${usd(a.month_limit)} this month`;
  $("#spend").title = problem || "Estimated from list prices; the Claude Console has the real bill";
  $("#spend").classList.toggle("over", !!problem || a.usd >= 0.9 * a.month_limit);
  $("#spend-detail").innerHTML = `About <b>${usd(a.usd)}</b> of ${usd(a.month_limit)} used in ${esc(a.month)}, at most
    ${usd(a.job_limit)} per task or chat message.${problem ? ` <span class="err">${esc(problem)}</span>` : ""}`;
}

async function loadBackend() {
  try { showBackend(await api("/api/backend")); }
  catch { document.querySelectorAll("#backend button").forEach((el) => (el.disabled = true)); }
}
document.querySelectorAll("#backend button").forEach((el) => (el.onclick = async () => {
  if (el.getAttribute("aria-checked") === "true" || switching) return;
  switching = true;
  document.querySelectorAll("#backend button").forEach((x) => (x.disabled = true));
  let state;
  try {
    state = await api("/api/backend", { name: el.dataset.backend });
    toast(state.message);
  } catch (e) { toast(e.message, true); }
  switching = false;
  if (state) showBackend(state); else loadBackend();
  if ($("#overview").classList.contains("active")) loadStatus();
}));
loadBackend();
setInterval(() => { if (!document.hidden) loadBackend(); }, 15000);

// ------------------------------------------------------------------ overview
function card(title, value, detail, state) {
  return `<div class="card stat ${state || ""}"><div class="label">${esc(title)}</div>
    <div class="value">${value}</div><div class="detail">${detail || ""}</div></div>`;
}

async function loadStatus() {
  let s;
  try {
    s = await api("/api/status");
  } catch (e) {
    $("#status-cards").innerHTML = card("Console", "error", esc(e.message), "bad");
    return;
  }
  const loaded = s.ollama.loaded || [];
  const c = s.container;
  const cards = [
    card("Hermes container", esc(c.state), c.started ? "since " + esc(c.started) : "Start Docker Desktop", c.state === "running" ? "ok" : "bad"),
    card("Local model", esc(s.hermes_model || s.delegate_model),
      s.model_loaded ? `loaded · ${loaded.find((m) => m.name.startsWith(s.delegate_model))?.gb ?? ""} GB · ${loaded.find((m) => m.name.startsWith(s.delegate_model))?.gpu_pct ?? 0}% on GPU`
        : "not loaded (loads on demand)", s.model_loaded ? "ok" : "idle"),
    card("Keep loaded", s.keep_warm ? "on" : "off", s.keep_warm ? "kept in RAM until you unload it" : "unloads 5 min after the last use", s.keep_warm ? "ok" : "idle"),
    card("Ollama", s.ollama.error ? "down" : "v" + esc(s.ollama.version),
      s.ollama.error ? esc(s.ollama.error) : loaded.length ? "loaded: " + loaded.map((m) => esc(m.name)).join(", ") : "nothing loaded",
      s.ollama.error ? "bad" : "ok"),
    card("Windows helper", s.helper ? "running" : "stopped", s.helper ? "guard, keep-warm, icon" : "Start-ScheduledTask hermes-delegate", s.helper ? "ok" : "bad"),
    card("Claude connector", s.funnel.on ? "reachable" : "off", s.funnel.on ? esc(s.funnel.url) : esc(s.funnel.detail || "Tailscale Funnel is off"), s.funnel.on ? "ok" : "idle"),
  ];
  if (s.hermes_model && s.hermes_model !== s.delegate_model)
    cards.push(card("Mismatch", "check", `Hermes uses ${esc(s.hermes_model)} but keep-warm uses ${esc(s.delegate_model)}: re-select the model in the Model tab.`, "bad"));
  if (s.backend && s.backend.backend !== "local")
    cards.splice(1, 0, card("Running on", s.backend.backend === "anthropic" ? "Anthropic" : "Blablador", esc(s.backend.models[s.backend.backend]), "ok"));
  showBackend(s.backend);
  $("#status-cards").innerHTML = cards.join("");
  $("#btn-load").disabled = s.model_loaded && s.keep_warm;
}

async function loadRecent() {
  try {
    const u = await api("/api/usage");
    $("#recent-tasks").innerHTML = taskTable(u.recent.slice(0, 5), false);
  } catch (e) {
    $("#recent-tasks").textContent = e.message;
  }
}

$("#btn-load").onclick = async () => {
  try {
    $("#model-msg").textContent = (await api("/api/model/load", {})).message;
    setTimeout(loadStatus, 2000);
    setTimeout(loadStatus, 25000);
  } catch (e) { toast(e.message, true); }
};
$("#btn-unload").onclick = async () => {
  if (!confirm("Stop everything Hermes is doing?\n\nCancels all delegated tasks, stops the console chat, kills every " +
               "Hermes agent loop, command, browser and terminal session in hermes-box, and unloads every model. " +
               "Work in progress is lost."))
    return;
  const btn = $("#btn-unload"), box = $("#stop-result");
  btn.disabled = true;
  $("#model-msg").textContent = "Stopping everything…";
  try {
    const steps = (await api("/api/stop-everything", {})).steps;
    const failed = steps.some(l => l.startsWith("FAILED"));
    box.className = failed ? "bad-box" : "ok-box";
    box.innerHTML = steps.map(l => `<div>${esc(l)}</div>`).join("");
    box.hidden = false;
    $("#model-msg").textContent = failed ? "Done, with failures (see below)." : "Everything stopped.";
  } catch (e) {
    $("#model-msg").textContent = "";
    toast(e.message, true);
  } finally {
    btn.disabled = false;
    loadStatus();
    loadRecent();
  }
};
loaders.overview = () => { loadStatus(); loadRecent(); };
setInterval(() => { if ($("#overview").classList.contains("active") && !document.hidden) loadStatus(); }, 10000);

// ------------------------------------------------------------------ savings
function taskTable(rows, full) {
  if (!rows.length) return "<p class='muted'>No delegated tasks yet.</p>";
  const head = full ? "<th>When</th><th>Task</th><th>Status</th><th>Time</th><th>Tools</th><th>Claude used</th><th>Claude directly, est.</th>"
    : "<th>When</th><th>Task</th><th>Status</th><th>Time</th>";
  return `<table class="data"><tr>${head}</tr>${rows.map((r) => `<tr>
    <td class="nowrap">${when(r.created)}</td>
    <td title="${esc(r.task)}">${esc(r.task.slice(0, full ? 110 : 90))}${r.error ? `<div class="err">${esc(r.error)}</div>` : ""}</td>
    <td><span class="pill ${esc(r.status)}">${esc(r.status)}</span>${r.backend ? `<div class="muted" title="${esc(r.model || "")}${r.fallback ? " (fell back: " + esc(r.fallback) + ")" : ""}">${esc(r.backend)}${r.fallback ? " ↩" : ""}</div>` : ""}</td>
    <td class="num">${Math.round(r.elapsed_s)} s</td>
    ${full ? `<td class="num">${r.tools}</td><td class="num">${num(r.claude_used)}</td><td class="num">${r.direct_low == null ? "–" : r.direct_low === r.direct_high
      ? "~" + num(r.direct_low) : `${num(r.direct_low)} – ${num(r.direct_high)}`}</td>` : ""}
  </tr>`).join("")}</table>`;
}

async function loadSavings() {
  const days = $("#days").value;
  try {
    const u = await api("/api/usage" + (days ? "?days=" + days : ""));
    const s = u.summary, c = u.claude, ai = c.ai;
    const pct = (v) => (v < 0.1 ? v.toFixed(2) : v < 10 ? v.toFixed(1) : Math.round(v)) + "%";
    const parts = [c.code.weighted && `Claude Code ${num(c.code.weighted)}`, ai.weighted && `claude.ai ${num(ai.weighted)}`]
      .filter(Boolean).join(" + ");
    $("#savings-summary").innerHTML = [
      card("Saved, estimated", `${num(s.saved_low)} – ${num(s.saved_high)}`, "Claude tokens", "ok"),
      card("Share of your Claude usage", c.weighted ? `${pct(c.pct_low)} – ${pct(c.pct_high)}` : "–",
        c.weighted ? `of ${num(c.weighted)} tokens since ${new Date(c.since * 1000).toLocaleDateString()} (${parts})`
          : "no Claude usage found for this period", "ok"),
      card("Claude actually used", num(s.claude_used), `tokens, ${s.counted} task${s.counted === 1 ? "" : "s"} counted`),
      card("Claude doing it directly", `${num(s.direct_low)} – ${num(s.direct_high)}`, "tokens, estimated"),
      card("Tasks", num(s.tasks), [s.tasks - s.counted ? `${s.tasks - s.counted} failed, unfinished or untracked` : "all counted",
        Object.entries(s.by_backend || {}).map(([b, v]) => `${esc(b)} ${num(v.tasks)}`).join(", ")].filter(Boolean).join("; ")),
    ].join("");
    $("#savings-table").innerHTML = taskTable(u.recent, true);
    $("#claude-ai-status").innerHTML = ai.imported
      ? `Included: export with ${num(ai.conversations)} conversation${ai.conversations === 1 ? "" : "s"}, ${esc(ai.first || "?")} to ${esc(ai.last || "?")}
         (imported ${new Date(ai.imported_at * 1000).toLocaleDateString()}). Anything after ${esc(ai.last || "then")} isn't
         counted until you import a newer export.`
      : "Not included yet: only Claude Code is counted.";
  } catch (e) {
    $("#savings-summary").innerHTML = card("Error", "–", esc(e.message), "bad");
  }
}
$("#days").onchange = loadSavings;
$("#claude-ai-file").onchange = async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  $("#claude-ai-status").textContent = `Reading ${file.name} (${(file.size / 1e6).toFixed(1)} MB)…`;
  try {
    const r = await fetch("/api/claude-ai/import", { method: "POST", body: file,
      headers: { "X-Console-Key": KEY, "Content-Type": "application/octet-stream" } });
    const data = await r.json().catch(() => ({ error: r.statusText }));
    if (!r.ok) throw new Error(data.error || r.statusText);
    toast(data.message);
    loadSavings();
  } catch (e) {
    $("#claude-ai-status").textContent = "Import failed: " + e.message;
  }
};
loaders.savings = loadSavings;

// ------------------------------------------------------------------ model
async function loadModels() {
  $("#model-table").innerHTML = "<p class='muted'>Reading models from Ollama…</p>";
  try {
    const ms = await api("/api/models");
    $("#model-table").innerHTML = `<table class="data"><tr><th>Model</th><th>Size</th><th>Params</th><th>Context set / max</th><th>Tools</th><th></th></tr>
      ${ms.map((m) => {
        const why = !m.tools ? "no tool calling" : m.max_ctx && m.max_ctx < 65536 ? "context too small" : "";
        return `<tr class="${m.current ? "current" : ""}">
          <td><b>${esc(m.name)}</b><div class="muted small">${esc(m.family)} ${esc(m.quant)}${m.thinking ? " · thinking" : ""}${m.vision ? " · vision" : ""}</div></td>
          <td class="num">${m.gb} GB</td><td>${esc(m.params)}</td>
          <td class="num">${m.num_ctx ? num(m.num_ctx) : "default"} / ${m.max_ctx ? num(m.max_ctx) : "?"}</td>
          <td>${m.tools ? "yes" : "no"}</td>
          <td>${m.current ? "<span class='pill done'>in use</span>"
            : why ? `<span class='muted small'>${why}</span>`
            : `<button data-model="${esc(m.name)}">Use this</button>`}</td></tr>`;
      }).join("")}</table>`;
    document.querySelectorAll("[data-model]").forEach((b) => (b.onclick = () => switchModel(b.dataset.model, false)));
  } catch (e) {
    $("#model-table").textContent = e.message;
  }
}

async function switchModel(name, force) {
  if (!force && !confirm(`Use ${name} as the local model?\n\nThis restarts the Hermes container and the Windows helper (a few seconds). Chats and settings are kept.`)) return;
  $("#switch-log").innerHTML = `<p class="muted">Switching to ${esc(name)}…</p>`;
  document.querySelectorAll("[data-model]").forEach((b) => (b.disabled = true));
  try {
    const r = await api("/api/model/switch", { name, force });
    $("#switch-log").innerHTML = `<div class="ok-box"><b>Switched.</b><ul>${r.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>`;
    loadModels();
  } catch (e) {
    if (e.message.startsWith("A delegated task is running") && confirm(e.message + "\n\nSwitch anyway?")) return switchModel(name, true);
    $("#switch-log").innerHTML = `<div class="bad-box">${esc(e.message)}</div>`;
    document.querySelectorAll("[data-model]").forEach((b) => (b.disabled = false));
  }
}
loaders.model = loadModels;

// ------------------------------------------------------------------ guide
loaders.guide = async () => {
  try {
    const s = await api("/api/settings");
    const limits = (await api("/api/backend").catch(() => null))?.anthropic;
    if (limits) { $("#set-job-usd").textContent = limits.job_limit; $("#set-month-usd").textContent = limits.month_limit; }
    $("#set-toolsets").textContent = s.toolsets;
    $("#set-budget").textContent = s.run_budget_s;
    $("#set-mem").textContent = s.mem_limit;
    $("#set-cpus").textContent = s.cpus;
    $("#set-dir").textContent = s.delegate_dir;
  } catch (e) { /* the static text still helps */ }
};

// ------------------------------------------------------------------ logs
async function loadLogs() {
  $("#log-text").textContent = "Loading…";
  try {
    const r = await api("/api/logs?which=" + $("#log-which").value + "&lines=300");
    $("#log-text").textContent = r.text || "(empty)";
    $("#log-text").scrollTop = $("#log-text").scrollHeight;
  } catch (e) {
    $("#log-text").textContent = e.message;
  }
}
$("#btn-logs").onclick = loadLogs;
$("#log-which").onchange = loadLogs;
loaders.logs = loadLogs;

// ------------------------------------------------------------------ chat
let chatId = null;
let sending = false;

function md(text) {
  // Small, safe Markdown: escape everything first, then add code, bold, italics, links, lists, headings.
  const blocks = [];
  const inline = [];
  let s = esc(String(text).trim()).replace(/```[^\n]*\n([\s\S]*?)```/g, (_, code) => { blocks.push(code); return `\u0000${blocks.length - 1}\u0000`; });
  s = s.replace(/`([^`\n]+)`/g, (_, code) => { inline.push(code); return `\u0001${inline.length - 1}\u0001`; })
    .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<i>$2</i>")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>')
    .replace(/^#{1,6} (.*)$/gm, "<b class='h'>$1</b>")
    .replace(/^\s*[-*] (.*)$/gm, "<span class='li'>• $1</span>")
    .replace(/\n/g, "<br>")
    .replace(/(<\/span>|<\/b>)<br>(?=<span class='li'>|<b class='h'>)/g, "$1");   // block lines need no extra break
  return s.replace(/\u0001(\d+)\u0001/g, (_, i) => `<code>${inline[i]}</code>`)
    .replace(/\u0000(\d+)\u0000/g, (_, i) => `<pre>${blocks[i]}</pre>`);
}

function toolHtml(t, live) {
  const state = t.done ? (t.seconds ? `${t.seconds} s` : "") : live ? "<span class='running'>running…</span>" : "<span class='err'>not finished</span>";
  return `<details class="step tool"><summary>🔧 <b>${esc(t.name)}</b> <span class="muted">${esc((t.detail || "").split("\n")[0].slice(0, 140))}</span> ${state}</summary>
    ${t.detail && (t.detail.length > 140 || t.detail.includes("\n")) ? `<pre>${esc(t.detail)}</pre>` : ""}${t.output ? `<pre>${esc(t.output)}</pre>` : ""}</details>`;
}

function reasoningHtml(p, open) {
  const words = p.text.trim().split(/\s+/).length;
  return `<details class="step thinking-block" ${open ? "open" : ""}><summary>💭 Thinking <span class="muted">(${words} words)</span></summary>
    <div class="reasoning">${esc(p.text.trim())}</div></details>`;
}

// One Hermes reply = its steps in the order they happened: thinking, narration, tool calls, the answer.
function partsHtml(m, live) {
  const parts = m.parts || [...(m.tools || []).map((t) => ({ kind: "tool", done: true, ...t })), { kind: "text", text: m.text || "" }];
  const last = parts.length - 1;
  return parts.map((p, i) => {
    if (p.kind === "reasoning") return reasoningHtml(p, live && i === last);
    if (p.kind === "tool") return toolHtml(p, live);
    return p.text.trim() ? `<div class="body">${md(p.text)}</div>` : "";
  }).join("");
}

function workingHtml(m) {
  const secs = Math.round((Date.now() - (m.started || Date.now())) / 1000);
  const note = !m.parts.length && secs >= 10
    ? "<div class='muted small'>Reading its ~7K tokens of instructions before it can think. That happens once "
      + "after the model loads (about 25 s on this laptop); later chats reuse them and start in a few seconds.</div>"
    : "";
  return `<div class='thinking'>Hermes is working… ${secs} s</div>${note}`;
}

function messageHtml(m, live) {
  if (m.role === "user") {
    const img = /^data:image\/jpeg;base64,[A-Za-z0-9+/=]+$/.test(m.thumb || "") ? `<img class="attached" src="${m.thumb}" alt="attached image">` : "";
    return `<div class="msg user">${img}${md(m.text)}</div>`;
  }
  const meta = [m.seconds ? `${Math.round(m.seconds)} s` : "", m.tokens?.total ? `${num(m.tokens.total)} tokens (local)` : ""].filter(Boolean).join(" · ");
  return `<div class="msg hermes${live ? " live" : ""}">${partsHtml(m, live)}
    ${live ? workingHtml(m) : ""}
    ${m.error ? `<div class="err">${esc(m.error)}</div>` : ""}${meta ? `<div class="meta">${meta}</div>` : ""}</div>`;
}

async function loadChats() {
  try {
    const chats = await api("/api/chats");
    $("#chats").innerHTML = chats.map((c) => `<div class="chat-item ${c.id === chatId ? "active" : ""}" data-id="${c.id}">
      <span>${esc(c.title || "Untitled")}</span><button class="x" title="Delete" data-del="${c.id}">×</button></div>`).join("")
      || "<p class='muted small'>No chats yet.</p>";
    document.querySelectorAll(".chat-item").forEach((el) => (el.onclick = (ev) => { if (!ev.target.dataset.del) openChat(el.dataset.id); }));
    document.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
      if (!confirm("Delete this chat from the console? (Hermes keeps its own session history.)")) return;
      await api("/api/chats/delete", { id: b.dataset.del });
      if (chatId === b.dataset.del) newChat();
      loadChats();
    }));
  } catch (e) { toast(e.message, true); }
}

async function openChat(id) {
  if (sending) return;
  const c = await api("/api/chats/" + id);
  chatId = id;
  $("#messages").innerHTML = c.messages.map((m) => messageHtml(m, false)).join("");
  $("#messages").scrollTop = $("#messages").scrollHeight;
  loadChats();
}

function newChat() {
  if (sending) return;
  chatId = null;
  $("#messages").innerHTML = $("#messages").dataset.empty;
  loadChats();
  $("#chat-input").focus();
}

async function send(text, image) {
  sending = true;
  $("#btn-send").disabled = true;
  $("#btn-stop").hidden = false;
  $(".empty", $("#messages"))?.remove();
  $("#messages").insertAdjacentHTML("beforeend", messageHtml({ role: "user", text: text || (image ? "What's in this image?" : ""), thumb: image?.thumb }));
  const reply = { role: "hermes", text: "", parts: [], started: Date.now() };
  $("#messages").insertAdjacentHTML("beforeend", messageHtml(reply, true));
  let live = $("#messages .live");
  const scroll = () => ($("#messages").scrollTop = $("#messages").scrollHeight);
  let queued = false;
  const redraw = () => {   // at most once per frame; keeps steps the user opened or closed as they were
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      if (!live) return;   // the reply finished meanwhile
      const stick = $("#messages").scrollHeight - $("#messages").scrollTop - $("#messages").clientHeight < 80;
      const opened = [...live.querySelectorAll("details")].map((d) => d.open);
      // Thinking boxes scroll on their own: follow the stream unless the user scrolled up inside one.
      const boxes = [...live.querySelectorAll(".reasoning")].map((b) => ({ top: b.scrollTop, follow: b.scrollHeight - b.scrollTop - b.clientHeight < 30 }));
      const fresh = document.createElement("div");
      fresh.innerHTML = messageHtml(reply, true);
      const node = fresh.firstElementChild;
      node.querySelectorAll("details").forEach((d, i) => { if (i < opened.length) d.open = opened[i]; });
      live.replaceWith(node);
      live = node;
      node.querySelectorAll(".reasoning").forEach((b, i) => {
        const was = boxes[i];
        b.scrollTop = !was || was.follow ? b.scrollHeight : was.top;
      });
      if (stick) scroll();
    });
  };
  const add = (kind, text) => {
    const last = reply.parts.at(-1);
    if (last && last.kind === kind) last.text += text;
    else reply.parts.push({ kind, text });
  };
  scroll();
  const ticker = setInterval(redraw, 1000);   // keeps the elapsed time moving while nothing streams
  try {
    const r = await fetch("/api/chat", {
      method: "POST", headers: { "X-Console-Key": KEY, "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, message: text, image }),
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i);
        buf = buf.slice(i + 2);
        if (!chunk.startsWith("data: ")) continue;
        const ev = JSON.parse(chunk.slice(6));
        if (ev.type === "chat") { chatId = ev.id; loadChats(); continue; }
        if (ev.type === "text") { reply.text += ev.text; add("text", ev.text); }
        else if (ev.type === "reasoning") add("reasoning", ev.text);
        else if (ev.type === "tool") reply.parts.push({ kind: "tool", name: ev.name, detail: ev.detail, output: "", done: false });
        else if (ev.type === "tool_result") {
          const t = [...reply.parts].reverse().find((p) => p.kind === "tool" && !p.done);
          if (t) Object.assign(t, { output: ev.output, done: true, seconds: ev.seconds });
        } else if (ev.type === "done") {
          Object.assign(reply, { error: ev.error, tokens: ev.tokens, seconds: ev.seconds });
          if (ev.text) {   // the complete final answer (streamed deltas lose some line breaks)
            const last = reply.parts.at(-1);
            if (last && last.kind === "text") last.text = ev.text;
            else reply.parts.push({ kind: "text", text: ev.text });
          }
          live.outerHTML = messageHtml(reply, false);
          live = null;
          continue;
        }
        redraw();
      }
    }
    if (live) live.outerHTML = messageHtml({ ...reply, error: reply.error || "the connection ended early" }, false);
  } catch (e) {
    if (live) live.outerHTML = messageHtml({ ...reply, error: e.message }, false);
  } finally {
    clearInterval(ticker);
    sending = false;
    $("#btn-send").disabled = false;
    $("#btn-stop").hidden = true;
    scroll();
  }
}

$("#messages").dataset.empty = $("#messages").innerHTML;
$("#btn-new-chat").onclick = newChat;
if (!["127.0.0.1", "localhost"].includes(location.hostname)) {   // another device: the window would open on the laptop
  $("#btn-terminal").hidden = true;
  $("#btn-terminal").nextElementSibling.textContent = "Open in terminal works on the laptop itself.";
}
$("#btn-terminal").onclick = async () => {
  try { toast((await api("/api/terminal", { chat_id: chatId })).message); } catch (e) { toast(e.message, true); }
};
$("#btn-stop").onclick = () => api("/api/chat/stop", {}).catch((e) => toast(e.message, true));
$("#chat-form").onsubmit = (ev) => {
  ev.preventDefault();
  const text = $("#chat-input").value.trim();
  if ((!text && !attached) || sending) return;
  $("#chat-input").value = "";
  const image = attached;
  setAttachment(null);
  send(text, image);
};

// Image attachments: shrunk in the page (a phone photo would cost thousands of tokens on a mostly-CPU model),
// sent as JPEG with a small thumbnail that the chat keeps for display.
let attached = null;
function setAttachment(a) {
  attached = a;
  $("#attach-preview").hidden = !a;
  $("#attach-preview").innerHTML = a ? `<img src="${a.thumb}" alt=""><span>${esc(a.label)}</span><button type="button" class="x" title="Remove">×</button>` : "";
  if (a) $("#attach-preview .x").onclick = () => setAttachment(null);
}
function shrink(img, max, quality) {
  const k = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
  const c = document.createElement("canvas");
  c.width = Math.round(img.naturalWidth * k); c.height = Math.round(img.naturalHeight * k);
  const g = c.getContext("2d");
  g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height);   // transparent PNGs: white, not black
  g.drawImage(img, 0, 0, c.width, c.height);
  return { url: c.toDataURL("image/jpeg", quality), w: c.width, h: c.height };
}
async function attachFile(file) {
  if (!file || !/^image\/(png|jpeg|webp|gif|bmp)$/.test(file.type)) return toast("Attach a PNG, JPEG or WebP image.", true);
  const src = URL.createObjectURL(file);
  try {
    const img = new Image();
    await new Promise((ok, fail) => { img.onload = ok; img.onerror = () => fail(new Error("couldn't read that image")); img.src = src; });
    const full = shrink(img, 1280, 0.9), thumb = shrink(img, 320, 0.75);
    setAttachment({ type: "image/jpeg", data: full.url.split(",")[1], thumb: thumb.url,
                    label: `${file.name || "pasted image"} · ${full.w}×${full.h}` });
    $("#chat-input").focus();
  } catch (e) { toast(e.message, true); } finally { URL.revokeObjectURL(src); }
}
$("#btn-attach").onclick = () => $("#attach-file").click();
$("#attach-file").onchange = (ev) => { attachFile(ev.target.files[0]); ev.target.value = ""; };
$("#chat-input").addEventListener("paste", (ev) => {
  const item = [...(ev.clipboardData?.items || [])].find((i) => i.type.startsWith("image/"));
  if (item) { ev.preventDefault(); attachFile(item.getAsFile()); }
});
const chatMain = $("#chat-form").closest(".chat-main");
chatMain.addEventListener("dragover", (ev) => { if ([...ev.dataTransfer.types].includes("Files")) { ev.preventDefault(); chatMain.classList.add("dragging"); } });
chatMain.addEventListener("dragleave", (ev) => { if (!chatMain.contains(ev.relatedTarget)) chatMain.classList.remove("dragging"); });
chatMain.addEventListener("drop", (ev) => {
  chatMain.classList.remove("dragging");
  const file = [...(ev.dataTransfer?.files || [])].find((f) => f.type.startsWith("image/"));
  if (file) { ev.preventDefault(); attachFile(file); }
});
$("#chat-input").onkeydown = (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("#chat-form").requestSubmit(); }
};
loaders.chat = loadChats;

// ------------------------------------------------------------------ hermes (the Webapp, framed)
loaders.hermes = async () => {
  const frame = $("#hermes-frame");
  if (frame.src) return;   // loaded once; the Webapp keeps its own state
  const up = await fetch("/hermes/api/status").then((r) => r.ok).catch(() => false);
  $("#hermes-down").hidden = up;
  frame.hidden = !up;
  if (up) frame.src = "/hermes/";
};

const tabFromHash = () => (document.getElementById(location.hash.slice(1))?.classList.contains("tab") ? location.hash.slice(1) : "overview");
window.addEventListener("hashchange", () => { if (!$("#" + tabFromHash()).classList.contains("active")) show(tabFromHash()); });
show(tabFromHash());
