export const WORKSPACE_WIDTH_KEY = 'simrz.workspace-widths';
export const defaultWidths = { left: 256, right: 320 };
const limits = { left: [180, 380, 120, 72], right: [260, 480, 140, 0] };

export function panelWidths(value) {
  return Object.fromEntries(Object.entries(limits).map(([side, [min, max]]) => {
    const width = Number.isFinite(value?.[side]) ? value[side] : defaultWidths[side];
    return [side, Math.round(Math.max(min, Math.min(max, width)))];
  }));
}

export function paintWidths(root, widths) {
  for (const [side, width] of Object.entries(panelWidths(widths))) {
    root.style.setProperty(`--panel-${side}-width`, `${width}px`);
  }
}

export function setupPanels({ root, left, right, desktop, storageKey, onChange }) {
  let saved;
  try { saved = JSON.parse(localStorage.getItem(storageKey)); } catch { /* Use defaults. */ }
  let widths = panelWidths(saved);
  const update = () => {
    paintWidths(root, widths);
    onChange?.(widths);
  };
  const save = () => {
    try { localStorage.setItem(storageKey, JSON.stringify(widths)); } catch { /* Keep current widths. */ }
  };
  update();

  for (const [side, panel] of Object.entries({ left, right })) {
    if (!panel) continue;
    const { strip, isCollapsed, setCollapsed } = panel;
    const [, , threshold, rail] = limits[side];
    let drag;
    let suppressClick = false;
    strip.addEventListener('pointerdown', event => {
      if (!desktop.matches || event.button !== 0 || drag) return;
      suppressClick = false;
      drag = { id: event.pointerId, x: event.clientX, width: isCollapsed() ? rail : widths[side], moved: false };
      strip.setPointerCapture(event.pointerId);
    });
    strip.addEventListener('pointermove', event => {
      if (drag?.id !== event.pointerId) return;
      const delta = (event.clientX - drag.x) * (side === 'left' ? 1 : -1);
      if (!drag.moved && Math.abs(delta) <= 4) return;
      drag.moved = true;
      root.classList.add('panels-resizing');
      const target = drag.width + delta;
      if (target >= threshold) {
        widths = panelWidths({ ...widths, [side]: target });
        update();
      }
      setCollapsed(target < threshold);
    });
    const end = event => {
      if (drag?.id !== event.pointerId) return;
      suppressClick = drag.moved;
      if (drag.moved) save();
      drag = undefined;
      root.classList.remove('panels-resizing');
    };
    for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) strip.addEventListener(name, end);
    strip.addEventListener('click', event => {
      if (suppressClick && event.detail) {
        suppressClick = false;
        return;
      }
      setCollapsed(!isCollapsed());
    });
  }

  document.addEventListener('keydown', event => {
    if (!desktop.matches || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey
        || event.repeat || event.defaultPrevented
        || event.composedPath().some(node => node.isContentEditable || node.matches?.('input, textarea, select'))) return;
    const panel = event.key.toLowerCase() === 'b' ? left : event.code === 'Backslash' ? right : null;
    if (!panel || !panel.strip.getClientRects().length) return;
    event.preventDefault();
    panel.setCollapsed(!panel.isCollapsed());
  });

  return {
    widths: () => ({ ...widths }),
    reset() {
      widths = panelWidths();
      update();
      save();
      left?.setCollapsed(false);
      right?.setCollapsed(false);
    },
  };
}
