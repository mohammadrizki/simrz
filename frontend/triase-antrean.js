const status = document.getElementById('status-aksi-antrean');

if (status) {
  let terbuka;
  let menyimpan = false;

  function tutup(kembalikanFokus) {
    terbuka.controller.abort();
    terbuka.tautan.setAttribute('aria-expanded', 'false');
    terbuka.baris.hidden = true;
    terbuka.isi.replaceChildren();
    if (kembalikanFokus) terbuka.tautan.focus();
    terbuka = undefined;
  }

  document.addEventListener('click', async event => {
    const tutupPanel = event.target.closest('[data-tutup-bento-triase]');
    if (tutupPanel && terbuka && !menyimpan) {
      tutup(true);
      return;
    }
    const tautan = event.target.closest('a[data-triase-antrean]');
    if (!tautan || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (menyimpan) return;
    if (terbuka) {
      if (terbuka.tautan === tautan) tutup(true);
      else terbuka.baris.querySelector('h2').focus();
      return;
    }

    const baris = document.getElementById(tautan.getAttribute('aria-controls'));
    const isi = baris.querySelector('[data-isi-bento-triase]');
    const galat = baris.querySelector('[data-galat-bento-triase]');
    const controller = new AbortController();
    const { signal } = controller;
    terbuka = { tautan, baris, isi, galat, controller };
    baris.hidden = false;
    tautan.setAttribute('aria-expanded', 'true');
    galat.hidden = true;
    isi.textContent = 'Memuat formulir triase…';
    baris.querySelector('h2').focus();
    try {
      const respons = await fetch(tautan.dataset.triaseAntrean, { signal, redirect: 'error' });
      if (!respons.ok) throw new Error('Formulir belum dapat dibuka. Periksa kembali kunjungan dan akses pasien.');
      const markup = await respons.text();
      if (!signal.aborted) isi.innerHTML = markup;
    } catch (error) {
      if (signal.aborted) return;
      isi.replaceChildren();
      galat.textContent = error instanceof TypeError ? 'Formulir gagal dimuat. Tutup lalu buka kembali.' : error.message;
      galat.hidden = false;
    }
  });

  document.addEventListener('submit', async event => {
    const form = event.target;
    if (!terbuka?.isi.contains(form) || !form.matches('[data-form-triase]')) return;
    event.preventDefault();
    if (menyimpan) return;
    menyimpan = true;
    const { galat, baris } = terbuka;
    const tombolSimpan = form.querySelectorAll('button[type="submit"]');
    const tutupPanel = baris.querySelector('[data-tutup-bento-triase]');
    for (const tombol of tombolSimpan) tombol.disabled = true;
    tutupPanel.disabled = true;
    galat.hidden = true;
    try {
      const respons = await fetch(form.action, {
        method: 'POST', body: new FormData(form),
        headers: { Accept: 'application/json' }, redirect: 'error',
      });
      const hasil = await respons.json();
      if (!respons.ok) throw new Error(typeof hasil.detail === 'string' ? hasil.detail : 'Periksa kembali isian triase.');
      tutup(false);
      const lihat = document.createElement('a');
      lihat.href = hasil.url;
      lihat.textContent = 'Buka kunjungan';
      lihat.className = 'underline';
      status.replaceChildren('Triase tersimpan. ', lihat);
      lihat.focus({ preventScroll: true });
      window.htmx?.trigger(document.getElementById('tabel-antrean'), 'antrean:refresh', { langsung: true });
    } catch (error) {
      galat.textContent = error instanceof TypeError || error instanceof SyntaxError
        ? 'Penyimpanan belum terkonfirmasi. Periksa kunjungan sebelum mencoba lagi.'
        : error.message;
      galat.hidden = false;
    } finally {
      for (const tombol of tombolSimpan) tombol.disabled = false;
      tutupPanel.disabled = false;
      menyimpan = false;
    }
  });
}
