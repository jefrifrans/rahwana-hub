/* ============================================================
   Database Jurnal Indonesia — interaksi front-end
   ============================================================ */
(function () {
  "use strict";

  /* ---------- CSRF: sisipkan token ke setiap fetch tulis ---------- */
  // Baca cookie csrftoken lalu tambahkan header X-CSRF-Token untuk method
  // non-GET (POST/PUT/PATCH/DELETE). Server mencocokkan cookie vs header.
  const csrfToken = (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/) || [])[1];
  const _fetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    init = init || {};
    const method = (init.method || "GET").toUpperCase();
    if (csrfToken && method !== "GET" && method !== "HEAD") {
      const headers = new Headers(init.headers || {});
      headers.set("X-CSRF-Token", csrfToken);
      init.headers = headers;
    }
    return _fetch(input, init);
  };

  /* ---------- Pencarian publik ---------- */
  // Pencarian live; Enter tidak boleh submit/reload (pengganti onsubmit inline, CSP).
  const searchForm = document.getElementById("searchForm");
  if (searchForm) searchForm.addEventListener("submit", (e) => e.preventDefault());

  const results = document.getElementById("results");
  if (results) {
    const endpoint = results.dataset.endpoint;
    const q = document.getElementById("q");
    const sinta = document.getElementById("sinta");
    const bidang = document.getElementById("bidang");
    const fee = document.getElementById("fee");
    const seed = Math.floor(Math.random() * 1e6); // urutan acak tetap selama halaman terbuka
    let gen = 0; // naik tiap filter berubah → respons lama (basi) dibuang
    let timer; // debounce ketik
    let sort = ""; // "", "nama", "-nama", "sinta", "-sinta" (kosong = acak)
    let autoSinta = ""; // nilai dropdown SINTA yang diisi dari kalimat bebas (bukan pilihan user)
    // Sama dengan _SINTA_RE di app/crud.py: "sinta 2", "sinta-2", "s2", "S 2"; tidak menempel ke
    // huruf/angka/tanda hubung ("ps2", "s23", ISSN aman). \p{L}\p{N}_ = \w Unicode seperti Python.
    const SINTA_IN_Q = /(?<![\p{L}\p{N}_-])(?:sinta[\s-]*|s ?)([1-6])(?![\p{L}\p{N}_-])/giu;

    function params(page) {
      const p = new URLSearchParams();
      if (q.value.trim()) p.set("q", q.value.trim());
      if (sinta.value) p.set("sinta", sinta.value);
      if (bidang.value) p.set("bidang", bidang.value);
      if (fee.value) p.set("fee", fee.value);
      if (sort) p.set("sort", sort);
      p.set("page", page);
      p.set("seed", seed);
      return p;
    }

    // Infinite scroll: saat sentinel .js-more terlihat, ambil halaman berikutnya.
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((en) => { if (en.isIntersecting) loadMore(en.target); });
    }, { rootMargin: "600px" }); // mulai muat sebelum benar-benar mentok bawah

    function watchSentinel() {
      const s = results.querySelector(".js-more");
      if (s) observer.observe(s);
    }

    async function load() {
      const my = ++gen;
      observer.disconnect();
      results.setAttribute("aria-busy", "true");
      try {
        const res = await fetch(`${endpoint}?${params(1)}`);
        const html = await res.text();
        if (my !== gen) return;
        results.innerHTML = html;
        applyDetected();
        applySort();
        watchSentinel();
      } catch (e) {
        if (my === gen) results.innerHTML = '<div class="empty-state">Gagal memuat data. Coba lagi.</div>';
      }
      if (my === gen) results.removeAttribute("aria-busy");
    }

    async function loadMore(sentinel) {
      observer.unobserve(sentinel);
      const my = gen;
      try {
        const res = await fetch(`${endpoint}?${params(sentinel.dataset.page)}`);
        const tpl = document.createElement("template");
        tpl.innerHTML = await res.text();
        if (my !== gen) return;
        const wall = tpl.content.querySelector(".js-wall"); // kuota gratis habis
        if (wall) { sentinel.replaceWith(wall); return; }
        const tbody = results.querySelector(".jtable tbody");
        if (tbody) tbody.append(...tpl.content.querySelectorAll(".jtable tbody tr"));
        const next = tpl.content.querySelector(".js-more");
        if (next) { sentinel.replaceWith(next); watchSentinel(); } else sentinel.remove();
      } catch (e) {
        if (my !== gen) return;
        // Gagal: jadikan tombol "coba lagi" supaya user tidak mentok.
        sentinel.innerHTML = '<button type="button" class="btn btn-ghost btn-sm">Gagal memuat. Coba lagi</button>';
        sentinel.querySelector("button").onclick = () => { sentinel.textContent = "Memuat jurnal…"; loadMore(sentinel); };
      }
    }

    // h1 ikut filter bidang/SINTA (judul awal dari server untuk ?bidang= / ?sinta=).
    const title = document.querySelector(".js-search-title");
    function syncTitle() {
      if (!title) return;
      const b = bidang.value, s = sinta.value;
      title.textContent = b || s ? ["Jurnal", b, s && "SINTA " + s].filter(Boolean).join(" ") : title.dataset.default;
    }

    function reload() { syncTitle(); load(); }

    // Server membaca "sinta 2" di kotak cari → tampilkan sebagai filter aktif.
    // Mengisi .value tidak memicu "change", jadi tidak ada reload ganda; teks cari tidak diubah.
    function applyDetected() {
      const d = results.querySelector(".js-detected")?.dataset.detectedSinta || "";
      if (!d || sinta.value || ![...sinta.options].some((o) => o.value === d)) return;
      sinta.value = autoSinta = d;
      syncTitle();
    }

    // Header Nama/SINTA: naik → turun → kembali acak. Panah & aria-sort ikut status aktif.
    function applySort() {
      results.querySelectorAll(".js-sort").forEach((btn) => {
        const key = btn.dataset.sort;
        const state = sort === key ? "ascending" : sort === "-" + key ? "descending" : "none";
        btn.closest("th").setAttribute("aria-sort", state);
        btn.querySelector(".sort-arrow").textContent = state === "ascending" ? "▲" : state === "descending" ? "▼" : "↕";
      });
    }
    results.addEventListener("click", (e) => {
      const btn = e.target.closest(".js-sort");
      if (!btn) return;
      const key = btn.dataset.sort;
      sort = sort === key ? "-" + key : sort === "-" + key ? "" : key;
      load();
    });

    // Header tabel menempel tepat di bawah bar cari yang juga menempel.
    if (searchForm && "ResizeObserver" in window) {
      new ResizeObserver(() => {
        document.documentElement.style.setProperty("--sticky-top", searchForm.offsetHeight + "px");
      }).observe(searchForm);
    }
    function debounced() { clearTimeout(timer); timer = setTimeout(reload, 300); }

    q.addEventListener("input", () => {
      // Teks berubah: lepas SINTA otomatis agar server membaca ulang kalimatnya.
      if (autoSinta && sinta.value === autoSinta) sinta.value = "";
      autoSinta = "";
      debounced();
    });
    // Dropdown SINTA diubah user setelah terisi otomatis: buang "sinta N" dari kotak cari
    // supaya pilihan dropdown yang berlaku (dan tidak terisi lagi saat dikosongkan).
    sinta.addEventListener("change", () => {
      if (autoSinta) { q.value = q.value.replace(SINTA_IN_Q, " ").replace(/\s+/g, " ").trim(); autoSinta = ""; }
    });
    [sinta, bidang, fee].forEach((el) => el.addEventListener("change", reload));

    // Chip "Populer" → set filter bidang (klik ulang untuk toggle mati).
    document.querySelectorAll(".js-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const val = chip.dataset.bidang;
        const active = bidang.value === val;
        bidang.value = active ? "" : val;
        document.querySelectorAll(".js-chip").forEach((c) => c.classList.remove("is-active"));
        if (!active) chip.classList.add("is-active");
        reload();
      });
    });

    // Prefill filter dari query string (mis. datang dari /cari?bidang=Teknik).
    const url = new URLSearchParams(window.location.search);
    if (url.has("q")) q.value = url.get("q");
    if (url.has("sinta")) sinta.value = url.get("sinta");
    if (url.has("bidang")) {
      bidang.value = url.get("bidang");
      document.querySelectorAll(".js-chip").forEach((c) => {
        if (c.dataset.bidang === bidang.value) c.classList.add("is-active");
      });
    }
    if (url.has("fee")) fee.value = url.get("fee");
    if (/^-?(nama|sinta)$/.test(url.get("sort") || "")) sort = url.get("sort");

    load();
  }

  /* ---------- Scene 3D (three.js) ditunda ---------- */
  // HP/tablet (<1024px) & prefers-reduced-motion: tidak memuat three.js, cukup gambar webp statis.
  // Desktop: muat setelah idle atau interaksi pertama, dan hanya saat panel terlihat.
  // Gambar statis tetap jadi LCP; kanvas 3D menindihnya (position: absolute) tanpa geser layout.
  const panel3d = document.querySelector(".lp-kayon-panel");
  const want3d = matchMedia("(min-width: 1024px)").matches && !matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (panel3d && want3d) {
    let started = false;
    const start = () => {
      if (started) return;
      started = true;
      import(panel3d.dataset.module || "/static/js/rahwana3d.js").catch(() => {});
    };
    const whenVisible = () => {
      // Panel donasi disembunyikan sampai 3D siap, jadi tidak bisa ditunggu terlihat.
      if (!panel3d.offsetParent || !("IntersectionObserver" in window)) return start();
      const io = new IntersectionObserver((es) => {
        if (es.some((e) => e.isIntersecting)) { io.disconnect(); start(); }
      });
      io.observe(panel3d);
    };
    let armed = false;
    const arm = () => {
      if (armed) return;
      armed = true;
      events.forEach((ev) => removeEventListener(ev, arm));
      whenVisible();
    };
    const events = ["scroll", "pointermove", "pointerdown", "keydown", "touchstart"];
    events.forEach((ev) => addEventListener(ev, arm, { once: true, passive: true }));
    const idle = window.requestIdleCallback || ((f) => setTimeout(f, 1500));
    const onLoad = () => idle(arm, { timeout: 4000 });
    if (document.readyState === "complete") onLoad();
    else addEventListener("load", onLoad, { once: true });
  }

  /* ---------- Sidebar mobile toggle ---------- */
  const toggle = document.getElementById("sidebarToggle");
  if (toggle) {
    toggle.addEventListener("click", () => document.body.classList.toggle("sidebar-open"));
  }

  /* ---------- Preview cover saat pilih file ---------- */
  const coverInput = document.getElementById("coverInput");
  const coverPreview = document.getElementById("coverPreview");
  if (coverInput && coverPreview) {
    coverInput.addEventListener("change", () => {
      const file = coverInput.files[0];
      if (!file) return;
      const url = URL.createObjectURL(file);
      coverPreview.innerHTML = `<img src="${url}" alt="Preview cover">`;
    });
  }

  /* ---------- Submit form jurnal (create/update via fetch) ---------- */
  const form = document.getElementById("journalForm");
  if (form) {
    const errBox = document.getElementById("formError");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      errBox.hidden = true;
      const submitBtn = form.querySelector('button[type="submit"]');
      submitBtn.disabled = true;
      submitBtn.textContent = "Menyimpan…";

      const fd = new FormData(form);
      // Jangan kirim file kosong (agar cover lama dipertahankan saat edit).
      const coverField = form.querySelector('input[type="file"]');
      if (coverField && (!coverField.files || coverField.files.length === 0)) {
        fd.delete("cover");
      }

      try {
        const res = await fetch(form.dataset.action, { method: form.dataset.method, body: fd });
        const data = await res.json().catch(() => ({}));
        if (res.ok) {
          window.location.href = data.redirect || "/admin/journals";
          return;
        }
        errBox.textContent = data.detail || "Gagal menyimpan jurnal.";
        errBox.hidden = false;
      } catch (err) {
        errBox.textContent = "Terjadi kesalahan jaringan.";
        errBox.hidden = false;
      }
      submitBtn.disabled = false;
      submitBtn.textContent = form.dataset.method === "PUT" ? "Simpan Perubahan" : "Simpan Jurnal";
    });
  }

  /* ---------- Infinite scroll tabel admin ---------- */
  // Halaman server-rendered: ambil halaman berikutnya, tempel <tr>-nya ke tabel.
  const pager = document.querySelector(".js-pager");
  const tbody = document.querySelector(".data-table tbody");
  if (pager && tbody) {
    const sentinel = document.createElement("div");
    sentinel.className = "results-loading";
    sentinel.textContent = "Memuat jurnal…";
    let next = pager.dataset.next;
    pager.replaceWith(sentinel);

    const observer = new IntersectionObserver(async (entries) => {
      if (!entries[0].isIntersecting || !next) return;
      const url = next;
      next = null; // kunci: cegah fetch ganda selama memuat
      try {
        const doc = new DOMParser().parseFromString(await (await fetch(url)).text(), "text/html");
        tbody.append(...doc.querySelectorAll(".data-table tbody tr"));
        next = doc.querySelector(".js-pager")?.dataset.next || null;
      } catch (e) {
        next = url; // coba lagi saat sentinel terlihat berikutnya
        sentinel.textContent = "Gagal memuat. Scroll lagi untuk mencoba.";
        return;
      }
      if (!next) { observer.disconnect(); sentinel.remove(); return; }
      // Sentinel masih terlihat (layar tinggi)? observe ulang supaya callback terpicu lagi.
      observer.unobserve(sentinel); observer.observe(sentinel);
    }, { rootMargin: "600px" });
    if (next) observer.observe(sentinel); else sentinel.remove();
  }

  /* ---------- Hapus jurnal ---------- */
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest(".js-delete");
    if (!btn) return;
    const nama = btn.dataset.nama || "jurnal ini";
    if (!confirm(`Hapus "${nama}"? Tindakan ini tidak bisa dibatalkan.`)) return;
    btn.disabled = true;
    try {
      const res = await fetch(`/api/journals/${btn.dataset.id}`, { method: "DELETE" });
      if (res.ok) {
        btn.closest("tr").remove();
      } else {
        alert("Gagal menghapus jurnal.");
        btn.disabled = false;
      }
    } catch (err) {
      alert("Terjadi kesalahan jaringan.");
      btn.disabled = false;
    }
  });

  /* ---------- Hapus user (admin) ---------- */
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest(".js-delete-user");
    if (!btn) return;
    const nama = btn.dataset.nama || "user ini";
    if (!confirm(`Hapus user "${nama}"? Bookmark & riwayatnya ikut terhapus.`)) return;
    btn.disabled = true;
    try {
      const res = await fetch(`/api/users/${btn.dataset.id}`, { method: "DELETE" });
      if (res.ok) {
        btn.closest("tr").remove();
      } else {
        alert("Gagal menghapus user.");
        btn.disabled = false;
      }
    } catch (err) {
      alert("Terjadi kesalahan jaringan.");
      btn.disabled = false;
    }
  });

  /* ---------- Bookmark toggle (halaman detail) ---------- */
  const bmBtn = document.getElementById("bookmarkBtn");
  if (bmBtn) {
    bmBtn.addEventListener("click", async () => {
      bmBtn.disabled = true;
      try {
        const res = await fetch(`/api/bookmark/${bmBtn.dataset.id}`, { method: "POST" });
        if (res.ok) {
          const data = await res.json();
          const on = data.bookmarked;
          bmBtn.classList.toggle("is-bookmarked", on);
          bmBtn.setAttribute("aria-pressed", on ? "true" : "false");
          bmBtn.querySelector(".bm-star").textContent = on ? "★" : "☆";
          bmBtn.querySelector(".bm-label").textContent = on ? "Tersimpan" : "Bookmark";
        } else if (res.status === 401) {
          window.location.href = "/masuk";
        } else {
          alert("Gagal menyimpan bookmark.");
        }
      } catch (err) {
        alert("Terjadi kesalahan jaringan.");
      }
      bmBtn.disabled = false;
    });
  }

  /* ---------- Simpan pencarian (halaman cari) ---------- */
  const saveBtn = document.getElementById("saveSearchBtn");
  if (saveBtn) {
    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      const fd = new FormData();
      const g = (id) => document.getElementById(id);
      if (g("q") && g("q").value.trim()) fd.set("q", g("q").value.trim());
      if (g("sinta") && g("sinta").value) fd.set("sinta", g("sinta").value);
      if (g("bidang") && g("bidang").value) fd.set("bidang", g("bidang").value);
      if (g("fee") && g("fee").value) fd.set("fee", g("fee").value);
      try {
        const res = await fetch("/api/riwayat", { method: "POST", body: fd });
        if (res.ok) {
          const msg = document.getElementById("saveSearchMsg");
          if (msg) msg.hidden = false;
        } else if (res.status === 401) {
          window.location.href = "/masuk";
        } else {
          alert("Gagal menyimpan pencarian.");
        }
      } catch (err) {
        alert("Terjadi kesalahan jaringan.");
      }
      saveBtn.disabled = false;
    });
  }

  /* ---------- Hapus pencarian tersimpan ---------- */
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest(".js-delete-search");
    if (!btn) return;
    btn.disabled = true;
    try {
      const res = await fetch(`/api/riwayat/${btn.dataset.id}`, { method: "DELETE" });
      if (res.ok) {
        btn.closest(".history-item").remove();
      } else {
        alert("Gagal menghapus.");
        btn.disabled = false;
      }
    } catch (err) {
      alert("Terjadi kesalahan jaringan.");
      btn.disabled = false;
    }
  });
})();
