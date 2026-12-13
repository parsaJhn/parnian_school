// Parnian — small vanilla helpers (no external libraries)
(function () {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const FA = (n) => String(n).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || "";
  // forgiving search: Arabic/Persian letter forms, half-spaces, digits and diacritics do not matter
  const norm = (t) => String(t || "").replace(/[يىئ]/g, "ی").replace(/ك/g, "ک").replace(/[ۀة]/g, "ه").replace(/[أإآٱ]/g, "ا")
    .replace(/ؤ/g, "و").replace(/[\u064b-\u065f\u0670]/g, "").replace(/[۰-۹]/g, (d) => "۰۱۲۳۴۵۶۷۸۹".indexOf(d))
    .replace(/[٠-٩]/g, (d) => "٠١٢٣٤٥٦٧٨٩".indexOf(d)).replace(/\u200c/g, " ").replace(/\s+/g, " ").trim().toLowerCase();
  const lev = (a, b) => { const m = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i++) { let p = m[0]; m[0] = i;
      for (let j = 1; j <= b.length; j++) { const t = m[j]; m[j] = Math.min(m[j] + 1, m[j - 1] + 1, p + (a[i - 1] === b[j - 1] ? 0 : 1)); p = t; } }
    return m[b.length]; };
  const close = (w, v) => v.startsWith(w.slice(0, Math.max(1, w.length - 1))) || lev(w, v.slice(0, w.length + 1)) <= (w.length > 4 ? 2 : 1);
  window.Parnian = { csrf, FA, norm, close };

  // nested menus
  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".nav-btn");
    const inMenu = e.target.closest(".nav-menu");
    $$(".nav-item.open").forEach((n) => {
      if (inMenu && n.contains(inMenu) && !e.target.closest("a,button")) return;     // e.g. opening a folder in ☰
      if (!btn || n !== btn.parentElement) n.classList.remove("open"); });
    if (btn) btn.parentElement.classList.toggle("open");
    const tog = e.target.closest(".menu-toggle");
    if (tog) $(".nav").classList.toggle("sheet");
    const op = e.target.closest("[data-open]");
    if (op) { const d = document.getElementById(op.dataset.open); if (d) d.showModal(); }
    const cl = e.target.closest("[data-close]");
    if (cl) cl.closest("dialog").close();
  });

  // one tap = one submission: a second tap while the page is still sending is ignored (slow internet, double taps)
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (e.defaultPrevented || (f.method || "").toLowerCase() !== "post") return;
    if (f.dataset.sending) { e.preventDefault(); return; }
    f.dataset.sending = "1";
    if (e.submitter) e.submitter.classList.add("is-sending");
    setTimeout(() => { delete f.dataset.sending; if (e.submitter) e.submitter.classList.remove("is-sending"); }, 8000);
  });

  // long texts are kept in this browser while typing; if sending fails (expired session, no internet) nothing is lost
  (function drafts() {
    let store; try { store = window.localStorage; store.setItem("_t", "1"); store.removeItem("_t"); } catch (e) { return; }
    const ok = !document.querySelector(".flash .error, .flash .warning, .errorlist");
    try {                                               // the last sending worked → forget its drafts
      const pend = JSON.parse(sessionStorage.getItem("drafts-sent") || "[]");
      if (pend.length && ok) pend.forEach((k) => store.removeItem(k));
      sessionStorage.removeItem("drafts-sent");
    } catch (e) {}
    $$("form[method=post] textarea[name]").forEach((t) => {
      if (t.closest("#quiz") || t.dataset.nodraft !== undefined) return;
      const key = "draft:" + location.pathname + location.search + ":" + t.name;
      const old = store.getItem(key);
      if (old && !t.value.trim()) { t.value = old; t.classList.add("has-draft"); t.title = "متن ذخیره‌شده‌ی قبلی شما برگردانده شد"; }
      let timer;
      t.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => {
        try { t.value.trim() ? store.setItem(key, t.value) : store.removeItem(key); } catch (e) {} }, 400); });
      t.form.addEventListener("submit", () => { try {
        const pend = JSON.parse(sessionStorage.getItem("drafts-sent") || "[]"); pend.push(key);
        sessionStorage.setItem("drafts-sent", JSON.stringify(pend)); } catch (e) {} });
    });
  })();

  // staff menu bar: everything opens by click / tap only (never on hover); one menu at a time
  (function () {
    const bar = $("#mbar"); if (!bar) return;
    const closeAll = (except) => $$(".mbar-item.open", bar).forEach((i) => { if (i !== except) { i.classList.remove("open");
      i.querySelector("[data-mbar]").setAttribute("aria-expanded", "false"); $$(".mbar-sub.open", i).forEach((s) => s.classList.remove("open")); } });
    // keep a dropdown / side panel inside the screen (flip it when there is no room)
    const fit = (el) => { if (!el) return; el.classList.remove("flip"); const r = el.getBoundingClientRect();
      if (r.left < 6 || r.right > innerWidth - 6) el.classList.add("flip"); };
    const drill = () => bar.classList.toggle("drill", !!$(".mbar-item.open", bar));
    bar.addEventListener("click", (e) => {
      const top = e.target.closest("[data-mbar]");
      if (top) { const it = top.parentElement; const open = !it.classList.contains("open"); closeAll(it);
        it.classList.toggle("open", open); top.setAttribute("aria-expanded", String(open));
        if (open) fit(it.querySelector(".mbar-drop")); drill(); return; }
      const sub = e.target.closest("[data-mbar-sub]");
      if (sub) { const s = sub.parentElement; const open = !s.classList.contains("open");
        $$(".mbar-sub.open", s.parentElement).forEach((x) => { if (x !== s) x.classList.remove("open"); });
        s.classList.toggle("open", open); sub.setAttribute("aria-expanded", String(open));
        s.parentElement.classList.toggle("has-open", open); if (open) fit(s.querySelector(".mbar-subdrop")); }
    });
    document.addEventListener("click", (e) => {
      if (e.target.closest("[data-mbar-open]")) { e.preventDefault(); document.body.classList.add("mbar-open"); return; }
      if (e.target.closest("[data-mbar-close]")) { document.body.classList.remove("mbar-open"); closeAll(); return; }
      if (!e.target.closest("#mbar")) { closeAll(); bar.classList.remove("drill"); $$(".has-open", bar).forEach((x) => x.classList.remove("has-open")); }
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeAll(); document.body.classList.remove("mbar-open"); } });
    // the current page is marked in the menu
    const here = location.pathname + location.search; let best = null;
    $$(".mbar-link[href]", bar).forEach((a) => { const h = a.getAttribute("href"); if (h !== "/home/" && here.startsWith(h.split("?")[0]) && (!best || h.length > best.getAttribute("href").length)) best = a; });
    if (best) { best.classList.add("on"); const it = best.closest(".mbar-item"); if (it) it.querySelector("[data-mbar]").classList.add("on"); }
  })();

  // filter bars: changing a drop-down shows the result at once (a changed branch clears grade / class)
  $$("form[data-autosubmit]").forEach((f) => f.addEventListener("change", (e) => {
    const n = e.target.name;
    if (n === "branch") { if (f.grade) f.grade.value = ""; if (f.class) f.class.value = ""; }
    if (n === "grade" && f.class) f.class.value = "";
    f.submit();
  }));

  // students / parents: the bottom «menu» opens the ☰ list
  document.addEventListener("click", (e) => {
    const ao = e.target.closest("[data-apps-open]");
    if (ao) { e.stopPropagation(); const n = $(".apps-nav"); if (n) { n.classList.add("open"); window.scrollTo({ top: 0, behavior: "smooth" }); } }
  });

  // back button: a plain link one level up (the server decides the parent section) — no history.back()

  // live badges: tiles, folders and the bell (every 45 s and when the tab becomes visible)
  function setDot(host, n) {
    if (!host) return;
    let d = $(".dot", host);
    if (n > 0) { if (!d) { d = document.createElement("span"); d.className = "dot"; host.appendChild(d); }
      d.hidden = false; d.textContent = FA(n > 99 ? "99+" : n); }
    else if (d) d.hidden = true;
  }
  async function badges() {
    if (!$("#bell-btn")) return;
    try {
      const r = await fetch("/api/badges/", { credentials: "same-origin" });
      if (!r.ok) return;
      const data = await r.json();
      const all = Object.assign({}, data.tiles || {}, data.folders || {});
      Object.entries(all).forEach(([code, n]) => $$(`.tile[data-code="${code}"] .tile-icon, .app[data-code="${code}"] .app-icon`).forEach((t) => setDot(t, n)));
      setDot($("#bell-btn"), data.total || 0);
    } catch (_) {}
  }
  setInterval(badges, 45000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) badges(); });
  window.addEventListener("pageshow", (e) => { if (e.persisted) badges(); });

  // countdowns: <div class="countdown" data-at="ISO">
  function tick() {
    $$(".countdown[data-at]").forEach((el) => {
      let s = Math.max(0, Math.floor((new Date(el.dataset.at) - new Date()) / 1000));
      const d = Math.floor(s / 86400); s %= 86400;
      const h = Math.floor(s / 3600); s %= 3600;
      const m = Math.floor(s / 60);
      el.innerHTML = [[d, "روز"], [h, "ساعت"], [m, "دقیقه"]].map(([v, l]) => `<span>${FA(v)}<small>${l}</small></span>`).join("");
      const join = el.parentElement.querySelector(".join");
      if (join) join.toggleAttribute("hidden", new Date(el.dataset.at) - new Date() > 10 * 60000);
    });
  }
  if ($(".countdown")) { tick(); setInterval(tick, 30000); }

  // chained dropdowns: branch → grade → class
  const branchSel = $('select[data-chain="branch"]');
  if (branchSel) {
    fetch("/api/structure/", { credentials: "same-origin" }).then((r) => r.json()).then((S) => {
      const gradeSel = $('select[data-chain="grade"]'), classSel = $('select[data-chain="class"]');
      const keep = (sel) => Array.from(sel.options).map((o) => o.cloneNode(true));
      const gAll = gradeSel ? keep(gradeSel) : [], cAll = classSel ? keep(classSel) : [];
      function refill(sel, all, ok) {
        const cur = sel.value; sel.innerHTML = "";
        all.forEach((o) => { if (!o.value || ok(o.value)) sel.appendChild(o.cloneNode(true)); });
        sel.value = Array.from(sel.options).some((o) => o.value === cur) ? cur : "";
      }
      function update() {
        const b = branchSel.value;
        if (gradeSel) refill(gradeSel, gAll, (g) => !b || (S.branches[b] || []).includes(S.grades[g]));
        if (classSel) refill(classSel, cAll, (c) => (!b || S.classes[c][0] == b) && (!gradeSel || !gradeSel.value || S.classes[c][1] == gradeSel.value));
      }
      branchSel.addEventListener("change", update);
      if (gradeSel) gradeSel.addEventListener("change", update);
      update();
    });
  }

  // recipient picker: tabs, search, live count
  $$("[data-rc]").forEach((rc) => {
    const count = $(".rc-count", rc);
    const picked = $("[data-rcg-picked]", rc);
    function upd() {
      const groups = $$("input[name=grp]:checked", rc);
      const p = $$("input[name=who]:checked", rc).length;
      const parts = [];
      if (groups.length) parts.push(FA(groups.length) + " گروه");
      if (p) parts.push(FA(p) + " نفر جداگانه");
      count.textContent = parts.join(" + "); count.hidden = !parts.length;
      // «انتخاب‌شده‌ها»: every ticked group, one tap to remove it
      if (picked) {
        picked.replaceChildren();
        if (groups.length) {
          const b = document.createElement("b"); b.textContent = "انتخاب‌شده‌ها:"; picked.appendChild(b);
          groups.forEach((i) => { const x = document.createElement("button"); x.type = "button";
            x.textContent = (i.dataset.l || i.value) + " ✕"; x.onclick = () => { i.checked = false; upd(); }; picked.appendChild(x); });
        }
        picked.hidden = !groups.length;
      }
      // how many classes are ticked inside each (closed) branch block
      $$(".rcg-cls", rc).forEach((d) => { const n = $$("input:checked", d).length, c = $(".rcg-n", d);
        if (c) { c.textContent = FA(n) + " انتخاب"; c.hidden = !n; } });
    }
    rc.addEventListener("change", upd);
    upd();
    rc.addEventListener("click", (e) => {
      const t = e.target.closest("[data-rc-tab]"); if (!t) return; e.preventDefault();
      $$("[data-rc-tab]", rc).forEach((x) => x.classList.toggle("on", x === t));
      $$("[data-rc-pane]", rc).forEach((p) => (p.hidden = p.dataset.rcPane !== t.dataset.rcTab));
    });
    const s = $(".rc-search", rc);
    if (s) s.addEventListener("input", () => {
      const words = Parnian.norm(s.value).split(" ").filter(Boolean);
      const people = $$(".rc-person", rc);
      let shown = 0;
      people.forEach((l) => { const n = l._n || (l._n = Parnian.norm(l.dataset.name)); const c = n.replace(/ /g, "");
        l.hidden = words.length > 0 && !words.every((w) => n.includes(w) || c.includes(w)); shown += !l.hidden; });
      if (words.length && !shown)                       // nothing: allow a wrong / missing letter per word
        people.forEach((l) => { l.hidden = !words.every((w) => l._n.split(" ").some((v) => Parnian.close(w, v))); });
    });
    upd();
  });

  // money inputs: live thousands separators (server strips them)
  const onlyDigits = (v) => String(v).replace(/[۰-۹]/g, (d) => "۰۱۲۳۴۵۶۷۸۹".indexOf(d)).replace(/\D/g, "");
  document.addEventListener("input", (e) => {
    const el = e.target;
    if (!el.matches || !el.matches("input[data-money]")) return;
    const digits = onlyDigits(el.value);
    el.value = digits ? Number(digits).toLocaleString("en-US") : "";
  });
  $$("input[data-money]").forEach((el) => { const d = onlyDigits(el.value); if (d) el.value = Number(d).toLocaleString("en-US"); });

  // Jalali date pickers: <input data-jdate> becomes a button that opens a small popup calendar (value "1405/09/07").
  // Date ranges (from / to) start at yesterday → today.
  const JM = ["فروردین","اردیبهشت","خرداد","تیر","مرداد","شهریور","مهر","آبان","آذر","دی","بهمن","اسفند"];
  const toEn = (s) => String(s || "").replace(/[۰-۹]/g, (d) => "۰۱۲۳۴۵۶۷۸۹".indexOf(d));
  const J = (() => {                                   // jalaali calendar arithmetic (Borkowski / jalaali-js)
    const div = (a, b) => ~~(a / b), mod = (a, b) => a - ~~(a / b) * b;
    const BR = [-61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181, 1210, 1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178];
    function cal(jy) {
      let gy = jy + 621, leapJ = -14, jp = BR[0], jm, jump = 0, n, i;
      for (i = 1; i < BR.length; i++) { jm = BR[i]; jump = jm - jp; if (jy < jm) break; leapJ += div(jump, 33) * 8 + div(mod(jump, 33), 4); jp = jm; }
      n = jy - jp; leapJ += div(n, 33) * 8 + div(mod(n, 33) + 3, 4); if (mod(jump, 33) === 4 && jump - n === 4) leapJ += 1;
      const leapG = div(gy, 4) - div((div(gy, 100) + 1) * 3, 4) - 150, march = 20 + leapJ - leapG;
      if (jump - n < 6) n = n - jump + div(jump + 4, 33) * 33;
      let leap = mod(mod(n + 1, 33) - 1, 4); if (leap === -1) leap = 4;
      return { leap, gy, march };
    }
    const g2d = (gy, gm, gd) => { const d = div((gy + div(gm - 8, 6) + 100100) * 1461, 4) + div(153 * mod(gm + 9, 12) + 2, 5) + gd - 34840408;
      return d - div(div(gy + 100100 + div(gm - 8, 6), 100) * 3, 4) + 752; };
    const d2g = (jdn) => { let j = 4 * jdn + 139361631; j = j + div(div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908;
      const i = div(mod(j, 1461), 4) * 5 + 308, gm = mod(div(i, 153), 12) + 1; return [div(j, 1461) - 100100 + div(8 - gm, 6), gm, div(mod(i, 153), 5) + 1]; };
    const j2d = (jy, jm, jd) => { const r = cal(jy); return g2d(r.gy, 3, r.march) + (jm - 1) * 31 - div(jm, 7) * (jm - 7) + jd - 1; };
    const d2j = (jdn) => { const gy = d2g(jdn)[0]; let jy = gy - 621; const r = cal(jy); let k = jdn - g2d(gy, 3, r.march);
      if (k >= 0) { if (k <= 185) return [jy, 1 + div(k, 31), mod(k, 31) + 1]; k -= 186; } else { jy -= 1; k += 179; if (r.leap === 1) k += 1; }
      return [jy, 7 + div(k, 30), mod(k, 30) + 1]; };
    const len = (y, m) => (m <= 6 ? 31 : m <= 11 ? 30 : cal(y).leap === 0 ? 30 : 29);
    const today = () => { const n = new Date(); return g2d(n.getFullYear(), n.getMonth() + 1, n.getDate()); };
    return { j2d, d2j, len, today };
  })();
  window.ParnianJalali = J;
  const jfmt = (y, m, d) => `${y}/${String(m).padStart(2, "0")}/${String(d).padStart(2, "0")}`;
  const jparse = (v) => { const p = toEn(v).split("/").map(Number); return p.length === 3 && p.every((x) => x > 0) ? p : null; };
  let jdOpen = null;
  document.addEventListener("click", (e) => { if (jdOpen && !jdOpen.contains(e.target)) { jdOpen.hidden = true; jdOpen = null; } });
  function jdPicker(inp) {
    if (inp.dataset.done) return; inp.dataset.done = 1;
    const wrap = document.createElement("span"); wrap.className = "jd";
    const btn = document.createElement("button"); btn.type = "button"; btn.className = "jd-btn";
    const pop = document.createElement("div"); pop.className = "jd-pop"; pop.hidden = true;
    wrap.append(btn, pop); inp.type = "hidden"; inp.after(wrap);
    let vy, vm;
    const show = () => { const p = jparse(inp.value); btn.textContent = p ? FA(jfmt(...p)) : "انتخاب تاریخ"; btn.classList.toggle("empty", !p); };
    inp._jdShow = show;
    function draw() {
      const sel = jparse(inp.value), t = J.d2j(J.today()), first = J.j2d(vy, vm, 1), off = (first % 7 + 2) % 7;
      let h = `<div class="jd-head"><button type="button" data-y="-1" title="سال قبل">«</button><button type="button" data-m="-1" title="ماه قبل">‹</button>` +
        `<b>${JM[vm - 1]} ${FA(vy)}</b><button type="button" data-m="1" title="ماه بعد">›</button><button type="button" data-y="1" title="سال بعد">»</button></div>` +
        `<div class="jd-grid">${["ش","ی","د","س","چ","پ","ج"].map((w) => `<i>${w}</i>`).join("")}${"<span></span>".repeat(off)}`;
      for (let d = 1; d <= J.len(vy, vm); d++) {
        const on = sel && sel[0] === vy && sel[1] === vm && sel[2] === d, now = t[0] === vy && t[1] === vm && t[2] === d;
        h += `<button type="button" data-d="${d}" class="${on ? "on" : ""}${now ? " now" : ""}">${FA(d)}</button>`;
      }
      pop.innerHTML = h + `</div><div class="jd-foot"><button type="button" data-today>امروز</button><button type="button" data-clear>پاک کردن</button></div>`;
    }
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (jdOpen && jdOpen !== pop) jdOpen.hidden = true;
      if (!pop.hidden) { pop.hidden = true; jdOpen = null; return; }
      const p = jparse(inp.value) || J.d2j(J.today()); vy = p[0]; vm = p[1]; draw(); pop.hidden = false; jdOpen = pop;
    });
    pop.addEventListener("click", (e) => {
      e.stopPropagation();
      const b = e.target.closest("button"); if (!b) return;
      if (b.dataset.m || b.dataset.y) {
        vm += +(b.dataset.m || 0); vy += +(b.dataset.y || 0);
        if (vm < 1) { vm = 12; vy--; } if (vm > 12) { vm = 1; vy++; } draw(); return;
      }
      if (b.dataset.d) inp.value = jfmt(vy, vm, +b.dataset.d);
      else if (b.dataset.today !== undefined) inp.value = jfmt(...J.d2j(J.today()));
      else if (b.dataset.clear !== undefined) inp.value = "";
      pop.hidden = true; jdOpen = null; show(); inp.dispatchEvent(new Event("change", { bubbles: true }));
    });
    if (!inp.value && inp.dataset.today !== undefined) inp.value = jfmt(...J.d2j(J.today()));
    show();
  }
  $$("input[data-jdate]").forEach(jdPicker);
  // ranges: an untouched filter form (no query yet) opens on yesterday → today
  if (!location.search) $$("form").forEach((f) => {
    const a = f.querySelector("input[name=from][data-jdate]"), b = f.querySelector("input[name=to][data-jdate]");
    if (!a || !b || a.value || b.value || f.dataset.norange !== undefined || (f.getAttribute("method") || "get").toLowerCase() !== "get") return;
    a.value = jfmt(...J.d2j(J.today() - 1)); b.value = jfmt(...J.d2j(J.today())); a._jdShow(); b._jdShow();
    location.replace(location.pathname + "?" + new URLSearchParams(new FormData(f)).toString());
  });

  // attendance quick buttons
  $$("[data-all-status]").forEach((b) => b.addEventListener("click", () => {
    $$(`input[type=radio][value="${b.dataset.allStatus}"]`).forEach((r) => (r.checked = true));
  }));

  // games: score from iframe
  window.addEventListener("message", async (e) => {
    if (e.origin !== location.origin || !e.data || e.data.type !== "parnian-score") return;
    const box = $("#game-result"); const url = box && box.dataset.url;
    if (!url) return;
    box.hidden = false; $("#game-score").textContent = FA(e.data.score);
    await fetch(url, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json" },
      body: JSON.stringify({ score: e.data.score }) });
  });

  // photos are shrunk on the phone before upload (max 1600 px, JPEG) — faster on mobile data; the server does the
  // same again as a safety net. Anything unusual (HEIC, GIF, small files, old browsers) is left untouched.
  async function shrink(file) {
    if (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size < 400 * 1024 || !window.createImageBitmap) return file;
    const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
    const k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    const x = c.getContext("2d"); x.fillStyle = "#fff"; x.fillRect(0, 0, c.width, c.height);
    x.drawImage(bmp, 0, 0, c.width, c.height);
    const blob = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.82));
    if (!blob || blob.size >= file.size) return file;
    return new File([blob], file.name.replace(/\.[^.]+$/, "") + ".jpg", { type: "image/jpeg", lastModified: Date.now() });
  }
  document.addEventListener("change", async (e) => {
    const inp = e.target;
    if (!(inp instanceof HTMLInputElement) || inp.type !== "file" || !inp.files || !inp.files.length || inp.dataset.shrunk) return;
    if (typeof DataTransfer === "undefined") return;
    const form = inp.form, btns = form ? form.querySelectorAll("button") : [];
    btns.forEach((b) => (b.disabled = true));
    try {
      const dt = new DataTransfer(); let changed = false;
      for (const f of inp.files) { let g = f; try { g = await shrink(f); } catch (_) {} if (g !== f) changed = true; dt.items.add(g); }
      if (changed) { inp.dataset.shrunk = "1"; inp.files = dt.files; delete inp.dataset.shrunk; }
    } finally { btns.forEach((b) => (b.disabled = false)); }
  }, true);
})();

// subject drop-downs (course catalog): show only the courses of the chosen class's grade
(function () {
  const subj = document.querySelector("select[data-course]");
  if (!subj) return;
  const cls = subj.form && subj.form.querySelector('select[name$="school_class"]');
  const all = Array.from(subj.options).map((o) => o.cloneNode(true));
  function apply(S) {
    const g = cls && cls.value && S && S.classes[cls.value] ? String(S.classes[cls.value][1]) : "";
    const cur = subj.value; subj.innerHTML = "";
    all.forEach((o) => { const gs = (o.dataset.g || "*").split(" "); if (!o.value || !g || gs.includes("*") || gs.includes(g) || o.value === cur) subj.appendChild(o.cloneNode(true)); });
    subj.value = Array.from(subj.options).some((o) => o.value === cur) ? cur : "";
  }
  if (!cls) return;
  fetch("/api/structure/", { credentials: "same-origin" }).then((r) => r.json()).then((S) => {
    cls.addEventListener("change", () => apply(S)); apply(S);
  });
})();
