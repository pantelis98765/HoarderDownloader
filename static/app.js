const form = document.getElementById("job-form");
const urlInput = document.getElementById("url");
const nameInput = document.getElementById("name");
const flatInput = document.getElementById("flat");
const maxConcurrentInput = document.getElementById("max-concurrent");
const clearBtn = document.getElementById("clear-completed");
const submitBtn = document.getElementById("submit-btn");

let whisparrEnabled = false;
const list = document.getElementById("jobs-list");
const empty = document.getElementById("empty");
const countEl = document.getElementById("job-count");
const tpl = document.getElementById("job-template");

const STATUS_LABEL = {
  queued: "Queued",
  extracting: "Resolving stream…",
  downloading: "Downloading",
  processing: "Processing",
  completed: "Completed",
  error: "Failed",
};

const fmtBytes = (n) => {
  if (!n) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(n) / Math.log(1024));
  return (n / Math.pow(1024, i)).toFixed(i ? 1 : 0) + " " + u[i];
};
const fmtEta = (s) => {
  if (!s || s <= 0) return "";
  const m = Math.floor(s / 60), sec = s % 60;
  return m ? `${m}m ${sec}s` : `${sec}s`;
};

async function api(path, opts) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = urlInput.value.trim();
  const name = nameInput.value.trim();
  const flat = flatInput.checked;
  if (!url) return;
  submitBtn.disabled = true;
  try {
    await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, name, flat }),
    });
    urlInput.value = "";
    nameInput.value = "";
    await refresh();
  } catch (err) {
    alert("Could not start download: " + err.message);
  } finally {
    submitBtn.disabled = false;
  }
});

list.addEventListener("click", async (e) => {
  const card = e.target.closest(".job");
  if (!card) return;
  const id = card.dataset.id;
  if (e.target.classList.contains("btn-del")) {
    card.style.opacity = ".4";
    try { await api(`/api/jobs/${id}`, { method: "DELETE" }); } catch (_) {}
    await refresh();
  } else if (e.target.classList.contains("btn-log")) {
    const log = card.querySelector(".job-log");
    log.style.display = log.style.display === "none" ? "block" : "none";
  } else if (e.target.classList.contains("btn-rename")) {
    enterRename(card);
  } else if (e.target.classList.contains("btn-import")) {
    const btn = e.target;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Sending…";
    try {
      const r = await api(`/api/jobs/${id}/import`, { method: "POST" });
      if (!r.ok) alert("Whisparr: " + r.message);
    } catch (err) {
      alert("Import failed: " + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
      await refresh();
    }
  }
});

function enterRename(card) {
  if (card.dataset.editing === "1") return;
  card.dataset.editing = "1";
  const filename = card.dataset.filename || "";
  const dot = filename.lastIndexOf(".");
  const base = dot > 0 ? filename.slice(0, dot) : filename;
  const ext = dot > 0 ? filename.slice(dot) : "";
  const titleEl = card.querySelector(".job-title");
  titleEl.innerHTML = `
    <div class="rename-row">
      <input class="rename-input" type="text" spellcheck="false" />
      <span class="rename-ext"></span>
      <button class="rename-save" type="button">Save</button>
      <button class="rename-cancel" type="button">Cancel</button>
    </div>`;
  const input = titleEl.querySelector(".rename-input");
  titleEl.querySelector(".rename-ext").textContent = ext;
  input.value = base;
  input.focus();
  input.select();

  const finish = () => { card.dataset.editing = ""; refresh(); };
  const save = async () => {
    const name = input.value.trim();
    if (!name) { input.focus(); return; }
    try {
      await api(`/api/jobs/${card.dataset.id}/rename`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
    } catch (err) {
      alert("Rename failed: " + err.message);
    }
    finish();
  };

  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); save(); }
    else if (ev.key === "Escape") { ev.preventDefault(); finish(); }
  });
  titleEl.querySelector(".rename-save").addEventListener("click", save);
  titleEl.querySelector(".rename-cancel").addEventListener("click", finish);
}

