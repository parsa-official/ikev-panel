// Setup page (/i/<token> and /g): the device the page is for (from the User-Agent, plus iPadOS that says "Macintosh"),
// the «Not your device?» switch, platform tabs, "copy this page's link", picture carousels and the full-screen view.
(function () {
  'use strict';
  var root = document.querySelector('.su');
  var tabs = document.querySelector('[data-tabs]');
  var sw = document.querySelector('[data-switch]');

  function show(key) {
    document.querySelectorAll('[data-ptab]').forEach(function (b) {
      var on = b.getAttribute('data-ptab') === key;
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    document.querySelectorAll('.su-pane').forEach(function (p) { p.classList.toggle('on', p.getAttribute('data-pane') === key); });
    document.querySelectorAll('#su-' + key + ' [data-carousel]').forEach(update);
  }
  function showTabs() {
    if (tabs) tabs.hidden = false;
    if (sw) sw.hidden = true;
  }

  // iPadOS asks for desktop pages and says "Macintosh"; a Mac has no touch screen
  if (root && !root.getAttribute('data-shown') && /Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1) {
    root.setAttribute('data-shown', 'ios');
    if (tabs) tabs.hidden = true;
    if (sw) sw.hidden = false;
    show('ios');
  }

  document.addEventListener('click', function (e) {
    var t = e.target.closest('[data-ptab]');
    if (t) { show(t.getAttribute('data-ptab')); return; }
    if (e.target.closest('[data-show-tabs]')) { showTabs(); return; }
  });
  // "Copy link" copies this page's address (panel.js copies anything with data-copy-text)
  document.querySelectorAll('[data-copy-page]').forEach(function (b) { b.setAttribute('data-copy-text', location.href); });
  document.querySelectorAll('details.su-other').forEach(function (d) {
    d.addEventListener('toggle', function () { d.querySelectorAll('[data-carousel]').forEach(update); });
  });

  // carousels: native horizontal scroll with snapping (swipe), plus arrows and dots
  function slides(car) { return car.querySelectorAll('.gslide'); }
  function current(car) {
    var track = car.querySelector('.gtrack');
    var mid = track.getBoundingClientRect().left + track.clientWidth / 2;
    var best = 0, dist = Infinity;
    slides(car).forEach(function (sl, i) {
      var r = sl.getBoundingClientRect();
      var d = Math.abs(r.left + r.width / 2 - mid);
      if (d < dist) { dist = d; best = i; }
    });
    return best;
  }
  function go(car, i) {
    var list = slides(car);
    i = Math.max(0, Math.min(list.length - 1, i));
    var track = car.querySelector('.gtrack');
    track.scrollBy({ left: list[i].getBoundingClientRect().left - track.getBoundingClientRect().left, behavior: 'smooth' });
  }
  function update(car) {
    var i = current(car), n = slides(car).length;
    car.querySelectorAll('[data-dot]').forEach(function (d, j) { d.classList.toggle('on', j === i); d.setAttribute('aria-current', j === i ? 'true' : 'false'); });
    var prev = car.querySelector('[data-step="-1"]'), next = car.querySelector('[data-step="1"]');
    if (prev) prev.hidden = i === 0;  // no arrow at the ends
    if (next) next.hidden = i === n - 1;
  }
  document.querySelectorAll('[data-carousel]').forEach(function (car) {
    var track = car.querySelector('.gtrack');
    var timer = null;
    track.addEventListener('scroll', function () { clearTimeout(timer); timer = setTimeout(function () { update(car); }, 60); }, { passive: true });
    car.addEventListener('click', function (e) {
      var step = e.target.closest('[data-step]');
      if (step) { go(car, current(car) + Number(step.getAttribute('data-step'))); return; }
      var dot = e.target.closest('[data-dot]');
      if (dot) go(car, Number(dot.getAttribute('data-dot')));
    });
    track.addEventListener('keydown', function (e) {
      var rtl = getComputedStyle(track).direction === 'rtl';
      if (e.key === 'ArrowRight') { go(car, current(car) + (rtl ? -1 : 1)); e.preventDefault(); }
      if (e.key === 'ArrowLeft') { go(car, current(car) + (rtl ? 1 : -1)); e.preventDefault(); }
    });
    update(car);
  });

  // full screen
  var dialog = document.getElementById('gfull');
  document.addEventListener('click', function (e) {
    var img = e.target.closest('[data-full]');
    if (img && dialog) {
      dialog.classList.remove('zoomed');
      dialog.querySelector('img').src = img.getAttribute('data-full');
      dialog.querySelector('img').alt = (img.querySelector('img') || {}).alt || '';
      if (dialog.showModal) dialog.showModal(); else window.open(img.getAttribute('data-full'), '_blank');
      return;
    }
    if (dialog && e.target === dialog.querySelector('img')) { dialog.classList.toggle('zoomed'); return; }
    if (dialog && (e.target === dialog || e.target.closest('[data-close]'))) dialog.close();
  });
})();
