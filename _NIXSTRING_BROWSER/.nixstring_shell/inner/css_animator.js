/**
 * inner/css_animator.js — CSS variable animator for rendered content.
 *
 * Lives in the INNER layer. Tweaks CSS custom properties on the rendered DOM
 * without touching the basement chrome.
 */
(() => {
  function setVar(name, value, scope = document.documentElement) {
    scope.style.setProperty(name, value);
  }

  function getVar(name, scope = document.documentElement) {
    return getComputedStyle(scope).getPropertyValue(name).trim();
  }

  function transitionVar(name, from, to, duration = 300, scope = document.documentElement) {
    setVar(name, from, scope);
    requestAnimationFrame(() => {
      scope.style.setProperty('transition', `${name} ${duration}ms ease`);
      setVar(name, to, scope);
      setTimeout(() => scope.style.removeProperty('transition'), duration);
    });
  }

  function applyThemeVars(vars, scope = document.documentElement) {
    for (const [k, v] of Object.entries(vars)) {
      setVar(`--${k}`, v, scope);
    }
  }

  window.innerCssAnimator = {
    setVar,
    getVar,
    transitionVar,
    applyThemeVars,
  };
})();
