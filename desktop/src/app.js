// Admin Rahwana (desktop). Semua request lewat command Rust; webview tidak memegang token.
"use strict";

const invoke = window.__TAURI__.core.invoke;
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => Array.from(root.querySelectorAll(s));

const FIELDS = [
  "nama_jurnal", "issn", "e_issn", "sinta_score", "bidang_ilmu", "penerbit",
  "frequency", "fee", "url", "contact_person", "contact_info", "akreditasi_no",
];
let SINTA = ["S1", "S2", "S3", "S4", "S5", "S6"];

const state = {
  journals: { q: "", sinta: "", page: 1, pages: 1 },
  users: { page: 1, pages: 1 },
  editing: null,      // objek jurnal yang sedang diedit, null = tambah
  coverPath: null,    // file cover baru yang dipilih
};

// ---------- util ----------

function el(tag, props = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k === "dataset") Object.assign(n.dataset, v);
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c == null) continue;
    n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return n;
}

const fmtNum = (n) => Number(n || 0).toLocaleString("id-ID");
const fmtDate = (s) => {
  if (!s) return "—";
  const d = new Date(s);
  return isNaN(d) ? "—" : d.toLocaleDateString("id-ID", { day: "2-digit", month: "short", year: "numeric" });
};
const initials = (s) =>
  !s ? "JI" : s.split(/\s+/).filter((w) => /^[A-Za-z]/.test(w)).slice(0, 2).map((w) => w[0].toUpperCase()).join("") || "JI";

let toastTimer;
function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("err", isErr);
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), isErr ? 6000 : 3000);
}

function errText(e) {
  if (e && typeof e === "object" && e.detail) return e.detail;
  return typeof e === "string" ? e : "Terjadi kesalahan.";
}

async function api(method, path, { query, body } = {}) {
  try {
    return await invoke("api_call", { method, path, query: query || null, body: body ?? null });
  } catch (e) {
    if (e && e.status === 401) showLogin("Sesi berakhir. Masuk lagi.");
    throw e;
  }
}

function confirmBox(title, text, yes = "Hapus") {
  const dlg = $("#confirmDlg");
  $("#confirmTitle").textContent = title;
  $("#confirmText").textContent = text;
  $("#confirmYes").textContent = yes;
  return new Promise((resolve) => {
    const done = (v) => { dlg.close(); cleanup(); resolve(v); };
    const onYes = () => done(true);
    const onNo = () => done(false);
    const onCancel = (ev) => { ev.preventDefault(); done(false); };
    const cleanup = () => {
      $("#confirmYes").removeEventListener("click", onYes);
      $("#confirmNo").removeEventListener("click", onNo);
      dlg.removeEventListener("cancel", onCancel);
    };
    $("#confirmYes").addEventListener("click", onYes);
    $("#confirmNo").addEventListener("click", onNo);
    dlg.addEventListener("cancel", onCancel);
    dlg.showModal();
    $("#confirmNo").focus();
  });
}

// ---------- login ----------

function isLocal(server) {
  try {
    const u = new URL(server);
    return ["127.0.0.1", "localhost", "[::1]"].includes(u.hostname);
  } catch { return false; }
}

function showLogin(msg) {
  $("#app").hidden = true;
  $("#loginView").hidden = false;
  const f = $("#loginForm");
  f.password.value = "";
  f.cert_pass.value = "";
  const err = $("#loginError");
  err.textContent = msg || "";
  err.hidden = !msg;
  (f.username.value ? f.password : f.username).focus();
}

