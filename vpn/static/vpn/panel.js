/* Small vanilla helpers for the panel. htmx does the partial page updates. No CDN, no build step. */
(function () {
  "use strict";
  var doc = document, root = doc.documentElement;

  /* ---------------------------------------------------------------- strings in the active language (from the page) */
  var I18N = {};
  try { I18N = JSON.parse((doc.getElementById("i18n-catalog") || {}).textContent || "{}"); } catch (e) {}
  function t(key, fallback) { return I18N[key] || fallback || key; }

  /* ---------------------------------------------------------------- theme */
  function setTheme(v) {
    root.dataset.theme = v;
    try { localStorage.setItem("theme", v); } catch (e) {}
    var meta = doc.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = v === "dark" ? "#121a2a" : "#0f766e";
  }
  doc.addEventListener("click", function (e) {
    if (e.target.closest("[data-theme-toggle]")) setTheme(root.dataset.theme === "dark" ? "light" : "dark");
  });

  /* ---------------------------------------------------------------- toasts */
  function toast(message, level) {
    var box = doc.getElementById("toasts");
    if (!box || !message) return;
    var el = doc.createElement("div");
    el.className = "toast " + (level && level !== "ok" ? level : "");
    el.setAttribute("role", "status");
    el.textContent = message;
    box.appendChild(el);
    setTimeout(function () { el.classList.add("out"); setTimeout(function () { el.remove(); }, 300); }, level === "error" ? 6000 : 3500);
  }
  window.PanelUI = { toast: toast, t: t };
  doc.body.addEventListener("toast", function (e) { var d = e.detail || {}; toast(d.message || d.value, d.level); });
  try {
    var msgs = JSON.parse((doc.getElementById("django-messages") || {}).textContent || "[]");
    msgs.forEach(function (m) { toast(m.message, m.level); });
  } catch (e) {}

  /* ---------------------------------------------------------------- bottom sheet (modal on desktop) */
  var sheet = doc.getElementById("sheet");
  function openSheet() { if (sheet) { sheet.hidden = false; doc.body.style.overflow = "hidden"; } }
  function closeSheet() { if (sheet) { sheet.hidden = true; doc.body.style.overflow = ""; var b = doc.getElementById("sheet-body"); if (b) b.innerHTML = ""; } }
  doc.body.addEventListener("htmx:afterSwap", function (e) {
    if (e.detail.target && e.detail.target.id === "sheet-body") openSheet();
  });
  doc.body.addEventListener("closeSheet", closeSheet);

  /* ---------------------------------------------------------------- the "..." actions menu
     Its list is position: fixed, so no table or card can clip it. It is placed under the button (or above when there is no
     room below), lines its inline-end edge up with the button, and stays inside the screen. */
  function placeMenu(details) {
    var list = details.querySelector(".menu-list");
    var btn = details.querySelector("summary");
    if (!list || !btn) return;
    list.classList.remove("placed");
    list.style.top = "0px"; list.style.insetInlineStart = "auto"; list.style.left = "0px"; list.style.right = "auto";
    var r = btn.getBoundingClientRect(), w = list.offsetWidth, h = list.offsetHeight;
    var nav = doc.querySelector(".bottomnav");
    var navH = nav && getComputedStyle(nav).display !== "none" ? nav.offsetHeight : 0;   // the phone's bottom bar is the screen's real bottom
    var vw = root.clientWidth, vh = window.innerHeight - navH, gap = 6, edge = 8;
    var top = r.bottom + gap;
    if (top + h > vh - edge) top = r.top - h - gap;          // flip up near the bottom of the screen
    if (top < edge) top = Math.max(edge, vh - h - edge);     // still no room: stay inside, the list scrolls
    var rtl = getComputedStyle(root).direction === "rtl";
    var left = rtl ? r.left : r.right - w;                   // inline-end edge of the button
    left = Math.min(Math.max(edge, left), vw - w - edge);
    list.style.top = Math.round(top) + "px";
    list.style.left = Math.round(left) + "px";
    list.classList.add("placed");
  }
  function closeMenus(except) {
    doc.querySelectorAll("details.menu[open]").forEach(function (d) { if (d !== except) d.open = false; });
  }
  doc.addEventListener("toggle", function (e) {
    var d = e.target;
    if (d && d.matches && d.matches("details.menu")) {
      if (d.open) { closeMenus(d); placeMenu(d); } else { var l = d.querySelector(".menu-list"); if (l) l.classList.remove("placed"); }
    }
  }, true);
  // A phone's address bar showing or hiding changes the window height and fires resize/scroll: that must not close the menu.
  // It closes when the screen really changes shape or the page really moves.
  var menuAt = { width: root.clientWidth, scrollY: 0, time: 0 };
  function rememberOpening() { menuAt = { width: root.clientWidth, scrollY: window.scrollY, time: Date.now() }; }
  // noted on the click itself: the browser reports the details' "toggle" a moment later, after scroll events from the click
  doc.addEventListener("click", function (e) { if (e.target.closest && e.target.closest("details.menu > summary")) rememberOpening(); }, true);
  window.addEventListener("resize", function () { if (root.clientWidth !== menuAt.width) closeMenus(); });
  window.addEventListener("scroll", function (e) {
    if (e.target && e.target.closest && e.target.closest(".menu-list")) return;   // the list scrolling itself
    if (Date.now() - menuAt.time < 500) return;                                   // settling right after it opened
    if (Math.abs(window.scrollY - menuAt.scrollY) > 24) closeMenus();
  }, true);

  doc.addEventListener("click", function (e) {
    if (e.target.closest("[data-sheet-close]")) closeSheet();
    var item = e.target.closest(".menu-list button, .menu-list a");
    if (item) { var d = item.closest("details"); if (d) d.open = false; }
    var openOne = e.target.closest("details.menu");
    closeMenus(openOne);                                     // a click outside closes any open menu
    var more = e.target.closest("[data-more]");
    var panel = doc.getElementById("more-menu");
    if (panel) {
      if (more) { panel.hidden = !panel.hidden; more.setAttribute("aria-expanded", String(!panel.hidden)); }
      else if (!e.target.closest("#more-menu")) { panel.hidden = true; var m = doc.querySelector("[data-more]"); if (m) m.setAttribute("aria-expanded", "false"); }
    }
  });
  doc.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    closeSheet(); closeMenus();
    var panel = doc.getElementById("more-menu"); if (panel) panel.hidden = true;
  });

  /* ---------------------------------------------------------------- copy / reveal */
  function copy(text, done) {
    function ok() { toast(t("copied", "Copied"), "ok"); if (done) done(); }
    function fallback() {
      var ta = doc.createElement("textarea");
      ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      doc.body.appendChild(ta); ta.select();
      try { doc.execCommand("copy"); ok(); } catch (err) { toast(t("copy_failed", "Copy failed"), "error"); }
      doc.body.removeChild(ta);
    }
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(ok, fallback); } else { fallback(); }
  }
  doc.addEventListener("click", function (e) {
    var lit = e.target.closest("[data-copy-text]");
    if (lit) { copy(lit.getAttribute("data-copy-text")); return; }
    var b = e.target.closest("[data-copy]");
    if (b) {
      var el = doc.querySelector(b.getAttribute("data-copy"));
      if (el) copy(el.tagName === "TEXTAREA" || el.tagName === "INPUT" ? el.value : el.textContent);
      return;
    }
    var r = e.target.closest("[data-reveal]");
    if (r) {
      var target = doc.querySelector(r.getAttribute("data-reveal"));
      var shown = target.dataset.shown === "1";
      target.textContent = shown ? "••••••••" : target.dataset.secret;
      target.dataset.shown = shown ? "0" : "1";
      r.textContent = shown ? t("show", "Show") : t("hide", "Hide");
    }
    var tab = e.target.closest("[data-pane]");
    if (tab) {
      var card = tab.closest(".delivery");
      card.querySelectorAll(".dtabs button").forEach(function (x) { x.classList.toggle("on", x === tab); });
      card.querySelectorAll(".dpane").forEach(function (p) { p.classList.toggle("on", p.id === tab.getAttribute("data-pane")); });
    }
  });

  /* ---------------------------------------------------------------- preset chips, usernames, login type */
  function setValue(input, value) {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }
  doc.addEventListener("click", function (e) {
    var c = e.target.closest("[data-chip]");
    if (c) { var input = doc.querySelector(c.getAttribute("data-chip")); if (input) setValue(input, c.getAttribute("data-value")); }
    var rn = e.target.closest("[data-random-name]");
    if (rn) {
      var field = doc.querySelector(rn.getAttribute("data-random-name"));
      var a = "abcdefghjkmnpqrstuvwxyz23456789", bytes = new Uint8Array(6), out = "u";
      (window.crypto || window.msCrypto).getRandomValues(bytes);
      for (var i = 0; i < bytes.length; i++) out += a[bytes[i] % a.length];
      setValue(field, out);
    }
    var nn = e.target.closest("[data-next-name]");
    if (nn) {
      var target = doc.querySelector(nn.getAttribute("data-next-name"));
      nn.classList.add("loading");
      fetch(nn.getAttribute("data-url"), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
        .then(function (name) { setValue(target, name.trim()); })
        .catch(function () { toast(t("invalid_response", "Could not load the next name"), "error"); })
        .then(function () { nn.classList.remove("loading"); });
    }
  });
  doc.addEventListener("input", function (e) {
    var input = e.target;
    if (!input.id) return;
    doc.querySelectorAll('[data-chip="#' + input.id + '"]').forEach(function (c) {
      c.classList.toggle("on", c.getAttribute("data-value") === input.value);
    });
  });
  function syncLoginType(scope) {
    var row = (scope || doc).querySelector("#password-row");
    var checked = (scope || doc).querySelector("input[name=login_type]:checked");
    if (row && checked) row.hidden = checked.value === "cert";
  }
  doc.addEventListener("change", function (e) { if (e.target.name === "login_type") syncLoginType(e.target.form); });
  doc.body.addEventListener("htmx:afterSwap", function (e) { syncLoginType(e.detail.target); });
  syncLoginType(doc);

  /* ---------------------------------------------------------------- forms: confirm first, and a loading state */
  doc.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute && e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) { e.preventDefault(); return; }
    if (e.target.hasAttribute("hx-post") || e.defaultPrevented) return;
    var b = e.target.querySelector('button[type=submit], button:not([type])');
    if (b) setTimeout(function () { b.classList.add("loading"); }, 0);
  });

  /* ---------------------------------------------------------------- settings: show the new panel URL before applying */
  var access = doc.getElementById("access-form");
  if (access) {
    var out = doc.getElementById("new-url");
    var calc = function () {
      var port = access.querySelector("[name=port]").value || access.dataset.port;
      var host = (access.querySelector("[name=address]").value || "").trim() || access.dataset.host;
      var url = access.dataset.scheme + "://" + host + ":" + port + "/";
      out.textContent = url;
      return url;
    };
    access.addEventListener("input", calc); calc();
    access.addEventListener("submit", function (e) {
      if (!window.confirm(t("apply_access", "After applying, the panel restarts and you must open this address:") + "\n\n" + calc() + "\n\n" + t("are_you_sure", "Are you sure?"))) e.preventDefault();
    });
  }

  /* ---------------------------------------------------------------- PWA: cache static files only */
  if ("serviceWorker" in navigator && doc.body.dataset.sw && window.isSecureContext) {
    navigator.serviceWorker.register(doc.body.dataset.sw, { scope: doc.body.dataset.swScope || "/" }).catch(function () {});
  }
})();
