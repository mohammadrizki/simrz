const state = {
  layout: 'bento',
  hue: 221,
  harmony: 'monochromatic',
  ratio: '90-10',
  leftCollapsed: false,
  rightCollapsed: false,
  leftWidth: 256,
  rightWidth: 320
};

const LEFT_MIN = 180;
const LEFT_MAX = 380;
const LEFT_RAIL_WIDTH = 72;

const RIGHT_MIN = 260;
const RIGHT_MAX = 480;

const root = document.documentElement;
const gridEl = document.getElementById('showcase-grid');
const cardHero = document.getElementById('card-hero');
const cardWide = document.getElementById('card-wide');
const summaryEl = document.getElementById('active-config-summary');

// Elemen Kontrol 3-Panel
const leftPanel = document.getElementById('left-panel');
const rightPanel = document.getElementById('right-panel');
const leftStrip = document.getElementById('left-medial-strip');
const rightStrip = document.getElementById('right-medial-strip');
const panelStatusBadge = document.getElementById('panel-status-badge');
const panelWidthReadout = document.getElementById('panel-width-readout');

function syncPanelDimensions() {
  const activeLeftW = state.leftCollapsed ? LEFT_RAIL_WIDTH : state.leftWidth;
  const activeRightW = state.rightCollapsed ? 0 : state.rightWidth;

  leftPanel.style.width = `${activeLeftW}px`;
  leftPanel.classList.toggle('is-collapsed', state.leftCollapsed);
  leftStrip.classList.toggle('is-collapsed', state.leftCollapsed);

  rightPanel.style.width = `${activeRightW}px`;
  rightPanel.style.opacity = state.rightCollapsed ? '0' : '1';
  rightStrip.classList.toggle('is-collapsed', state.rightCollapsed);

  // Update teks status
  if (!state.leftCollapsed && !state.rightCollapsed) {
    panelStatusBadge.textContent = '3 Panel Aktif';
  } else if (state.leftCollapsed && state.rightCollapsed) {
    panelStatusBadge.textContent = 'Mode Fokus (Panel Terlipat)';
  } else if (state.leftCollapsed) {
    panelStatusBadge.textContent = 'Navigasi Mini + Inspector';
  } else {
    panelStatusBadge.textContent = 'Navigasi + Kanvas Utama';
  }

  panelWidthReadout.textContent = `(${activeLeftW}px | ${activeRightW}px)`;
}

function toggleLeftPanel() {
  state.leftCollapsed = !state.leftCollapsed;
  syncPanelDimensions();
}

function toggleRightPanel() {
  state.rightCollapsed = !state.rightCollapsed;
  syncPanelDimensions();
}

// =========================================================================
// LOGIKA DRAG-TO-RESIZE + CLICK-TO-COLLAPSE PADA STRIP MEDIAL
// =========================================================================
function initResizer(stripEl, side) {
  let isPointerDown = false;
  let hasDragged = false;
  let startX = 0;
  let startWidth = 0;

  stripEl.addEventListener('pointerdown', (e) => {
    if (window.innerWidth < 1024) return;
    isPointerDown = true;
    hasDragged = false;
    startX = e.clientX;
    startWidth = side === 'left'
      ? (state.leftCollapsed ? LEFT_RAIL_WIDTH : state.leftWidth)
      : (state.rightCollapsed ? 0 : state.rightWidth);

    stripEl.setPointerCapture(e.pointerId);
    stripEl.classList.add('is-dragging');
    document.body.classList.add('is-resizing');
  });

  stripEl.addEventListener('pointermove', (e) => {
    if (!isPointerDown) return;
    const dx = e.clientX - startX;

    // Ambang batas 4px untuk membedakan antara klik dan seret (drag)
    if (Math.abs(dx) > 4) {
      hasDragged = true;
    }

    if (!hasDragged) return;

    if (side === 'left') {
      const rawWidth = startWidth + dx;
      if (rawWidth < 120) {
        state.leftCollapsed = true;
      } else {
        state.leftCollapsed = false;
        state.leftWidth = Math.min(LEFT_MAX, Math.max(LEFT_MIN, rawWidth));
      }
    } else {
      const rawWidth = startWidth - dx;
      if (rawWidth < 140) {
        state.rightCollapsed = true;
      } else {
        state.rightCollapsed = false;
        state.rightWidth = Math.min(RIGHT_MAX, Math.max(RIGHT_MIN, rawWidth));
      }
    }

    syncPanelDimensions();
  });

  const endDrag = (e) => {
    if (!isPointerDown) return;
    isPointerDown = false;
    stripEl.classList.remove('is-dragging');
    document.body.classList.remove('is-resizing');
    if (stripEl.hasPointerCapture(e.pointerId)) {
      stripEl.releasePointerCapture(e.pointerId);
    }

    // Jika tidak diseret (hanya klik), jalankan toggle collapse
    if (!hasDragged) {
      if (side === 'left') toggleLeftPanel();
      else toggleRightPanel();
    }
  };

  stripEl.addEventListener('pointerup', endDrag);
  stripEl.addEventListener('pointercancel', endDrag);
}

