import { observeQueueLayout, syncQueueColspan } from './queue-layout.js';
import { setupPanels, WORKSPACE_WIDTH_KEY } from './panel-widths.js';

const sidebarToggle = document.getElementById('workspace-sidebar-toggle');
const sidebarContent = document.getElementById('workspace-sidebar-content');
const rightToggle = document.getElementById('workspace-right-toggle');
const rightContent = document.getElementById('workspace-right-content');
const account = document.querySelector('.workspace-account');
const clock = document.getElementById('workspace-clock');
const desktop = window.matchMedia('(min-width: 1024px)');

let leftPanel;
let rightPanel;
if (sidebarToggle && sidebarContent) {
  const preference = 'simrz-sidebar-collapsed';

  function updateSidebar(collapsed) {
    document.body.toggleAttribute('data-sidebar-collapsed', collapsed);
    sidebarContent.hidden = collapsed && !desktop.matches;
    sidebarToggle.setAttribute('aria-expanded', String(!collapsed));
    sidebarToggle.setAttribute('aria-label', collapsed ? 'Bentangkan navigasi' : 'Lipat navigasi');
  }

  let mobileCollapsed = false;
  const desktopCollapsed = () => {
    try { return localStorage.getItem(preference) === 'true'; } catch { return false; }
  };
  function updateForViewport() {
    updateSidebar(desktop.matches ? desktopCollapsed() : mobileCollapsed);
  }
  updateForViewport();
  desktop.addEventListener('change', updateForViewport);
  leftPanel = {
    strip: sidebarToggle, isCollapsed: () => document.body.hasAttribute('data-sidebar-collapsed'),
    setCollapsed(collapsed) {
      if (desktop.matches) {
        try { localStorage.setItem(preference, String(collapsed)); } catch { /* Keep current view. */ }
      } else mobileCollapsed = collapsed;
      updateSidebar(collapsed);
    },
  };
}

if (rightToggle && rightContent) {
  function updateRightPanel(collapsed) {
    if (collapsed) {
      if (account) account.open = false;
      if (rightContent.contains(document.activeElement)) rightToggle.focus();
    }
    rightToggle.setAttribute('aria-expanded', String(!collapsed));
    rightToggle.setAttribute('aria-label', collapsed ? 'Bentangkan panel kanan' : 'Lipat panel kanan');
  }
  rightPanel = { strip: rightToggle, isCollapsed: () => rightToggle.getAttribute('aria-expanded') === 'false', setCollapsed: updateRightPanel };
  account?.querySelector('summary').addEventListener('click', () => {
    if (rightPanel.isCollapsed()) updateRightPanel(false);
  });
  rightContent.addEventListener('workspace:expand-panel', () => updateRightPanel(false));
  document.querySelector('[data-open-workspace-panel]')?.addEventListener('click', () => updateRightPanel(false));
}

const workspacePanels = setupPanels({ root: document.documentElement, left: leftPanel, right: rightPanel, desktop, storageKey: WORKSPACE_WIDTH_KEY });
document.getElementById('workspace-reset-widths')?.addEventListener('click', () => workspacePanels.reset());

const themePicker = document.getElementById('workspace-theme');
themePicker?.addEventListener('change', () => {
  const theme = themePicker.value;
  if (!theme) return;
  document.documentElement.dataset.theme = theme;
  const secure = location.protocol === 'https:' ? '; Secure' : '';
  document.cookie = `simrz_theme=${encodeURIComponent(theme)}; Path=/; Max-Age=31536000; SameSite=Lax${secure}`;
});

if (account) {
  document.addEventListener('click', (event) => {
    if (!account.contains(event.target)) account.open = false;
  });
  account.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && account.open) {
      account.open = false;
      account.querySelector('summary').focus();
    }
  });
}

if (clock) {
  const format = new Intl.DateTimeFormat('id-ID', { dateStyle: 'medium', timeStyle: 'short' });
  function updateClock() {
    const now = new Date();
    clock.dateTime = now.toISOString();
    clock.textContent = format.format(now);
  }
  updateClock();
  setInterval(updateClock, 15_000);
}

function tampilkanWaktu(root) {
  const waktuKunjungan = root.querySelectorAll('time[data-waktu-kunjungan]');
  if (!waktuKunjungan.length) return;
  const formatWaktu = new Intl.DateTimeFormat('id-ID', {
    day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit', timeZoneName: 'short',
  });
  for (const waktu of waktuKunjungan) {
    waktu.textContent = formatWaktu.format(new Date(waktu.dateTime));
  }
}

tampilkanWaktu(document);

