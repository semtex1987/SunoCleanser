"use strict";

const $ = (id) => document.getElementById(id);
const STAGES = ["load", "analyze", "render", "write"];
const METER_FULL_DB = 12; // depth of the meter
const HEADERS = { "X-SunoCleanser": "1" };

let boot = null;
let lang = "en";
let preset = "original";
let params = {};
let jobs = [];
let uploads = []; // {key, name, title, status: uploading|checking|ready|error, pct, error, id, xhr}
let nextKey = 1;
const controls = {};
const jobNodes = new Map(); // id -> {node, signature}
const lastStatus = new Map();

// --- helpers ---------------------------------------------------------------
function t(key, vars = {}) {
  const text = boot.strings[lang][key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) => vars[name] ?? "");
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

async function api(method, url, body) {
  const response = await fetch(url, {
    method,
    headers: body === undefined ? HEADERS : { ...HEADERS, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = (response.headers.get("content-type") || "").includes("json") ? await response.json() : null;
  if (!response.ok) {
    const error = new Error(data?.error || response.statusText || String(response.status));
    error.data = data || {};
    throw error;
  }
  return data;
}

function showMessage(text) {
  $("message").textContent = text;
}

async function attempt(action) {
  showMessage("");
  try {
    return await action();
  } catch (error) {
    showMessage(t("request_failed", { error: error.message }));
    return undefined;
  }
}

function ask(text, { input = false, ok = t("ok") } = {}) {
  const dialog = $("dialog");
  $("dialog-text").textContent = text;
  $("dialog-input").hidden = !input;
  $("dialog-input").required = input;
  $("dialog-input").value = "";
  $("dialog-ok").textContent = ok;
  dialog.returnValue = "cancel";
  dialog.showModal();
  if (!input) $("dialog-ok").focus();
  else $("dialog-input").focus();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      if (dialog.returnValue !== "ok") resolve(null);
      else resolve(input ? $("dialog-input").value.trim() : true);
    }, { once: true });
  });
}

// --- presets and parameters ------------------------------------------------
const presetParams = (name) => boot.presets.find((p) => p.name === name)?.params;

function presetLabel(name) {
  const known = boot.presets.find((p) => p.name === name);
  if (known && !known.builtin) return `★ ${name}`;
  return boot.strings[lang][`preset.${name}`] ?? name;
}

function isModified() {
  const base = presetParams(preset);
  return Object.keys(base).some((key) => base[key] !== params[key]);
}

let saveTimer = 0;
function persist() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    api("PUT", "/api/settings", { language: lang, preset, params, show_advanced: $("advanced").checked }).catch(() => {});
  }, 400);
}

function paramsChanged() {
  $("modified").hidden = !isModified();
  persist();
}

function renderPresets() {
  $("preset").replaceChildren(...boot.presets.map((p) => new Option(presetLabel(p.name), p.name)));
  $("preset").value = preset;
  $("delete").hidden = boot.presets.find((p) => p.name === preset).builtin;
  $("modified").hidden = !isModified();
}

function applyParams(next) {
  params = { ...next };
  for (const control of Object.values(controls)) control.sync();
  $("modified").hidden = !isModified();
}