initResizer(leftStrip, 'left');
initResizer(rightStrip, 'right');

// Tombol Reset Lebar Panel ke Default
document.getElementById('reset-width-btn').addEventListener('click', () => {
  state.leftWidth = 256;
  state.rightWidth = 320;
  state.leftCollapsed = false;
  state.rightCollapsed = false;
  syncPanelDimensions();
});

// =========================================================================
// KEYBOARD SHORTCUTS (Ctrl+B / Cmd+B untuk Kiri, Ctrl+\ / Cmd+\ untuk Kanan)
// =========================================================================
document.addEventListener('keydown', (e) => {
  const isMod = e.ctrlKey || e.metaKey;
  if (!isMod) return;

  if (e.key.toLowerCase() === 'b') {
    e.preventDefault();
    toggleLeftPanel();
  } else if (e.key === '\\') {
    e.preventDefault();
    toggleRightPanel();
  }
});

// =========================================================================
// LOGIKA THEME CUSTOMIZER (GRID, HARMONI WARNA, RASIO PROPORSI)
// =========================================================================
function applyTheme() {
  cardHero.className = 'theme-card border rounded-xl shadow-sm flex flex-col justify-between';
  cardWide.className = 'theme-card border rounded-xl shadow-sm flex flex-col justify-between';
  gridEl.className = 'theme-grid grid grid-cols-1';

  if (state.layout === 'bento') {
    gridEl.classList.add('md:grid-cols-4');
    cardHero.classList.add('md:col-span-2', 'md:row-span-2');
    cardWide.classList.add('md:col-span-2');
    root.style.setProperty('--grid-gap', '1.5rem');
    root.style.setProperty('--card-padding', '1.5rem');
  } else if (state.layout === 'standard') {
    gridEl.classList.add('md:grid-cols-2');
    root.style.setProperty('--grid-gap', '1.5rem');
    root.style.setProperty('--card-padding', '1.5rem');
  } else if (state.layout === 'compact') {
    gridEl.classList.add('md:grid-cols-4');
    cardHero.classList.add('md:col-span-2');
    cardWide.classList.add('md:col-span-2');
    root.style.setProperty('--grid-gap', '0.75rem');
    root.style.setProperty('--card-padding', '1rem');
  } else if (state.layout === 'spacious') {
    gridEl.classList.add('md:grid-cols-2');
    root.style.setProperty('--grid-gap', '2rem');
    root.style.setProperty('--card-padding', '2rem');
  }

  const h1 = state.hue;
  let h2 = h1, h3 = h1;
  let s2 = 75, l2 = 55, s3 = 65, l3 = 65;

  if (state.harmony === 'monochromatic') {
    l2 = 62; l3 = 75;
  } else if (state.harmony === 'analogous') {
    h2 = (h1 + 30) % 360;
    h3 = (h1 + 60) % 360;
  } else if (state.harmony === 'complementary') {
    h2 = (h1 + 180) % 360;
    h3 = h1; l3 = 70;
  } else if (state.harmony === 'split') {
    h2 = (h1 + 150) % 360;
    h3 = (h1 + 210) % 360;
  } else if (state.harmony === 'triadic') {
    h2 = (h1 + 120) % 360;
    h3 = (h1 + 240) % 360;
  }

  root.style.setProperty('--color-primary', `hsl(${h1}, 80%, 48%)`);
  root.style.setProperty('--color-primary-soft', `hsl(${h1}, 85%, 94%)`);
  root.style.setProperty('--color-accent-2', `hsl(${h2}, ${s2}%, ${l2}%)`);
  root.style.setProperty('--color-accent-3', `hsl(${h3}, ${s3}%, ${l3}%)`);

  if (state.ratio === '90-10') {
    root.style.setProperty('--bg-canvas', '#f8fafc');
    root.style.setProperty('--bg-surface', '#ffffff');
    root.style.setProperty('--bg-secondary', '#f8fafc');
    root.style.setProperty('--text-secondary', '#1e293b');
  } else if (state.ratio === '80-20') {
    root.style.setProperty('--bg-canvas', `hsl(${h1}, 25%, 97%)`);
    root.style.setProperty('--bg-surface', '#ffffff');
    root.style.setProperty('--bg-secondary', `hsl(${h1}, 35%, 94%)`);
    root.style.setProperty('--text-secondary', '#1e293b');
  } else if (state.ratio === '70-20-10') {
    root.style.setProperty('--bg-canvas', '#f8fafc');
    root.style.setProperty('--bg-surface', '#ffffff');
    root.style.setProperty('--bg-secondary', `hsl(${h2}, 65%, 92%)`);
    root.style.setProperty('--text-secondary', `hsl(${h2}, 60%, 20%)`);
  } else if (state.ratio === '60-30-10') {
    root.style.setProperty('--bg-canvas', `hsl(${h1}, 20%, 96%)`);
    root.style.setProperty('--bg-surface', '#ffffff');
    root.style.setProperty('--bg-secondary', `hsl(${h2}, 45%, 18%)`);
    root.style.setProperty('--text-secondary', '#f8fafc');
  }

  summaryEl.textContent = `Layout: ${state.layout.toUpperCase()} • ${state.ratio}`;
}