function renderJob(job) {
  let card = list.querySelector(`[data-id="${job.id}"]`);
  if (!card) {
    card = tpl.content.firstElementChild.cloneNode(true);
    card.dataset.id = job.id;
    list.prepend(card);
  }
  // Don't clobber the title while the user is editing the filename.
  card.dataset.filename = job.filename || "";
  if (card.dataset.editing === "1") return;

  card.className = "job s-" + job.status;

  const displayName = job.filename || job.title || job.url;
  card.querySelector(".job-title").textContent = displayName;
  card.querySelector(".job-title").title = displayName;

  const meta = card.querySelector(".job-meta");
  const host = job.host ? `<span class="chip host">${job.host}</span>` : "";
  const matched = job.matched ? `<span class="chip matched">StashDB ✓</span>` : "";
  const imported = job.imported ? `<span class="chip whisparr">→ Whisparr</span>` : "";
  meta.innerHTML = `<span class="chip">${STATUS_LABEL[job.status] || job.status}</span>${host}${matched}${imported}`;

  const bar = card.querySelector(".progress-bar");
  if (["downloading", "processing", "completed"].includes(job.status)) {
    bar.style.width = (job.percent || 0) + "%";
  }

  const sub = card.querySelector(".job-sub");
  if (job.status === "downloading") {
    const parts = [`<b>${(job.percent || 0).toFixed(1)}%</b>`];
    if (job.total) parts.push(`${fmtBytes(job.downloaded)} / ${fmtBytes(job.total)}`);
    if (job.speed) parts.push(`${fmtBytes(job.speed)}/s`);
    const eta = fmtEta(job.eta);
    if (eta) parts.push(`ETA ${eta}`);
    sub.innerHTML = parts.join("<span>·</span>");
  } else if (job.status === "error") {
    sub.innerHTML = `<span style="color:var(--red)">${job.error || "Failed"}</span>`;
  } else if (job.status === "completed") {
    sub.innerHTML = `<b>${job.filename || "Done"}</b>`;
  } else {
    sub.innerHTML = "";
  }

  const dl = card.querySelector(".btn-download");
  const rn = card.querySelector(".btn-rename");
  const im = card.querySelector(".btn-import");
  if (job.status === "completed") {
    dl.style.display = "inline-block";
    dl.href = `/api/download/${job.id}`;
    rn.style.display = "inline-block";
    im.style.display = whisparrEnabled ? "inline-block" : "none";
  } else {
    dl.style.display = "none";
    rn.style.display = "none";
    im.style.display = "none";
  }

  const logEl = card.querySelector(".job-log");
  logEl.textContent = (job.log || []).join("\n");
}

async function refresh() {
  let jobs;
  try { jobs = await api("/api/jobs"); } catch (_) { return; }
  const ids = new Set(jobs.map((j) => j.id));
  list.querySelectorAll(".job").forEach((c) => {
    if (!ids.has(c.dataset.id)) c.remove();
  });
  jobs.forEach(renderJob);
  countEl.textContent = jobs.length;
  empty.style.display = jobs.length ? "none" : "block";
  const hasCompleted = jobs.some((j) => j.status === "completed");
  clearBtn.style.display = hasCompleted ? "inline-block" : "none";
}

// ---- Whisparr settings panel ----
const settingsToggle = document.getElementById("settings-toggle");
const settingsBody = document.getElementById("settings-body");
const whisparrBadge = document.getElementById("whisparr-badge");
const wEnabled = document.getElementById("w-enabled");
const wUrl = document.getElementById("w-url");
const wKey = document.getElementById("w-key");
const wPath = document.getElementById("w-path");
const wMode = document.getElementById("w-mode");
const wTest = document.getElementById("w-test");
const wSave = document.getElementById("w-save");
const wStatus = document.getElementById("w-status");

settingsToggle.addEventListener("click", () => {
  const open = settingsBody.hasAttribute("hidden");
  if (open) settingsBody.removeAttribute("hidden");
  else settingsBody.setAttribute("hidden", "");
  settingsToggle.setAttribute("aria-expanded", String(open));
  settingsToggle.classList.toggle("open", open);
});

function setBadge(enabled) {
  whisparrEnabled = !!enabled;
  whisparrBadge.textContent = enabled ? "on" : "off";
  whisparrBadge.className = "badge " + (enabled ? "badge-on" : "badge-off");
}

clearBtn.addEventListener("click", async () => {
  if (!confirm("Remove all completed downloads from the list and delete their files from this app?")) return;
  try {
    await api("/api/jobs/clear-completed", { method: "POST" });
  } catch (e) {
    alert("Could not clear: " + e.message);
  }
  await refresh();
});

function setStatus(msg, ok) {
  wStatus.textContent = msg || "";
  wStatus.className = "w-status" + (msg ? (ok ? " ok" : " err") : "");
}