function buildControl(spec) {
  const id = `p-${spec.name}`;
  const scale = spec.percent ? 100 : 1;
  const step = spec.step * scale;
  const decimals = step < 1 ? Math.max(0, -Math.floor(Math.log10(step) + 1e-9)) : 0;
  const show = (value) => (value * scale).toFixed(decimals);
  const snap = (value) => {
    const snapped = Number((Math.round(value / spec.step) * spec.step).toFixed(6));
    return Math.min(Math.max(snapped, spec.min), spec.max);
  };

  const name = el("label", { htmlFor: id });
  const tip = el("p", { className: "tip", id: `${id}-tip`, hidden: true });
  const help = el("button", {
    type: "button",
    className: "help",
    textContent: "?",
    "aria-expanded": "false",
    "aria-controls": tip.id,
    onclick() {
      tip.hidden = !tip.hidden;
      help.setAttribute("aria-expanded", String(!tip.hidden));
    },
  });
  const row = el("div", { className: "param-row" }, el("div", { className: "param-name" }, name, help));
  const control = {
    relabel() {
      name.textContent = t(`p.${spec.name}`);
      tip.textContent = t(`tip.${spec.name}`);
      help.setAttribute("aria-label", t("help_for", { name: name.textContent }));
      if (control.range) control.range.setAttribute("aria-label", name.textContent);
      if (control.switchText) control.switchText.textContent = t("enabled");
    },
  };

  if (spec.choices) {
    const select = el("select", { id }, ...spec.choices.map((c) => new Option(String(c), String(c))));
    select.addEventListener("change", () => {
      params[spec.name] = spec.choices.find((c) => String(c) === select.value);
      paramsChanged();
    });
    control.sync = () => { select.value = String(params[spec.name]); };
    row.append(select);
  } else {
    const limits = { min: spec.min * scale, max: spec.max * scale, step };
    const range = el("input", { type: "range", ...limits });
    const number = el("input", { type: "number", id, inputMode: "decimal", ...limits });
    const set = (value) => {
      params[spec.name] = value;
      range.value = value * scale;
      number.value = show(value);
      paramsChanged();
    };
    range.addEventListener("input", () => set(snap(Number(range.value) / scale)));
    number.addEventListener("change", () => {
      const value = number.valueAsNumber;
      set(snap((Number.isFinite(value) ? value : Number(range.value)) / scale));
    });
    control.range = range;
    row.append(range, el("div", { className: "value" }, number, spec.unit));

    let toggle = null;
    if (spec.default_on !== null) {
      toggle = el("input", { type: "checkbox" });
      control.switchText = el("span");
      toggle.addEventListener("change", () => {
        range.disabled = number.disabled = !toggle.checked;
        params[spec.name] = toggle.checked ? snap(Number(range.value)) : 0;
        paramsChanged();
      });
      row.append(el("label", { className: "check switch" }, toggle, control.switchText));
    }
    control.sync = () => {
      let value = params[spec.name];
      if (toggle) {
        toggle.checked = value > 0;
        range.disabled = number.disabled = !toggle.checked;
        value = value || spec.default_on;
      }
      range.value = value * scale;
      number.value = show(value);
    };
  }
  controls[spec.name] = control;
  return el("div", { className: "param" }, row, tip);
}

// --- uploads ---------------------------------------------------------------
function uploadText(item) {
  if (item.status === "uploading") return t("uploading", { pct: item.pct });
  if (item.status === "checking") return t("checking");
  if (item.status === "error") {
    const mb = boot.max_upload_mb;
    return `${item.name}: ${item.errorKey ? t(item.errorKey, { mb }) : item.error}`;
  }
  return item.name;
}

function refreshUpload(item) {
  item.statusNode.textContent = uploadText(item);
  item.statusNode.classList.toggle("error", item.status === "error");
  refreshProcess();
}

function refreshProcess() {
  const count = uploads.filter((u) => u.status !== "error").length;
  $("process").textContent = count > 1 ? t("process_n", { n: count }) : t("process");
}

function relabelUpload(item) {
  item.titleInput.setAttribute("aria-label", t("title_for", { name: item.name }));
  item.removeButton.setAttribute("aria-label", t("remove_file", { name: item.name }));
  refreshUpload(item);
}

function addFiles(files) {
  showMessage("");
  for (const file of files) {
    const item = { key: nextKey++, name: file.name, status: "uploading", pct: 0 };
    item.titleInput = el("input", { type: "text", value: file.name.replace(/\.[^.]+$/, ""), autocomplete: "off" });
    item.statusNode = el("span", { className: "status" });
    item.removeButton = el("button", { type: "button", className: "quiet", textContent: "✕", onclick: () => removeUpload(item) });
    item.node = el("li", {}, item.titleInput, item.removeButton, item.statusNode);
    uploads.push(item);
    $("files").append(item.node);
    if (file.size > boot.max_upload_mb * 1024 * 1024) Object.assign(item, { status: "error", errorKey: "upload_too_big" });
    else item.file = file;
    relabelUpload(item);
  }
  pumpUploads();
}

