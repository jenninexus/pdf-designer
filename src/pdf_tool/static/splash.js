/* Welcome remains visible until an action dismisses it. */
(function () {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  const fineHover = window.matchMedia('(any-hover: hover) and (any-pointer: fine)');
  for (const surface of document.querySelectorAll('#hubSplash, [data-pointer-light]')) {
    surface.addEventListener('pointermove', event => {
      if (!fineHover.matches || reduced.matches || event.pointerType !== 'mouse') return;
      const box = surface.getBoundingClientRect();
      surface.style.setProperty('--light-x', `${event.clientX - box.left}px`);
      surface.style.setProperty('--light-y', `${event.clientY - box.top}px`);
      surface.classList.add('has-pointer-light');
      if (surface.id === 'hubSplash') {
        // -0.5 to 0.5 from centre drives the crystal tilt and glass-page parallax.
        surface.style.setProperty('--px', ((event.clientX - box.left) / box.width - 0.5).toFixed(3));
        surface.style.setProperty('--py', ((event.clientY - box.top) / box.height - 0.5).toFixed(3));
      }
    }, { passive: true });
    surface.addEventListener('pointerleave', () => {
      surface.classList.remove('has-pointer-light');
      surface.style.removeProperty('--px');
      surface.style.removeProperty('--py');
    });
  }
  const splash = document.getElementById('hubSplash');
  if (!splash) return;
  if (document.documentElement.classList.contains('hub-splash-skip')) {
    splash.remove();
    return;
  }
  const styles = getComputedStyle(document.documentElement);
  const EXIT_MS = Math.min(180, parseFloat(styles.getPropertyValue('--hub-splash-exit-ms')) || 180);
  const previousFocus = document.activeElement;
  const inertStates = [...document.body.children].filter(el => el !== splash && el.tagName !== 'SCRIPT')
    .map(el => [el, el.inert]);
  inertStates.forEach(([el]) => { el.inert = true; });
  const openBtn = document.getElementById('hubSplashOpen');
  const wizardLink = document.getElementById('hubSplashWizard');
  let closed = false;
  let finished = false;
  let fallback;
  function finish(href) {
    if (finished) return;
    finished = true;
    clearTimeout(fallback);
    inertStates.forEach(([el, inert]) => { el.inert = inert; });
    const needsFocus = splash.contains(document.activeElement);
    splash.remove();
    if (href && location.pathname !== href) { location.assign(href); return; }
    if (needsFocus) {
      const target = previousFocus !== document.body && previousFocus?.isConnected
        ? previousFocus : document.querySelector('.hub-brand, main button, main a');
      target?.focus({ preventScroll: true });
    }
  }
  function dismiss(href) {
    if (closed) return;
    closed = true;
    window.removeEventListener('keydown', onKey);
    try { sessionStorage.setItem('pdf-designer.hub.splash', '1'); } catch (_) {}
    if (reduced.matches) { finish(href); return; }
    splash.classList.add('is-out');
    splash.addEventListener('transitionend', event => {
      if (event.target === splash && event.propertyName === 'opacity') finish(href);
    });
    fallback = setTimeout(() => finish(href), EXIT_MS);
  }
  function onKey(event) {
    if (event.key === 'Escape') { event.preventDefault(); dismiss(); }
    else if (event.key === 'Tab') {
      const buttons = [openBtn, wizardLink].filter(Boolean);
      if (!buttons.length) return;
      if (event.shiftKey && document.activeElement === buttons[0]) {
        event.preventDefault(); buttons[buttons.length - 1].focus();
      } else if (!event.shiftKey && document.activeElement === buttons[buttons.length - 1]) {
        event.preventDefault(); buttons[0].focus();
      }
    } else if ((event.key === 'Enter' || event.key === ' ') && !event.target.closest('a, button')) {
      event.preventDefault(); dismiss();
    }
  }
  openBtn?.addEventListener('click', event => { event.preventDefault(); dismiss(); });
  wizardLink?.addEventListener('click', event => { event.preventDefault(); dismiss('/wizard'); });
  window.addEventListener('keydown', onKey);
  openBtn?.focus({ preventScroll: true });
})();