if (document.getElementById('tabel-antrean')) {
  let posisiAntrean;

  observeQueueLayout();

  function bukaDetail(tombol, terbuka) {
    const detail = document.getElementById(tombol.getAttribute('aria-controls'));
    const namaPasien = tombol.closest('tr').querySelector('.conveyor-patient a').textContent;
    const label = terbuka ? 'Tutup detail' : 'Buka detail';
    detail.hidden = !terbuka;
    tombol.textContent = label;
    tombol.setAttribute('aria-expanded', String(terbuka));
    tombol.setAttribute('aria-label', `${label} ${namaPasien}`);
  }

  document.addEventListener('click', (event) => {
    const tombol = event.target.closest('#tabel-antrean [data-antrean-detail]');
    if (tombol) bukaDetail(tombol, tombol.getAttribute('aria-expanded') !== 'true');
  });

  const statusAksi = document.getElementById('status-aksi-antrean');
  const galatAksi = document.getElementById('galat-aksi-antrean');
  let kunjunganFokus;

  document.body.addEventListener('antrean:tahap-disimpan', (event) => {
    const tabel = document.getElementById('tabel-antrean');
    const { kunjungan_id, status, url } = event.detail;
    const pesan = {
      diperiksa: 'Pemeriksaan dimulai.',
      dokter_pertama: 'Waktu pemeriksaan dokter pertama tercatat.',
      selesai: 'Kunjungan diselesaikan.',
      batal: 'Kunjungan dibatalkan.',
      emergensi: 'Kunjungan ditandai emergensi.',
      emergensi_dicabut: 'Penanda emergensi dicabut.',
    };
    galatAksi.hidden = true;
    const tautan = document.createElement('a');
    tautan.href = url;
    tautan.className = 'underline';
    tautan.textContent = 'Buka kunjungan';
    statusAksi.replaceChildren(pesan[status] + ' ', tautan);
    if (document.activeElement === document.body || tabel.contains(document.activeElement)) {
      kunjunganFokus = kunjungan_id;
    }
    window.htmx.trigger(tabel, 'antrean:refresh', { langsung: true });
  });

  function tampilkanGalatAksi(event) {
    if (!event.detail.elt?.matches('[data-aksi-antrean]')) return;
    const xhr = event.detail.xhr;
    let pesan = 'Perubahan belum terkonfirmasi. Periksa status kunjungan sebelum mencoba lagi.';
    if (xhr?.status >= 400 && xhr.status < 500) {
      try {
        const { detail } = JSON.parse(xhr.responseText);
        if (typeof detail === 'string') pesan = detail;
      } catch {
        // A session or proxy error may not return JSON.
      }
    }
    statusAksi.replaceChildren();
    galatAksi.textContent = pesan;
    galatAksi.hidden = false;
  }

  document.body.addEventListener('htmx:beforeRequest', (event) => {
    if (event.detail.elt?.matches('[data-aksi-antrean]')) {
      galatAksi.hidden = true;
      statusAksi.replaceChildren();
    }
  });
  for (const nama of ['htmx:responseError', 'htmx:sendError', 'htmx:timeout']) {
    document.body.addEventListener(nama, tampilkanGalatAksi);
  }

  document.body.addEventListener('htmx:beforeSwap', (event) => {
    const tabel = event.detail.target;
    if (tabel.id !== 'tabel-antrean' || !event.detail.shouldSwap) return;
    if (tabel.querySelector('[data-bento-triase]:not([hidden])')) {
      event.detail.shouldSwap = false;
      return;
    }
    const langsung = event.detail.requestConfig?.triggeringEvent?.detail?.langsung;
    if (!langsung && (tabel.matches(':hover, :focus-within') || tabel.querySelector('[data-aksi-antrean].htmx-request'))) {
      event.detail.shouldSwap = false;
      return;
    }
    const scroll = tabel.querySelector('.conveyor-scroll');
    posisiAntrean = {
      kiri: scroll.scrollLeft,
      atas: scroll.scrollTop,
      terbuka: new Set(
        Array.from(tabel.querySelectorAll('[data-antrean-detail][aria-expanded="true"]'),
          tombol => tombol.getAttribute('aria-controls')),
      ),
    };
  });

  document.body.addEventListener('htmx:afterSwap', (event) => {
    if (event.detail.target.id !== 'tabel-antrean' || !posisiAntrean) return;
    const tabel = document.getElementById('tabel-antrean');
    syncQueueColspan();
    for (const tombol of tabel.querySelectorAll('[data-antrean-detail]')) {
      if (posisiAntrean.terbuka.has(tombol.getAttribute('aria-controls'))) bukaDetail(tombol, true);
    }
    const scroll = tabel.querySelector('.conveyor-scroll');
    scroll.scrollLeft = posisiAntrean.kiri;
    scroll.scrollTop = posisiAntrean.atas;
    posisiAntrean = undefined;
    tampilkanWaktu(tabel);
    if (kunjunganFokus && document.activeElement === document.body) {
      const aksi = document.querySelector(`#antrean-kunjungan-${kunjunganFokus} td:last-child a`);
      (aksi || statusAksi.querySelector('a'))?.focus({ preventScroll: true });
    }
    kunjunganFokus = undefined;
  });

  setInterval(() => {
    const tabel = document.getElementById('tabel-antrean');
    if (tabel && !tabel.querySelector('[data-bento-triase]:not([hidden])') && !document.hidden && !tabel.matches(':hover, :focus-within') && !document.querySelector('dialog[open]')) {
      window.htmx?.trigger(tabel, 'antrean:refresh');
    }
  }, 30_000);
}