// One at a time: browsers allow few connections per server, and status polling needs one.
function pumpUploads() {
  if (uploads.some((u) => u.xhr)) return;
  const item = uploads.find((u) => u.file);
  if (item) startUpload(item);
}

function startUpload(item) {
  const xhr = new XMLHttpRequest();
  item.xhr = xhr;
  const settle = (changes) => {
    delete item.xhr;
    delete item.file;
    Object.assign(item, changes);
    refreshUpload(item);
    pumpUploads();
  };
  xhr.open("POST", `/api/uploads?name=${encodeURIComponent(item.name)}`);
  xhr.setRequestHeader("X-SunoCleanser", "1");
  xhr.setRequestHeader("Content-Type", "application/octet-stream");
  xhr.responseType = "json";
  xhr.upload.onprogress = (event) => {
    if (!event.lengthComputable) return;
    item.pct = Math.floor((event.loaded / event.total) * 100);
    if (event.loaded === event.total) item.status = "checking";
    refreshUpload(item);
  };
  xhr.onload = () => {
    if (xhr.status === 201) settle({ status: "ready", id: xhr.response.id });
    else if (xhr.status === 413) settle({ status: "error", errorKey: "upload_too_big" });
    else settle({ status: "error", error: xhr.response?.error || xhr.statusText, errorKey: xhr.response?.error ? "" : "upload_failed" });
  };
  xhr.onerror = () => settle({ status: "error", errorKey: "upload_failed" });
  xhr.send(item.file);
}

function removeUpload(item) {
  uploads = uploads.filter((u) => u !== item);
  item.node.remove();
  if (item.xhr) item.xhr.abort();
  if (item.id) api("DELETE", `/api/uploads/${item.id}`).catch(() => {});
  refreshProcess();
  pumpUploads();
  $("browse").focus();
}

async function processFiles(event) {
  event.preventDefault();
  const ready = uploads.filter((u) => u.status === "ready");
  if (uploads.some((u) => u.status === "uploading" || u.status === "checking")) return showMessage(t("wait_uploads"));
  if (!ready.length) return showMessage(t("need_files"));
  showMessage("");
  $("process").disabled = true;
  try {
    // The server names results in the saved language, so save it before asking.
    await api("PUT", "/api/settings", { language: lang });
    await api("POST", "/api/jobs", {
      items: ready.map((u) => ({ upload_id: u.id, title: u.titleInput.value })),
      params,
      preset,
      tag: $("tag").checked,
    });
    await refreshJobs();
  } catch (error) {
    const missing = ready.find((u) => u.id === error.data?.upload_id);
    if (error.data?.error_code === "upload_missing" && missing) {
      Object.assign(missing, { status: "error", errorKey: "upload_missing" });
      refreshUpload(missing);
    } else {
      showMessage(t("request_failed", { error: error.message }));
    }
  } finally {
    $("process").disabled = false;
  }
}

// --- results ---------------------------------------------------------------
const isActive = (job) => job.status === "queued" || job.status === "running";

function meter(removal) {
  const bands = Object.entries(removal).map(([label, db]) => {
    const bar = el("div", { className: "bar" });
    bar.style.height = `${Math.min(-db / METER_FULL_DB, 1) * 100}%`;
    if (db === 0) bar.style.visibility = "hidden";
    return el("div", { className: "band" },
      el("span", { className: "hz", textContent: label }),
      el("div", { className: "well" }, bar),
      el("span", { textContent: db.toFixed(2) }));
  });
  return el("div", {}, el("p", { className: "meter-title", textContent: t("removed_header") }), el("div", { className: "meter" }, ...bands));
}

function jobStatus(job) {
  if (job.status === "queued") return t("queued");
  if (job.status === "running") return job.stage ? t(`stage_${job.stage}`) : t("starting");
  return t(job.status);
}