async function initLogin() {
  const f = $("#loginForm");
  try {
    const cfg = await invoke("load_config");
    if (cfg.server) f.server.value = cfg.server;
    if (cfg.cert_path) f.cert_path.value = cfg.cert_path;
  } catch { /* config kosong */ }

  $("#pickCert").addEventListener("click", async () => {
    const p = await invoke("pick_file", { kind: "p12" });
    if (p) f.cert_path.value = p;
  });

  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = f.querySelector("button[type=submit]");
    const err = $("#loginError");
    err.hidden = true;
    const server = f.server.value.trim();
    const certPath = f.cert_path.value.trim();
    if (!certPath && !isLocal(server)) {
      err.textContent = "Server produksi butuh sertifikat .p12.";
      err.hidden = false;
      return;
    }
    btn.disabled = true;
    btn.textContent = "Memproses…";
    try {
      const res = await invoke("login", {
        server,
        username: f.username.value,
        password: f.password.value,
        certPath: certPath || null,
        certPass: certPath ? f.cert_pass.value : null,
        rememberCert: f.remember_cert.checked,
      });
      f.password.value = "";
      f.cert_pass.value = "";
      $("#whoami").textContent = "👤 " + ((res.admin && res.admin.username) || f.username.value);
      $("#serverLabel").textContent = new URL(server).host;
      $("#loginView").hidden = true;
      $("#app").hidden = false;
      go("dashboard");
    } catch (e) {
      f.password.value = "";
      err.textContent = errText(e);
      err.hidden = false;
    } finally {
      btn.disabled = false;
      btn.textContent = "Masuk";
    }
  });
}

$("#logoutBtn").addEventListener("click", async () => {
  await invoke("logout").catch(() => {});
  showLogin();
});

// ---------- navigasi ----------

const HEADINGS = { dashboard: "Dasbor", journals: "Daftar Jurnal", new: "Tambah Jurnal", edit: "Edit Jurnal", users: "Pengguna" };

function go(view, arg) {
  const page = view === "new" || view === "edit" ? "form" : view;
  $$("[data-page]").forEach((s) => (s.hidden = s.dataset.page !== page));
  $$(".sidebar-nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === (view === "edit" ? "journals" : view)));
  $("#heading").textContent = HEADINGS[view];
  if (view === "dashboard") loadStats();
  if (view === "journals") loadJournals();
  if (view === "users") loadUsers();
  if (view === "new") openForm(null);
  if (view === "edit") openForm(arg);
}

document.addEventListener("click", (ev) => {
  const t = ev.target.closest("[data-view],[data-go]");
  if (t) go(t.dataset.view || t.dataset.go);
});

// ---------- dasbor ----------

async function loadStats() {
  const grid = $("#statGrid");
  grid.classList.add("loading");
  try {
    const s = await api("GET", "/stats");
    if (Array.isArray(s.sinta_options) && s.sinta_options.length) SINTA = s.sinta_options;
    const by = s.by_sinta || {};
    grid.replaceChildren(
      el("div", { class: "stat-card stat-card--accent" },
        el("span", { class: "stat-label" }, "Total Jurnal"),
        el("span", { class: "stat-value" }, fmtNum(s.total_journals))),
      el("a", { class: "stat-card stat-card--accent", dataset: { go: "users" } },
        el("span", { class: "stat-label" }, "Total Pengguna"),
        el("span", { class: "stat-value" }, fmtNum(s.total_users))),
      ...SINTA.map((sc) =>
        el("div", { class: "stat-card" },
          el("span", { class: `badge sinta sinta-${sc}` }, sc),
          el("span", { class: "stat-value" }, fmtNum(by[sc])),
          el("span", { class: "stat-label" }, "jurnal"))),
    );
    const none = by["Tanpa SINTA"];
    $("#noSinta").textContent = none ? `${fmtNum(none)} jurnal tanpa SINTA.` : "";
    $("#noSinta").hidden = !none;
    renderVisitors(s.visitors);
  } catch (e) {
    if (e.status !== 401) toast(errText(e), true);
  } finally {
    grid.classList.remove("loading");
  }
}

// Pengunjung web. Server lama tanpa field `visitors`: bagian disembunyikan.
function renderVisitors(v) {
  const box = $("#visitors");
  const ok = v && typeof v === "object" && Number.isFinite(Number(v.today));
  box.hidden = !ok;
  if (!ok) return;
  const card = (label, value, sub, accent) =>
    el("div", { class: accent ? "stat-card stat-card--accent" : "stat-card" },
      el("span", { class: "stat-label" }, label),
      el("span", { class: "stat-value" }, fmtNum(value)),
      sub ? el("span", { class: "stat-sub" }, sub) : null);
  $("#visitorGrid").replaceChildren(
    card("Hari ini", v.today, `${fmtNum(v.today_views)} tampilan`, true),
    card("7 hari", v.last_7d),
    card("30 hari", v.last_30d),
    card("Total kunjungan", v.total, v.total_views != null ? `${fmtNum(v.total_views)} tampilan` : null),
  );
  renderVisitorChart(Array.isArray(v.daily) ? v.daily : []);
}

const SVG_NS = "http://www.w3.org/2000/svg";
function svg(tag, attrs = {}, ...children) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, val] of Object.entries(attrs)) n.setAttribute(k, String(val));
  for (const c of children) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
}

