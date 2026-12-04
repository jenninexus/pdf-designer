/* Shared application identity and real Hub modes. Independent of drawer wiring. */
(function () {
  const bar = document.querySelector('.hub-bar');
  const brand = bar?.querySelector('.hub-brand');
  const nav = bar?.querySelector('.hub-nav');
  if (!brand || !nav) return;

  // Identity and mode icons are in the HTML so navigation never paints a text
  // toolbar first and replaces it after scripts/data finish loading.

  const modes = {
    '/': ['Library', 'Documents and templates', 'file-lines'],
    '/recipes': ['Recipes', 'Layout and palette templates', 'table-columns'],
    '/vault': ['Vault', 'Skills and source-backed claims', 'shield-halved'],
    '/wizard': ['Wizard', 'Create a resume workspace', 'wand-magic-sparkles']
  };
  const currentPath = location.pathname.replace(/\/$/, '') || '/';
  const key = 'pdf-designer.hub.modeLocations';
  let remembered = {};
  try {
    const stored = JSON.parse(sessionStorage.getItem(key) || '{}');
    if (stored && typeof stored === 'object' && !Array.isArray(stored)) remembered = stored;
  } catch (_) {}
  const saveLocation = () => {
    remembered[currentPath] = location.pathname + location.search + location.hash;
    try { sessionStorage.setItem(key, JSON.stringify(remembered)); } catch (_) {}
  };
  const modeLinks = document.querySelectorAll('.hub-modes a, .hub-drawer .hub-nav a');
  for (const link of modeLinks) {
    const path = new URL(link.href).pathname;
    const mode = modes[path];
    if (!mode) continue;
    link.setAttribute('aria-label', mode[0]);
    link.title = `${mode[0]} — ${mode[1]}`;
    const active = currentPath === path;
    link.classList.toggle('on', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
    // Retain a selected Library document (?doc=...) when returning from another mode.
    const saved = remembered[path];
    if (typeof saved === 'string') {
      try {
        const url = new URL(saved, location.origin);
        if (url.origin === location.origin && url.pathname === path) link.href = url.pathname + url.search + url.hash;
      } catch (_) { /* Ignore invalid saved locations without disabling navigation. */ }
    }
    link.addEventListener('click', (event) => {
      saveLocation();
      if (active && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && event.button === 0) {
        event.preventDefault();
        window.hubCloseDrawer?.();
      }
    });
  }
  // Warm the destination HTML on intent. Keep normal links, back/forward and
  // each page's existing lifecycle; never cache private API responses in storage.
  const warmed = new Set();
  const canHover = matchMedia('(hover: hover) and (pointer: fine)');
  for (const link of modeLinks) {
    const warm = () => {
      const url = new URL(link.href, location.origin);
      if (url.origin !== location.origin || !modes[url.pathname] || url.pathname === currentPath || warmed.has(url.href)) return;
      if (navigator.connection?.saveData) return;
      warmed.add(url.href);
      const hint = document.createElement('link');
      hint.rel = 'prefetch';
      hint.href = url.href;
      hint.as = 'document';
      document.head.append(hint);
    };
    link.addEventListener('pointerenter', () => { if (canHover.matches) warm(); });
    link.addEventListener('focus', warm, { once: true });
  }
  // Share one settings layout across desktop chrome and the compact drawer.
  const drawerBody = document.querySelector('.hub-drawer-body');
  const pin = bar.querySelector('.hub-bar-pin');
  function appearance(group) {
    const settings = document.createElement('div');
    settings.className = 'hub-appearance-settings';
    settings.innerHTML = `
      <p class="hub-settings-heading">Appearance</p>
      <fieldset aria-label="Hub color mode">
        <label><input type="radio" name="hub-appearance-${group}" value="dark" data-hub-appearance-choice> Dark</label>
        <label><input type="radio" name="hub-appearance-${group}" value="light" data-hub-appearance-choice> Light</label>
      </fieldset>
      <a class="hub-settings-link" href="/recipes#palettes">Document palettes</a>`;
    settings.querySelectorAll('input').forEach(input => {
      input.checked = input.value === document.documentElement.dataset.hubAppearance;
    });
    return settings;
  }
  function helpSection() {
    const section = document.createElement('div');
    section.className = 'hub-settings-section';
    section.innerHTML = `
      <p class="hub-settings-heading">Help &amp; support</p>
      <a class="hub-settings-link" href="/guide">User guide</a>
      <a class="hub-settings-link" href="https://jenninexus.com/pdf-designer-privacy" target="_blank" rel="noopener noreferrer">Contact support &amp; privacy</a>
      <a class="hub-settings-link" href="https://jenninexus.com/pdf-designer" target="_blank" rel="noopener noreferrer">Product information</a>
      <a class="hub-settings-link" href="/#hubSupport">Help in the Library</a>`;
    section.querySelector('a[href="/#hubSupport"]').addEventListener('click', () => window.hubCloseDrawer?.());
    return section;
  }
  // Restart and Close exist only in the Windows app; the desktop shell marks its user agent
  // and turns these loopback navigations into app actions (desktop/main.cjs).
  const inDesktopApp = navigator.userAgent.includes('PDFDesignerDesktop');
  function appSection() {
    const section = document.createElement('div');
    section.className = 'hub-settings-section';
    section.innerHTML = `
      <p class="hub-settings-heading">App</p>
      <button type="button" class="hub-settings-link" data-app-action="restart">Restart app</button>
      <button type="button" class="hub-settings-link" data-app-action="quit">Close app</button>`;
    section.querySelectorAll('[data-app-action]').forEach(button => {
      button.addEventListener('click', () => { location.href = `/__desktop/${button.dataset.appAction}`; });
    });
    return section;
  }
  const settingsSections = (group) => [appearance(group), helpSection(), ...(inDesktopApp ? [appSection()] : [])];
  if (drawerBody && pin) {
    const menu = document.createElement('details');
    menu.className = 'hub-more hub-settings-menu';
    const summary = document.createElement('summary');
    summary.setAttribute('aria-label', 'Settings');
    summary.title = 'Settings';
    summary.innerHTML = '<span class="hub-fa-icon fa-gear" aria-hidden="true"></span><span class="hub-fa-icon fa-chevron-down hub-chevron" aria-hidden="true"></span>';
    const panel = document.createElement('div');
    panel.className = 'hub-more-panel';
    panel.append(...settingsSections('desktop'));
    menu.append(summary, panel);
    pin.append(menu);
    const compactSettings = document.createElement('div');
    compactSettings.className = 'hub-drawer-section';
    compactSettings.append(...settingsSections('drawer'));
    drawerBody.append(compactSettings);
  }
  function showSupport() {
    const support = document.getElementById('hubSupport');
    if (!support || location.hash !== '#hubSupport') return;
    support.open = true;
    support.scrollIntoView({ block: 'nearest' });
  }
  window.addEventListener('hashchange', showSupport);
  showSupport();
  window.addEventListener('pagehide', saveLocation);
})();