function renderJob(job) {
  const url = (kind) => `/api/jobs/${job.id}/files/${kind}`;
  const label = presetLabel(job.preset) + (job.modified ? ` ${t("modified")}` : "");
  const node = el("li", { className: "job" },
    el("div", {},
      el("div", { className: "job-head" },
        el("h3", { textContent: job.title }),
        job.status === "done" ? "" : el("span", { className: "meta", textContent: jobStatus(job) })),
      el("p", { className: "meta", textContent: `${job.input}, ${label}` })));

  if (job.status === "running") {
    node.append(el("progress", { max: STAGES.length, value: STAGES.indexOf(job.stage) + 0.5, "aria-label": job.title }));
  }
  if (job.status === "failed") {
    const text = job.error_code ? t(job.error_code === "upload_missing" ? "upload_missing" : `err_${job.error_code}`) : job.error;
    node.append(el("p", { className: "job-error", textContent: text }));
  }
  if (job.band_removal_db) node.append(meter(job.band_removal_db));
  if (job.clip_warning) node.append(el("p", { className: "modified", textContent: t("clip_warning") }));

  const actions = el("div", { className: "actions" });
  if (job.files.clean) {
    const player = (kind) => el("div", {}, t(kind), el("audio", {
      controls: true, preload: "none", src: url(kind), "aria-label": `${t(kind)}: ${job.title}`,
    }));
    node.append(el("div", { className: "listen" }, player("clean"), player("noise")));
    for (const kind of ["clean", "noise", "report"]) {
      actions.append(el("a", { href: `${url(kind)}?download`, download: "", textContent: t(`download_${kind}`) }));
    }
  }
  const active = isActive(job);
  actions.append(el("button", {
    type: "button",
    className: "quiet",
    textContent: active ? t("cancel") : t("delete_result"),
    "aria-label": active ? `${t("cancel")}: ${job.title}` : t("delete_result_for", { name: job.title }),
    async onclick() {
      if (active) {
        await attempt(() => api("POST", `/api/jobs/${job.id}/cancel`));
      } else {
        if (job.files.clean && !(await ask(t("delete_confirm", { name: job.title }), { ok: t("delete_result") }))) return;
        await attempt(() => api("DELETE", `/api/jobs/${job.id}`));
      }
      await refreshJobs();
    },
  }));
  node.append(actions);
  return node;
}

// Only changed entries are rebuilt, so a playing track is not interrupted.
function renderJobs() {
  const list = $("jobs");
  const present = new Set(jobs.map((j) => j.id));
  for (const [id, entry] of jobNodes) {
    if (!present.has(id)) { entry.node.remove(); jobNodes.delete(id); }
  }
  jobs.forEach((job, index) => {
    const signature = lang + JSON.stringify(job);
    let entry = jobNodes.get(job.id);
    if (!entry || entry.signature !== signature) {
      const node = renderJob(job);
      if (entry) entry.node.replaceWith(node);
      entry = { node, signature };
      jobNodes.set(job.id, entry);
    }
    if (list.children[index] !== entry.node) list.insertBefore(entry.node, list.children[index] ?? null);
  });
  $("empty").hidden = jobs.length > 0;
  $("download-all").hidden = !jobs.some((j) => j.files.clean);
}

function announceFinished() {
  for (const job of jobs) {
    const before = lastStatus.get(job.id);
    if ((before === "queued" || before === "running") && (job.status === "done" || job.status === "failed")) {
      $("announce").textContent = t(`announce_${job.status}`, { name: job.title });
    }
    lastStatus.set(job.id, job.status);
  }
}

let pollTimer = 0;
let pollSerial = 0;
async function refreshJobs() {
  clearTimeout(pollTimer);
  const serial = ++pollSerial;
  try {
    const latest = await api("GET", "/api/jobs");
    if (serial !== pollSerial) return;
    jobs = latest;
    $("offline").hidden = true;
    renderJobs();
    announceFinished();
  } catch {
    if (serial !== pollSerial) return;
    $("offline").hidden = false;
  }
  pollTimer = setTimeout(refreshJobs, jobs.some(isActive) ? 1000 : 10000);
}