const fmtDay = (s, withYear = false) => {
  const d = new Date(`${s}T00:00:00`);
  if (isNaN(d)) return s || "";
  const o = { day: "numeric", month: "short" };
  if (withYear) o.year = "numeric";
  return d.toLocaleDateString("id-ID", o);
};

function renderVisitorChart(daily) {
  const host = $("#visitorChart");
  const days = daily.filter((d) => d && d.date).slice(-30);
  if (!days.length) {
    host.replaceChildren(el("div", { class: "empty-state" }, "Belum ada data."));
    $("#chartPeak").textContent = "";
    return;
  }
  const W = 760, H = 190, padL = 34, padR = 6, padT = 10, padB = 24;
  const cw = W - padL - padR, ch = H - padT - padB;
  const max = Math.max(1, ...days.map((d) => Number(d.visitors) || 0));
  const step = Math.pow(10, Math.floor(Math.log10(max)));
  const top = Math.ceil(max / step) * step;
  const slot = cw / days.length;
  const bw = Math.max(2, slot * 0.7);
  const root = svg("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Pengunjung per hari" });

  for (const f of [0, 0.5, 1]) {
    const y = padT + ch - ch * f;
    root.append(
      svg("line", { class: "grid", x1: padL, x2: W - padR, y1: y, y2: y }),
      svg("text", { x: padL - 6, y: y + 4, "text-anchor": "end" }, fmtNum(Math.round(top * f))));
  }
  const last = days.length - 1;
  days.forEach((d, i) => {
    const val = Number(d.visitors) || 0;
    const h = (val / top) * ch;
    const x = padL + i * slot;
    root.append(svg("g", { class: "col" },
      svg("title", {}, `${fmtDay(d.date, true)}: ${fmtNum(val)} pengunjung, ${fmtNum(d.views)} tampilan`),
      svg("rect", { class: "hit", x, y: padT, width: slot, height: ch, rx: 3 }),
      svg("rect", { class: i === last ? "bar today" : "bar", x: x + (slot - bw) / 2, y: padT + ch - h, width: bw, height: Math.max(h, val ? 1 : 0), rx: 2 })));
  });
  const ticks = new Set([0, Math.round(last / 3), Math.round((2 * last) / 3), last]);
  for (const i of ticks) {
    const anchor = i === 0 ? "start" : i === last ? "end" : "middle";
    const x = i === 0 ? padL : i === last ? W - padR : padL + i * slot + slot / 2;
    root.append(svg("text", { x, y: H - 6, "text-anchor": anchor }, fmtDay(days[i].date)));
  }
  host.replaceChildren(root);
  const peak = days.reduce((a, b) => ((Number(b.visitors) || 0) > (Number(a.visitors) || 0) ? b : a));
  $("#chartPeak").textContent = `Puncak ${fmtNum(peak.visitors)} · ${fmtDay(peak.date)}`;
}

// ---------- jurnal ----------

function fillSintaSelects() {
  const s = $("#searchForm").sinta;
  const f = $("#journalForm").sinta_score;
  for (const sel of [s, f]) {
    while (sel.options.length > 1) sel.remove(1);
    SINTA.forEach((v) => sel.add(new Option(v, v)));
  }
}

