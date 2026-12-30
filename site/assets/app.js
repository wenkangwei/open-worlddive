'use strict';

/* Mobile nav */
(function () {
  const btn = document.getElementById('menuBtn');
  const links = document.getElementById('navLinks');
  if (!btn || !links) return;
  btn.addEventListener('click', () => {
    const open = links.classList.toggle('open');
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  });
  links.addEventListener('click', (ev) => {
    if (ev.target.closest('a')) {
      links.classList.remove('open');
      btn.setAttribute('aria-expanded', 'false');
    }
  });
})();

/* Reveal on scroll */
(function () {
  const els = Array.from(document.querySelectorAll('.reveal'));
  if (!els.length) return;
  if (!('IntersectionObserver' in window)) {
    els.forEach((el) => el.classList.add('in'));
    return;
  }
  const io = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('in');
        io.unobserve(entry.target);
      }
    });
  }, { threshold: 0.12, rootMargin: '0px 0px -6% 0px' });
  els.forEach((el, i) => {
    el.style.transitionDelay = Math.min(i % 4, 3) * 70 + 'ms';
    io.observe(el);
  });
})();

/* Hero phone screenshot carousel */
(function () {
  const shots = Array.from(document.querySelectorAll('#phoneScreen .shot'));
  if (shots.length < 2) return;
  const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce) return;
  let i = 0;
  setInterval(() => {
    shots[i].classList.remove('active');
    i = (i + 1) % shots.length;
    shots[i].classList.add('active');
  }, 3800);
})();

/* Copy button */
(function () {
  const btn = document.getElementById('copyBtn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    const text = btn.dataset.copy || '';
    const label = btn.dataset.label || 'Copy';
    const copied = btn.dataset.copied || 'Copied';
    let ok = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch (_) { /* fallback below */ }
    if (!ok) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
      document.body.removeChild(ta);
    }
    btn.textContent = ok ? copied : label;
    setTimeout(() => { btn.textContent = label; }, 1600);
  });
})();

/* Subtle starfield behind everything */
(function () {
  const canvas = document.getElementById('starfield');
  if (!canvas) return;
  const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  let w = 0, h = 0, dpr = 1;
  const stars = [];
  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = canvas.clientWidth;
    h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const count = Math.max(45, Math.min(130, Math.round((w * h) / 16000)));
    stars.length = 0;
    for (let i = 0; i < count; i++) {
      stars.push({
        x: Math.random() * w,
        y: Math.random() * h,
        r: Math.random() * 1.25 + 0.3,
        a: Math.random() * 0.55 + 0.12,
        vx: (Math.random() - 0.5) * 0.06,
        vy: (Math.random() - 0.5) * 0.06,
        c: Math.random() < 0.2 ? '185,140,255' : (Math.random() < 0.35 ? '79,209,197' : '190,215,240'),
      });
    }
  }
  function frame() {
    ctx.clearRect(0, 0, w, h);
    for (const s of stars) {
      s.x += s.vx; s.y += s.vy;
      if (s.x < -2) s.x = w + 2;
      if (s.x > w + 2) s.x = -2;
      if (s.y < -2) s.y = h + 2;
      if (s.y > h + 2) s.y = -2;
      ctx.beginPath();
      ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(' + s.c + ',' + s.a + ')';
      ctx.fill();
    }
    if (!reduce) requestAnimationFrame(frame);
  }
  window.addEventListener('resize', resize);
  resize();
  frame();
})();

// Visit counter: one hit per browser session, shown in the footer when the
// counter API is reachable (local static preview stays silent).
(function () {
  var el = document.getElementById('visit-counter');
  if (!el) return;
  var KEY = 'au_visit_counted';
  var counted = false;
  try { counted = sessionStorage.getItem(KEY) === '1'; } catch (e) {}
  var endpoint = counted ? '/api/visits' : '/api/visits/hit';
  var opts = { cache: 'no-store' };
  if (!counted) { opts.method = 'POST'; }
  fetch(endpoint, opts)
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (d) {
      if (!d || typeof d.visits !== 'number') return;
      el.textContent = el.dataset.template.replace('{n}', d.visits.toLocaleString('en-US'));
      el.hidden = false;
      if (!counted) { try { sessionStorage.setItem(KEY, '1'); } catch (e) {} }
    })
    .catch(function () {});
})();
