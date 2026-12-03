import { observeQueueLayout } from '../../frontend/queue-layout.js';
import { hexToHsl, makeTheme } from './colors.js';
import { APPLIED_THEME_KEY, validTheme } from './preferences.js';

const shades = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950];

function applyTheme(theme) {
  const root = document.documentElement;
  const { tokens } = makeTheme(theme.hex, theme.harmony, theme.dark, theme.ratio);
  const [hue, saturation] = hexToHsl(theme.hex);
  const paint = {
    ...tokens,
    'ui-canvas': tokens.background,
    'ui-content': tokens.surface,
    'ui-support': tokens['surface-1'],
    'workspace-nav-background': tokens.navigation,
    'workspace-nav-foreground': tokens['navigation-foreground'],
    'ui-toolbar': tokens['surface-1'],
    'ui-text': tokens.foreground,
    'ui-muted': tokens['muted-foreground'],
    'ui-line': 'color-mix(in srgb, var(--border) 34%, var(--surface))',
    'ui-control-line': tokens.border,
    'ui-action': tokens.primary,
    'ui-action-hover': 'color-mix(in srgb, var(--primary) 88%, var(--background))',
    'ui-on-action': tokens['primary-foreground'],
    'ui-selection': 'color-mix(in srgb, var(--primary) 14%, var(--surface))',
    'ui-on-selection': tokens.foreground,
    'ui-focus': tokens.primary,
  };
  const neutral = [98, 94, 88, 78, 62, 48, 38, 28, 20, 14, 9];
  const brand = [98, 93, 86, 76, 65, 54, 43, 36, 29, 22, 15];
  for (const [index, shade] of shades.entries()) {
    const n = theme.dark ? neutral[neutral.length - 1 - index] : neutral[index];
    const b = theme.dark ? brand[brand.length - 1 - index] : brand[index];
    paint[`theme-neutral-${shade}`] = `hsl(${hue} 12% ${n}%)`;
    paint[`theme-brand-${shade}`] = `hsl(${hue} ${Math.min(saturation, 85)}% ${b}%)`;
  }
  for (const shade of [600, 700, 800]) paint[`theme-brand-${shade}`] = tokens.primary;

  const style = document.getElementById('simrz-custom-theme') ?? document.createElement('style');
  style.id = 'simrz-custom-theme';
  style.textContent = `:root[data-custom-theme] { color-scheme: ${theme.dark ? 'dark' : 'light'}; `
    + Object.entries(paint).map(([key, value]) => `--${key}: ${value};`).join(' ') + ' }';
  if (!style.isConnected) document.head.append(style);
  root.dataset.customTheme = '';
  root.dataset.workspaceLayout = theme.layout;
  root.classList.toggle('dark', theme.dark);

}

function aktifkanPratinjau() {
  const desktop = window.matchMedia('(min-width: 64rem)');
  const sidebar = document.getElementById('workspace-sidebar-content');
  const sidebarToggle = document.getElementById('workspace-sidebar-toggle');
  const rightContent = document.getElementById('workspace-right-content');
  const rightToggle = document.getElementById('workspace-right-toggle');
  observeQueueLayout();

  function setCollapsed(content, toggle, collapsed) {
    if (!content || !toggle) return;
    if (content === sidebar) content.hidden = collapsed && !desktop.matches;
    if (content === rightContent && collapsed) {
      const account = rightContent.querySelector('.workspace-account');
      if (account) account.open = false;
    }
    toggle.setAttribute('aria-expanded', String(!collapsed));
    if (content === sidebar) document.body.toggleAttribute('data-sidebar-collapsed', collapsed);
  }

  function updateViewport() {
    setCollapsed(sidebar, sidebarToggle, !desktop.matches);
  }
  updateViewport();
  desktop.addEventListener('change', updateViewport);

  document.addEventListener('submit', event => event.preventDefault(), true);
  document.addEventListener('auxclick', event => {
    if (event.target.closest('a')) event.preventDefault();
  });
  document.addEventListener('click', event => {
    if (event.target.closest('a')) event.preventDefault();
    const strip = event.target.closest('#workspace-sidebar-toggle, #workspace-right-toggle');
    if (strip) {
      const content = document.getElementById(strip.getAttribute('aria-controls'));
      setCollapsed(content, strip, strip.getAttribute('aria-expanded') === 'true');
    }
    if (event.target.closest('.workspace-account > summary') && rightToggle.getAttribute('aria-expanded') === 'false') {
      setCollapsed(rightContent, rightToggle, false);
    }
    if (event.target.closest('[data-open-workspace-panel]')) {
      setCollapsed(rightContent, rightToggle, false);
      rightContent.scrollIntoView({ block: 'start' });
    }
    if (event.target.closest('#buka-pasien-baru')) {
      document.getElementById('tray-pasien-baru').hidden = false;
      setCollapsed(rightContent, rightToggle, false);
    }
    const detail = event.target.closest('[data-antrean-detail]');
    if (detail) {
      const isi = document.getElementById(detail.getAttribute('aria-controls'));
      isi.hidden = !isi.hidden;
      detail.setAttribute('aria-expanded', String(!isi.hidden));
      detail.textContent = isi.hidden ? 'Buka detail' : 'Tutup detail';
    }
  });
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.source !== window.parent || window.parent === window
        || event.data?.type !== 'simrz-theme-preview') return;
    const theme = validTheme(event.data.theme);
    if (theme) applyTheme(theme);
  });
}

function pulihkanTema() {
  let theme;
  try {
    theme = validTheme(JSON.parse(localStorage.getItem(APPLIED_THEME_KEY) || 'null'));
  } catch {
    return;
  }
  if (!theme) return;
  applyTheme(theme);
  const preset = document.getElementById('workspace-theme');
  if (!preset) return;
  preset.value = '';
  preset.addEventListener('change', () => {
    if (!preset.value) return;
    try {
      localStorage.removeItem(APPLIED_THEME_KEY);
    } catch {
      // Apply the built-in preset on the current page even without browser storage.
    }
    document.getElementById('simrz-custom-theme')?.remove();
    delete document.documentElement.dataset.customTheme;
    delete document.documentElement.dataset.workspaceLayout;
    document.documentElement.classList.remove('dark');
  }, { once: true });
}

if (document.body.hasAttribute('data-layout-preview')) aktifkanPratinjau();
else pulihkanTema();