async function loadJournals() {
  const st = state.journals;
  const f = $("#searchForm");
  f.q.value = st.q;
  f.sinta.value = st.sinta;
  const body = $("#journalRows");
  body.classList.add("loading");
  try {
    const r = await api("GET", "/journals", {
      query: [["q", st.q], ["sinta", st.sinta], ["page", String(st.page)], ["per_page", "50"]],
    });
    st.pages = r.pages || 1;
    body.replaceChildren(...r.items.map(journalRow));
    $("#journalEmpty").hidden = r.items.length > 0;
    $("#journalTotal").textContent = `${fmtNum(r.total)} jurnal`;
    $("#pageInfo").textContent = `Halaman ${r.page} dari ${st.pages}`;
    $("#prevPage").disabled = r.page <= 1;
    $("#nextPage").disabled = r.page >= st.pages;
    $("#journalPager").hidden = st.pages <= 1;
  } catch (e) {
    if (e.status !== 401) toast(errText(e), true);
  } finally {
    body.classList.remove("loading");
  }
}

function journalRow(j) {
  const issn = [j.issn, j.e_issn].filter(Boolean).join(" / ") || "—";
  return el("tr", {},
    el("td", { class: "nama" }, j.nama_jurnal, j.penerbit ? el("span", { class: "sub" }, j.penerbit) : null),
    el("td", { class: "mono" }, issn),
    el("td", {}, j.sinta_score ? el("span", { class: `badge sinta sinta-${j.sinta_score}` }, j.sinta_score) : "—"),
    el("td", {}, j.bidang_ilmu || "—"),
    el("td", { class: "col-actions" },
      el("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: () => editJournal(j.id) }, "Edit"),
      el("button", { type: "button", class: "btn btn-sm btn-danger", onclick: () => deleteJournal(j) }, "Hapus")),
  );
}

$("#searchForm").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = ev.target;
  Object.assign(state.journals, { q: f.q.value.trim(), sinta: f.sinta.value, page: 1 });
  loadJournals();
});
$("#searchForm").sinta.addEventListener("change", () => $("#searchForm").requestSubmit());
$("#prevPage").addEventListener("click", () => { state.journals.page--; loadJournals(); });
$("#nextPage").addEventListener("click", () => { state.journals.page++; loadJournals(); });

async function editJournal(id) {
  try {
    const j = await api("GET", `/journals/${id}`);
    go("edit", j);
  } catch (e) {
    if (e.status === 404 && e.moved_to) {
      toast(`Jurnal sudah digabung ke id ${e.moved_to}.`);
      editJournal(e.moved_to);
    } else if (e.status !== 401) toast(errText(e), true);
  }
}

async function deleteJournal(j) {
  if (!(await confirmBox("Hapus jurnal?", `"${j.nama_jurnal}" akan dihapus permanen beserta cover dan bookmark-nya.`))) return;
  try {
    await api("DELETE", `/journals/${j.id}`);
    toast("Jurnal dihapus.");
    loadJournals();
  } catch (e) {
    if (e.status !== 401) toast(errText(e), true);
  }
}

// ---------- form jurnal ----------

async function setCoverPreview(j) {
  const box = $("#coverPreview");
  const name = j ? j.nama_jurnal : $("#journalForm").nama_jurnal.value;
  box.replaceChildren(el("span", { class: "cover-ph-lg" }, initials(name)));
  if (j && j.cover_url) {
    try {
      const src = await invoke("fetch_image", { path: j.cover_url });
      box.replaceChildren(el("img", { src, alt: "Cover" }));
    } catch { /* tetap placeholder */ }
  }
}

function openForm(j) {
  const f = $("#journalForm");
  state.editing = j;
  state.coverPath = null;
  f.reset();
  $("#formError").hidden = true;
  for (const k of FIELDS) f[k].value = (j && j[k]) || "";
  $("#saveBtn").textContent = j ? "Simpan Perubahan" : "Simpan Jurnal";
  $("#removeCover").hidden = !(j && j.cover_image);
  $("#coverName").textContent = "JPG/PNG/WEBP, maks 2 MB";
  setCoverPreview(j);
  f.nama_jurnal.focus();
}