function setupButtonGroup(selector, dataKey, stateKey, isColorDot = false) {
  const buttons = document.querySelectorAll(selector);
  buttons.forEach(btn => {
    btn.addEventListener('click', () => {
      buttons.forEach(b => {
        if (isColorDot) {
          b.classList.remove('ring-2', 'ring-offset-2', 'ring-blue-600');
        } else {
          b.classList.remove('border-2', 'border-blue-600', 'bg-blue-50/50');
          b.classList.add('border', 'border-slate-200');
        }
      });

      if (isColorDot) {
        btn.classList.add('ring-2', 'ring-offset-2', 'ring-blue-600');
        state[stateKey] = parseInt(btn.dataset[dataKey]);
      } else {
        btn.classList.remove('border', 'border-slate-200');
        btn.classList.add('border-2', 'border-blue-600', 'bg-blue-50/50');
        state[stateKey] = btn.dataset[dataKey];
      }
      applyTheme();
    });
  });
}

setupButtonGroup('.layout-btn', 'layout', 'layout');
setupButtonGroup('.hue-btn', 'hue', 'hue', true);
setupButtonGroup('.harmony-btn', 'harmony', 'harmony');
setupButtonGroup('.ratio-btn', 'ratio', 'ratio');

document.getElementById('copy-css-btn').addEventListener('click', () => {
  const styles = getComputedStyle(root);
  const cssOutput = `:root {
  --bg-canvas: ${styles.getPropertyValue('--bg-canvas').trim()};
  --bg-surface: ${styles.getPropertyValue('--bg-surface').trim()};
  --bg-secondary: ${styles.getPropertyValue('--bg-secondary').trim()};
  --text-secondary: ${styles.getPropertyValue('--text-secondary').trim()};
  --color-primary: ${styles.getPropertyValue('--color-primary').trim()};
  --color-primary-soft: ${styles.getPropertyValue('--color-primary-soft').trim()};
  --color-accent-2: ${styles.getPropertyValue('--color-accent-2').trim()};
  --color-accent-3: ${styles.getPropertyValue('--color-accent-3').trim()};
  --grid-gap: ${styles.getPropertyValue('--grid-gap').trim()};
  --card-padding: ${styles.getPropertyValue('--card-padding').trim()};
}`;
  navigator.clipboard.writeText(cssOutput).then(() => {
    const fb = document.getElementById('copy-feedback');
    fb.classList.remove('hidden');
    setTimeout(() => fb.classList.add('hidden'), 2500);
  });
});

syncPanelDimensions();
applyTheme();