// --- language and start-up -------------------------------------------------
function applyLanguage() {
  document.documentElement.lang = lang;
  for (const node of document.querySelectorAll("[data-t]")) node.textContent = t(node.dataset.t);
  for (const node of document.querySelectorAll("[data-aria]")) node.setAttribute("aria-label", t(node.dataset.aria));
  for (const button of document.querySelectorAll("[data-lang]")) {
    button.setAttribute("aria-pressed", String(button.dataset.lang === lang));
  }
  $("drop-hint").textContent = t("drop_hint", { mb: boot.max_upload_mb });
  for (const control of Object.values(controls)) control.relabel();
  uploads.forEach(relabelUpload);
  refreshProcess();
  renderPresets();
  renderJobs();
}

async function savePreset() {
  const name = await ask(t("preset_name_prompt"), { input: true });
  if (!name) return;
  const existing = boot.presets.find((p) => p.name === name && !p.builtin);
  if (existing && !(await ask(t("preset_overwrite", { name })))) return;
  const data = await attempt(() => api("POST", "/api/presets", { name, params }));
  if (!data) return;
  boot.presets = data.presets;
  preset = name;
  applyParams(presetParams(name));
  renderPresets();
}

async function deletePreset() {
  if (!(await ask(t("preset_delete_confirm", { name: preset }), { ok: t("delete_preset") }))) return;
  const data = await attempt(() => api("DELETE", `/api/presets?name=${encodeURIComponent(preset)}`));
  if (!data) return;
  boot.presets = data.presets;
  selectPreset("original");
  renderPresets();
}

function selectPreset(name) {
  preset = name;
  applyParams(presetParams(name));
  renderPresets();
  persist();
}

function wire() {
  for (const button of document.querySelectorAll("[data-lang]")) {
    button.addEventListener("click", () => { lang = button.dataset.lang; applyLanguage(); persist(); });
  }
  $("browse").addEventListener("click", () => $("picker").click());
  $("picker").addEventListener("change", (event) => { addFiles([...event.target.files]); event.target.value = ""; });
  $("preset").addEventListener("change", (event) => selectPreset(event.target.value));
  $("reset").addEventListener("click", () => selectPreset(preset));
  $("save").addEventListener("click", savePreset);
  $("delete").addEventListener("click", deletePreset);
  $("advanced").addEventListener("change", (event) => { $("advanced-params").hidden = !event.target.checked; persist(); });
  $("dialog-cancel").addEventListener("click", () => $("dialog").close("cancel"));
  $("setup").addEventListener("submit", processFiles);

  // Files may be dropped anywhere; a near miss must not make the browser open the file.
  const hasFiles = (event) => event.dataTransfer?.types.includes("Files");
  addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    document.body.classList.add("dragging");
  });
  addEventListener("dragleave", (event) => { if (!event.relatedTarget) document.body.classList.remove("dragging"); });
  addEventListener("drop", (event) => {
    document.body.classList.remove("dragging");
    if (!hasFiles(event)) return;
    event.preventDefault();
    addFiles([...event.dataTransfer.files]);
  });
  addEventListener("beforeunload", (event) => { if (uploads.some((u) => u.xhr)) event.preventDefault(); });
}

async function start() {
  try {
    boot = await api("GET", "/api/bootstrap");
  } catch {
    $("offline").textContent = "Can’t reach the server. Retrying…";
    $("offline").hidden = false;
    setTimeout(start, 3000);
    return;
  }
  $("offline").hidden = true;
  lang = boot.language;
  preset = boot.preset;
  for (const spec of boot.specs) $(spec.advanced ? "advanced-params" : "basic").append(buildControl(spec));
  $("advanced").checked = boot.show_advanced;
  $("advanced-params").hidden = !boot.show_advanced;
  applyParams(boot.params);
  applyLanguage();
  wire();
  $("main").hidden = false;
  refreshJobs();
}

start();