wTest.addEventListener("click", async () => {
  setStatus("Testing…", true);
  try {
    const r = await api("/api/whisparr/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: wUrl.value.trim(), api_key: wKey.value.trim() }),
    });
    setStatus(r.message, r.ok);
  } catch (e) {
    setStatus(e.message, false);
  }
});

wSave.addEventListener("click", async () => {
  setStatus("Saving…", true);
  try {
    const s = await api("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        whisparr_enabled: wEnabled.checked,
        whisparr_url: wUrl.value.trim(),
        whisparr_api_key: wKey.value.trim(),
        whisparr_path: wPath.value.trim(),
        import_mode: wMode.value,
      }),
    });
    setBadge(s.whisparr_enabled);
    setStatus("Saved.", true);
  } catch (e) {
    setStatus(e.message, false);
  }
});

// ---- StashDB settings panel ----
const stashToggle = document.getElementById("stash-toggle");
const stashBody = document.getElementById("stash-body");
const stashBadge = document.getElementById("stash-badge");
const sEnabled = document.getElementById("s-enabled");
const sEndpoint = document.getElementById("s-endpoint");
const sKey = document.getElementById("s-key");
const sNfo = document.getElementById("s-nfo");
const sTest = document.getElementById("s-test");
const sSave = document.getElementById("s-save");
const sStatus = document.getElementById("s-status");

stashToggle.addEventListener("click", () => {
  const open = stashBody.hasAttribute("hidden");
  if (open) stashBody.removeAttribute("hidden");
  else stashBody.setAttribute("hidden", "");
  stashToggle.setAttribute("aria-expanded", String(open));
  stashToggle.classList.toggle("open", open);
});

function setStashBadge(enabled) {
  stashBadge.textContent = enabled ? "on" : "off";
  stashBadge.className = "badge " + (enabled ? "badge-on" : "badge-off");
}
function setStashStatus(msg, ok) {
  sStatus.textContent = msg || "";
  sStatus.className = "w-status" + (msg ? (ok ? " ok" : " err") : "");
}

sTest.addEventListener("click", async () => {
  setStashStatus("Testing…", true);
  try {
    const r = await api("/api/stashdb/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ endpoint: sEndpoint.value.trim(), api_key: sKey.value.trim() }),
    });
    setStashStatus(r.message, r.ok);
  } catch (e) {
    setStashStatus(e.message, false);
  }
});

sSave.addEventListener("click", async () => {
  setStashStatus("Saving…", true);
  try {
    const s = await api("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        stashdb_enabled: sEnabled.checked,
        stashdb_endpoint: sEndpoint.value.trim() || "https://stashdb.org/graphql",
        stashdb_api_key: sKey.value.trim(),
        write_nfo: sNfo.checked,
      }),
    });
    setStashBadge(s.stashdb_enabled);
    setStashStatus("Saved.", true);
  } catch (e) {
    setStashStatus(e.message, false);
  }
});

async function loadSettings() {
  try {
    const s = await api("/api/settings");
    if (document.activeElement !== maxConcurrentInput) {
      maxConcurrentInput.value = s.max_concurrent;
    }
    // Only populate Whisparr fields when the panel isn't being edited.
    if (settingsBody.hasAttribute("hidden")) {
      wEnabled.checked = !!s.whisparr_enabled;
      wUrl.value = s.whisparr_url || "";
      wKey.value = s.whisparr_api_key || "";
      wPath.value = s.whisparr_path || "";
      wMode.value = s.import_mode || "Copy";
    }
    if (stashBody.hasAttribute("hidden")) {
      sEnabled.checked = !!s.stashdb_enabled;
      sEndpoint.value = s.stashdb_endpoint || "https://stashdb.org/graphql";
      sKey.value = s.stashdb_api_key || "";
      sNfo.checked = s.write_nfo !== false;
    }
    setBadge(s.whisparr_enabled);
    setStashBadge(s.stashdb_enabled);
  } catch (_) {}
}

maxConcurrentInput.addEventListener("change", async () => {
  let n = parseInt(maxConcurrentInput.value, 10);
  if (isNaN(n) || n < 1) n = 1;
  if (n > 20) n = 20;
  try {
    const s = await api("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ max_concurrent: n }),
    });
    maxConcurrentInput.value = s.max_concurrent;
  } catch (e) {
    alert("Could not update setting: " + e.message);
  }
});

loadSettings();
refresh();
setInterval(refresh, 1000);
