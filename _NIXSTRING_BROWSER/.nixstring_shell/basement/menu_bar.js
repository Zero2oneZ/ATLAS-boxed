/**
 * basement/menu_bar.js — menu bar layer.
 *
 * Lives in the BASEMENT. Provides browser-level menus (file, edit, view, tools).
 * Does NOT render web content.
 */
(() => {
  const MENUS = {
    'File': [
      { label: 'New Tab', shortcut: 'Ctrl+T', action: () => window.basementTabs?.create() },
      { label: 'Close Tab', shortcut: 'Ctrl+W', action: () => window.basementTabs?.close(window.basementTabs.active()) },
      { label: 'Quit', shortcut: 'Ctrl+Q', action: () => window.__atlas?.app?.quit?.() },
    ],
    'View': [
      { label: 'Reload', shortcut: 'Ctrl+R', action: () => window.nixstringRouter?.setRoute(window.__ATLAS_BROWSER?.route, false) },
      { label: 'Toggle Inspector', shortcut: 'F12', action: () => document.getElementById('bb-toggle-inspector')?.click() },
      { label: 'Toggle WebGL', action: () => document.getElementById('bb-toggle-webgl')?.click() },
    ],
    'Tools': [
      { label: 'Smart Browser', action: () => window.nixstringRouter?.setRoute('/smart') },
      { label: 'Theme Studio', action: () => window.nixstringRouter?.setRoute('/theme') },
      { label: 'MCP Console', action: () => window.dispatchEvent(new CustomEvent('basement:mcp:open')) },
    ],
  };

  function render() {
    const chrome = document.getElementById('chrome');
    if (!chrome) return;
    let bar = document.getElementById('menu-bar');
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'menu-bar';
      bar.style.cssText = `
        position:absolute;top:0;left:0;right:0;height:24px;
        display:flex;align-items:center;gap:12px;padding:0 10px;
        background:var(--bg2);border-bottom:1px solid var(--bg3);
        font-size:12px;color:var(--fg2);user-select:none;z-index:102;
      `;
      chrome.insertBefore(bar, chrome.firstChild);
    }
    bar.innerHTML = '';
    Object.entries(MENUS).forEach(([name, items]) => {
      const menuBtn = document.createElement('span');
      menuBtn.textContent = name;
      menuBtn.style.cssText = 'cursor:pointer;padding:2px 6px;border-radius:4px;';
      menuBtn.addEventListener('mouseenter', () => showDropdown(menuBtn, items));
      bar.appendChild(menuBtn);
    });
  }

  function showDropdown(anchor, items) {
    document.querySelectorAll('.menu-dropdown').forEach((d) => d.remove());
    const dd = document.createElement('div');
    dd.className = 'menu-dropdown';
    dd.style.cssText = `
      position:absolute;top:24px;left:${anchor.offsetLeft}px;z-index:103;
      background:var(--bg2);border:1px solid var(--bg3);border-radius:4px;
      padding:4px 0;min-width:140px;box-shadow:0 4px 12px rgba(0,0,0,.3);
    `;
    items.forEach((item) => {
      const row = document.createElement('div');
      row.textContent = `${item.label} ${item.shortcut ? '   ' + item.shortcut : ''}`;
      row.style.cssText = 'padding:6px 12px;cursor:pointer;font-size:12px;color:var(--fg);white-space:pre;';
      row.addEventListener('click', () => { item.action(); dd.remove(); });
      row.addEventListener('mouseenter', () => row.style.background = 'var(--bg3)');
      row.addEventListener('mouseleave', () => row.style.background = 'transparent');
      dd.appendChild(row);
    });
    anchor.parentElement.appendChild(dd);
    const close = () => dd.remove();
    anchor.addEventListener('mouseleave', close, { once: true });
    dd.addEventListener('mouseleave', close, { once: true });
  }

  document.addEventListener('DOMContentLoaded', render);

  window.basementMenu = {
    menus: () => ({ ...MENUS }),
  };
})();
