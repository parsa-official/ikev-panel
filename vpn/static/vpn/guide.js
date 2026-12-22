// Public setup guide (/g): device tabs, sub-tabs, picture carousels (swipe, arrows, dots), full-screen view.
(function () {
  'use strict';
  function openTab(key) {
    document.querySelectorAll('[data-gtab]').forEach(function (b) {
      var on = b.getAttribute('data-gtab') === key;
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    document.querySelectorAll('.gpane').forEach(function (p) { p.classList.toggle('on', p.id === 'g-' + key); });
    try { history.replaceState(null, '', location.pathname + '?d=' + key); } catch (err) { /* old browsers */ }
    document.querySelectorAll('#g-' + key + ' [data-carousel]').forEach(update);
  }
  function openSub(value) {  // value = "<tab>-<sub>"
    var pane = document.getElementById('gs-' + value);
    if (!pane) return;
    var box = pane.closest('.gpane');
    box.querySelectorAll('[data-gsub]').forEach(function (b) { b.classList.toggle('on', b.getAttribute('data-gsub') === value); });
    box.querySelectorAll('.gsubpane').forEach(function (p) { p.classList.toggle('on', p === pane); });
    pane.querySelectorAll('[data-carousel]').forEach(update);
  }
  document.addEventListener('click', function (e) {
    var t = e.target.closest('[data-gtab]');
    if (t) { openTab(t.getAttribute('data-gtab')); return; }
    var s = e.target.closest('[data-gsub]');
    if (s) openSub(s.getAttribute('data-gsub'));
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
    var sl = list[i];
    track.scrollBy({ left: sl.getBoundingClientRect().left - track.getBoundingClientRect().left, behavior: 'smooth' });
  }
  function update(car) {
    var i = current(car), n = slides(car).length;
    car.querySelectorAll('[data-dot]').forEach(function (d, j) { d.classList.toggle('on', j === i); d.setAttribute('aria-current', j === i ? 'true' : 'false'); });
    var prev = car.querySelector('[data-step="-1"]'), next = car.querySelector('[data-step="1"]');
    if (prev) prev.disabled = i === 0;
    if (next) next.disabled = i === n - 1;
  }
  document.querySelectorAll('[data-carousel]').forEach(function (car) {
    var track = car.querySelector('.gtrack');
    var timer = null;
    track.addEventListener('scroll', function () { clearTimeout(timer); timer = setTimeout(function () { update(car); }, 60); }, { passive: true });
    car.addEventListener('click', function (e) {
      var step = e.target.closest('[data-step]');
      if (step) {
        // "next" moves in the reading direction (to the left in Persian)
        go(car, current(car) + Number(step.getAttribute('data-step')));
        return;
      }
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
      dialog.querySelector('img').src = img.getAttribute('data-full');
      dialog.querySelector('img').alt = (img.querySelector('img') || {}).alt || '';
      if (dialog.showModal) dialog.showModal(); else window.open(img.getAttribute('data-full'), '_blank');
      return;
    }
    if (dialog && (e.target === dialog || e.target.closest('[data-close]'))) dialog.close();
  });
})();