$("#pickCover").addEventListener("click", async () => {
  const p = await invoke("pick_file", { kind: "image" });
  if (!p) return;
  state.coverPath = p;
  $("#coverName").textContent = p.split(/[\\/]/).pop();
});

$("#removeCover").addEventListener("click", async () => {
  const j = state.editing;
  if (!j || !(await confirmBox("Hapus cover?", `Cover "${j.nama_jurnal}" akan dihapus.`))) return;
  try {
    state.editing = await api("DELETE", `/journals/${j.id}/cover`);
    $("#removeCover").hidden = true;
    setCoverPreview(state.editing);
    toast("Cover dihapus.");
  } catch (e) {
    if (e.status !== 401) toast(errText(e), true);
  }
});

$("#journalForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const err = $("#formError");
  err.hidden = true;
  const j = state.editing;
  const data = {};
  for (const k of FIELDS) {
    const v = f[k].value.trim();
    if (j) {
      if (v !== ((j[k] || "").trim())) data[k] = v || null;
    } else if (v) data[k] = v;
  }
  if (data.url && !/^https?:\/\//i.test(data.url)) {
    err.textContent = "URL harus diawali http:// atau https://.";
    err.hidden = false;
    return;
  }
  const btn = $("#saveBtn");
  btn.disabled = true;
  try {
    let saved = j;
    if (!j) saved = await api("POST", "/journals", { body: data });
    else if (Object.keys(data).length) saved = await api("PATCH", `/journals/${j.id}`, { body: data });
    if (state.coverPath) {
      try {
        saved = await invoke("upload_cover", { id: saved.id, filePath: state.coverPath });
      } catch (e) {
        toast("Jurnal tersimpan, cover gagal: " + errText(e), true);
        go("edit", saved);
        return;
      }
    }
    toast(j ? "Perubahan disimpan." : "Jurnal ditambahkan.");
    go("journals");
  } catch (e) {
    if (e.status === 401) return;
    err.textContent = errText(e);
    err.hidden = false;
  } finally {
    btn.disabled = false;
  }
});

// ---------- pengguna ----------

async function loadUsers() {
  const st = state.users;
  const body = $("#userRows");
  body.classList.add("loading");
  try {
    const r = await api("GET", "/users", { query: [["page", String(st.page)]] });
    st.pages = r.pages || 1;
    body.replaceChildren(...r.items.map((u) =>
      el("tr", {},
        el("td", {}, u.nama_lengkap),
        el("td", {}, u.email),
        el("td", { class: "mono" }, fmtNum(u.bookmarks)),
        el("td", { class: "mono" }, fmtDate(u.created_at)),
        el("td", { class: "col-actions" },
          el("button", { type: "button", class: "btn btn-sm btn-danger", onclick: () => deleteUser(u) }, "Hapus")))));
    $("#userEmpty").hidden = r.items.length > 0;
    $("#userTotal").textContent = `${fmtNum(r.total)} pengguna terdaftar`;
    $("#userPageInfo").textContent = `Halaman ${r.page} dari ${st.pages}`;
    $("#prevUsers").disabled = r.page <= 1;
    $("#nextUsers").disabled = r.page >= st.pages;
    $("#userPager").hidden = st.pages <= 1;
  } catch (e) {
    if (e.status !== 401) toast(errText(e), true);
  } finally {
    body.classList.remove("loading");
  }
}

async function deleteUser(u) {
  if (!(await confirmBox("Hapus pengguna?", `${u.nama_lengkap} (${u.email}) beserta bookmark dan pencarian tersimpannya akan dihapus.`))) return;
  try {
    await api("DELETE", `/users/${u.id}`);
    toast("Pengguna dihapus.");
    loadUsers();
  } catch (e) {
    if (e.status !== 401) toast(errText(e), true);
  }
}

$("#prevUsers").addEventListener("click", () => { state.users.page--; loadUsers(); });
$("#nextUsers").addEventListener("click", () => { state.users.page++; loadUsers(); });

// ---------- mulai ----------
fillSintaSelects();
initLogin().then(() => showLogin());
