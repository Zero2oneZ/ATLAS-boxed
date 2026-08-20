"""payloads — the runtime scripts injected into a page, keyed by profile.

Every payload is wrapped in a <script data-atlas="atlas:dom_inject" ...> tag so
the rewriter can find and remove it, making injection idempotent.

Profiles:
  manifest  layers emerge from z-depth on scroll (the original thesis)
  probe     read-only inspector: outline the CL layer, hover to read its data
  bare      no runtime at all — CL attributes only
"""
from __future__ import annotations

from .rewriter import MARKER

_MANIFEST = r"""
/* ATLAS dom_inject :: manifest — layers emerge from depth */
(function () {
  'use strict';
  var CONTAINER_ID = 'atlas-dom-inject-container';
  if (document.getElementById(CONTAINER_ID)) return;

  var wrapper = document.createElement('div');
  wrapper.id = CONTAINER_ID;
  wrapper.style.cssText = 'position:relative;perspective:1200px;perspective-origin:50% 0%;overflow-x:hidden;';
  var body = document.body;
  while (body.firstChild) wrapper.appendChild(body.firstChild);
  body.appendChild(wrapper);

  var nodes = Array.prototype.slice.call(document.querySelectorAll('[data-cl="manifest"]'));
  var roles = nodes.map(function (n) { return n.dataset.clRole; })
                   .filter(function (r, i, a) { return r && a.indexOf(r) === i; });

  nodes.forEach(function (el, i) {
    var z = parseInt(el.dataset.clZ || '0', 10);
    var depth = parseInt(el.dataset.clDepth || '0', 10);
    var color = el.dataset.clColor || 'oklch(0.82 0.05 200)';

    el.style.transition = 'transform .8s cubic-bezier(.22,1,.36,1), opacity .8s ease, box-shadow 1s ease';
    el.style.transform = 'translateZ(' + (-z) + 'px) scale(' + (1 - z / 3000) + ')';
    el.style.opacity = '0';
    el.style.boxShadow = '0 ' + (depth * 2) + 'px ' + (depth * 8) + 'px -4px ' + color;
    el.style.transformStyle = 'preserve-3d';

    var obs = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        setTimeout(function () {
          entry.target.style.transform = 'translateZ(0px) scale(1)';
          entry.target.style.opacity = '1';
          entry.target.dataset.clManifested = 'true';
        }, Math.min(i * 40, 1200));
        obs.unobserve(entry.target);
      });
    }, { threshold: 0.05 });
    obs.observe(el);
  });

  window.atlasDomInject = {
    profile: 'manifest',
    nodes: nodes,
    roles: function () { return roles; },
    filter: function (role) {
      nodes.forEach(function (n) {
        n.style.display = (role === 'all' || n.dataset.clRole === role) ? '' : 'none';
      });
    },
    reanimate: function () {
      nodes.forEach(function (n, i) {
        var z = parseInt(n.dataset.clZ || '0', 10);
        n.style.opacity = '0';
        n.style.transform = 'translateZ(' + (-z) + 'px) scale(' + (1 - z / 3000) + ')';
        setTimeout(function () {
          n.style.transform = 'translateZ(0px) scale(1)';
          n.style.opacity = '1';
        }, Math.min(i * 40, 1200));
      });
    },
    state: function () {
      var done = nodes.filter(function (n) { return n.dataset.clManifested === 'true'; });
      return done.length + '/' + nodes.length;
    }
  };
  console.log('[atlas dom_inject:manifest] ' + nodes.length + ' nodes. atlasDomInject.filter("form") / .reanimate()');
})();
"""

_PROBE = r"""
/* ATLAS dom_inject :: probe — read-only CL inspector, mutates nothing else */
(function () {
  'use strict';
  if (window.atlasDomInject && window.atlasDomInject.profile === 'probe') return;

  var nodes = Array.prototype.slice.call(document.querySelectorAll('[data-cl="manifest"]'));
  var style = document.createElement('style');
  style.setAttribute('data-atlas', 'ATLAS_MARKER');
  style.textContent =
    '[data-cl="manifest"].atlas-probe-on{outline:1px solid var(--atlas-cl-color,#0ff);outline-offset:-1px}' +
    '#atlas-probe-hud{position:fixed;z-index:2147483647;right:8px;bottom:8px;max-width:340px;' +
    'font:11px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;background:#0b0f14ee;color:#cfe;' +
    'border:1px solid #2a3a4a;border-radius:6px;padding:8px 10px;white-space:pre-wrap}' +
    '#atlas-probe-hud b{color:#7fd}';
  document.head.appendChild(style);

  var hud = document.createElement('div');
  hud.id = 'atlas-probe-hud';
  hud.setAttribute('data-atlas', 'ATLAS_MARKER');
  document.body.appendChild(hud);

  var counts = {};
  nodes.forEach(function (n) {
    n.style.setProperty('--atlas-cl-color', n.dataset.clColor || '#0ff');
    var r = n.dataset.clRole || 'default';
    counts[r] = (counts[r] || 0) + 1;
  });

  function summary() {
    return '[atlas probe] ' + nodes.length + ' nodes\n' +
      Object.keys(counts).sort().map(function (k) { return '  ' + k + ' ' + counts[k]; }).join('\n');
  }
  hud.textContent = summary() + '\n\nhover an element · atlasDomInject.outline()';

  document.addEventListener('mouseover', function (e) {
    var el = e.target.closest ? e.target.closest('[data-cl="manifest"]') : null;
    if (!el) return;
    hud.textContent =
      '<' + el.dataset.clTag + '> ' + el.dataset.clRole + '\n' +
      'cid   ' + el.dataset.clCid + '\n' +
      'depth ' + el.dataset.clDepth + '  z ' + el.dataset.clZ + '\n' +
      'color ' + el.dataset.clColor + '\n' +
      (el.id ? 'id    ' + el.id + '\n' : '') +
      (el.className && typeof el.className === 'string' ? 'class ' + el.className.slice(0, 80) + '\n' : '');
  }, true);

  var on = false;
  window.atlasDomInject = {
    profile: 'probe',
    nodes: nodes,
    counts: counts,
    outline: function () {
      on = !on;
      nodes.forEach(function (n) { n.classList.toggle('atlas-probe-on', on); });
      return on;
    },
    summary: summary
  };
  console.log(summary());
})();
""".replace("ATLAS_MARKER", MARKER)

_PAYLOADS = {
    "manifest": _MANIFEST,
    "probe": _PROBE,
    "bare": None,
}

PROFILES = tuple(_PAYLOADS)

PROFILE_HELP = {
    "manifest": "layers emerge from z-depth on scroll (animated)",
    "probe":    "read-only CL inspector: outline toggle + hover HUD",
    "bare":     "CL attributes only, no runtime script",
}


def script_for(profile: str) -> str:
    """Return the full <script> tag for a profile, or '' for 'bare'."""
    if profile not in _PAYLOADS:
        raise KeyError(f"unknown profile {profile!r}; choose from {', '.join(PROFILES)}")
    body = _PAYLOADS[profile]
    if body is None:
        return ""
    # No newlines outside the tag: whitespace around it would survive stripping
    # and accumulate on every re-injection, breaking byte-level idempotency.
    return (
        f'<script data-atlas="{MARKER}" data-atlas-profile="{profile}" '
        f'type="text/javascript">{body}</script>'
    )
