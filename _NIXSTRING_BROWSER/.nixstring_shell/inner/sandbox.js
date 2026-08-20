/**
 * inner/sandbox.js — content sandbox policy.
 *
 * Lives in the INNER layer. Sanitizes rendered HTML before it reaches the DOM.
 * The BASEMENT never runs untrusted content directly.
 *
 * This is the LAW-0 gate for content: every inner-layer innerHTML sink MUST
 * route through sanitize() before insertion.
 */
(() => {
  // Tags that carry active content or can load external resources.
  const BLOCKED_TAGS = ['script', 'iframe', 'object', 'embed', 'applet',
    'link', 'meta', 'base', 'form', 'style', 'template', 'xml', 'frame', 'frameset'];
  // URL protocols considered safe for href/src/srcset/xlink:href.
  const SAFE_PROTOCOLS = ['http:', 'https:', 'atlas:', 'nixstring:', 'data:', 'blob:', 'mailto:', 'tel:', 'file:'];

  function isSafeUrl(value) {
    if (value == null) return true;
    const v = String(value).trim();
    if (!v) return true;
    if (/^javascript:/i.test(v) || /^vbscript:/i.test(v)) return false;
    // data: URLs are only safe for non-executable types (no text/html, no svg with script).
    if (/^data:/i.test(v) && /^data:text\/html|^data:image\/svg/i.test(v)) return false;
    try {
      const u = new URL(v, window.location.href);
      return SAFE_PROTOCOLS.includes(u.protocol);
    } catch {
      // Relative URLs, fragments, and bare strings without a scheme are safe.
      return !/^[a-z][a-z0-9+.-]*:/i.test(v);
    }
  }

  function stripAttrs(el) {
    // Remove every on* event-handler attribute and unsafe URL attributes.
    for (const attr of [...(el.attributes || [])]) {
      const n = attr.name.toLowerCase();
      if (n.startsWith('on')) { el.removeAttribute(attr.name); continue; }
      if (n === 'href' || n === 'src' || n === 'xlink:href' || n === 'srcset' || n === 'formaction') {
        if (!isSafeUrl(attr.value)) el.removeAttribute(attr.name);
        continue;
      }
      if (n === 'style' && /expression\s*\(|javascript:|@import|\\]/i.test(attr.value)) {
        el.removeAttribute(attr.name);
      }
    }
  }

  function sanitize(html) {
    if (html == null) return '';
    const parser = new DOMParser();
    const doc = parser.parseFromString(String(html), 'text/html');
    // Drop dangerous tags entirely.
    BLOCKED_TAGS.forEach((tag) => {
      doc.querySelectorAll(tag).forEach((el) => el.remove());
    });
    // <template> content is not reached by querySelectorAll on the document,
    // so sanitize its shadow content explicitly.
    doc.querySelectorAll('template').forEach((t) => {
      t.content.querySelectorAll('*').forEach(stripAttrs);
    });
    // Strip active attributes from every remaining element.
    doc.querySelectorAll('*').forEach(stripAttrs);
    return doc.body ? doc.body.innerHTML : '';
  }

  // Escape a CSS custom-property value so it cannot break out of a `:root { }` block.
  function safeCssValue(v) {
    return String(v == null ? '' : v).replace(/[;{}<>]/g, '').trim();
  }
  // A custom-property key must be a bare identifier.
  function safeCssKey(k) {
    return String(k == null ? '' : k).replace(/[^a-zA-Z0-9_-]/g, '');
  }

  window.innerSandbox = {
    sanitize,
    isSafeUrl,
    safeCssValue,
    safeCssKey,
  };
})();