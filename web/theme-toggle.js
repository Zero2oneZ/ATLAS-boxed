// nixstring theme toggle — light/dark, persisted, defaults to the OS preference.
// Also pulls the saved Theme Studio look (/api/theme/active) and applies it live.
(function () {
  const KEY = 'nixtheme';
  const root = document.documentElement;
  let VARS = null;
  function apply(t) { if (t === 'light' || t === 'dark') root.setAttribute('data-theme', t); else root.removeAttribute('data-theme'); }
  function current() {
    const stored = localStorage.getItem(KEY);
    if (stored) return stored;
    return (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
  }
  function applyVars() {
    if (!VARS) return;
    const set = (o) => { for (const k in o) root.style.setProperty(k, o[k]); };
    set(VARS.root || {});
    set(current() === 'light' ? (VARS.light || {}) : (VARS.dark || {}));
    if (VARS.bg && VARS.bg !== 'default') root.setAttribute('data-bg', VARS.bg); else root.removeAttribute('data-bg');
    // a described / generated background ships as raw CSS — inject it once
    if (VARS.customCss) {
      let s = document.getElementById('nixbg-custom');
      if (!s) { s = document.createElement('style'); s.id = 'nixbg-custom'; (document.head || document.documentElement).appendChild(s); }
      if (s.textContent !== VARS.customCss) s.textContent = VARS.customCss;
    }
  }
  apply(localStorage.getItem(KEY) || null);   // stored override; else the media query drives it
  // pull the custom theme (if any) and apply it — this is how Apply in the studio propagates everywhere
  fetch('/api/theme/active').then(r => r.json()).then(d => {
    if (d && d.custom && d.vars) { VARS = d.vars; applyVars(); }
  }).catch(() => {});
  function build() {
    // pages that don't wear theme2077 have no .theme-toggle styling — apply vars only, skip the button
    if (!document.querySelector('link[href*="theme2077"]')) return;
    if (document.querySelector('.theme-toggle')) return;
    const b = document.createElement('div');
    b.className = 'theme-toggle';
    const paint = () => { b.textContent = current() === 'light' ? '[EMOJI]' : '[EMOJI]'; b.title = 'Theme: ' + current() + ' — click to switch'; };
    paint();
    b.onclick = () => { const next = current() === 'light' ? 'dark' : 'light'; localStorage.setItem(KEY, next); apply(next); applyVars(); paint(); };
    document.body.appendChild(b);
  }
  if (document.body) build(); else document.addEventListener('DOMContentLoaded', build);
})();
