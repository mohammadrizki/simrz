const pencarian = new WeakMap();

document.addEventListener('input', event => {
  const input = event.target;
  const form = input.closest('[data-form-triase]');
  if (!form || input.name !== 'keluhan') return;

  const panel = form.querySelector('[data-saran-icd-triase]');
  const status = panel.querySelector('[data-status-icd-triase]');
  const hasil = panel.querySelector('[data-hasil-icd-triase]');
  const kode = form.elements.kode_gejala;
  const sebelumnya = pencarian.get(form);
  sebelumnya?.controller.abort();
  clearTimeout(sebelumnya?.timer);
  if (sebelumnya?.pilihan && kode.value === sebelumnya.pilihan) kode.value = '';
  hasil.replaceChildren();

  const keluhan = input.value.trim();
  panel.hidden = keluhan.length < 3;
  pencarian.delete(form);
  if (panel.hidden) return;

  const controller = new AbortController();
  const state = { controller, timer: null, pilihan: null };
  pencarian.set(form, state);
  status.textContent = 'Mencari kandidat ICD-10…';
  state.timer = setTimeout(async () => {
    if (!form.isConnected) return;
    try {
      const respons = await fetch(form.action + '/saran-icd', {
        method: 'POST',
        headers: { 'X-CSRF-Token': form.elements.csrf_token.value },
        body: new URLSearchParams({ q: keluhan }),
        signal: controller.signal,
      });
      if (!respons.ok) throw new Error('Pencarian gagal');
      const kandidat = await respons.json();
      if (controller.signal.aborted || !form.isConnected) return;
      status.textContent = kandidat.length
        ? 'Pilih kandidat ICD-10 yang sesuai dengan keluhan.'
        : 'Tidak ada kandidat yang cocok di katalog lokal.';
      for (const item of kandidat) {
        const opsi = document.createElement('li');
        const tombol = document.createElement('button');
        tombol.type = 'button';
        tombol.className = 'w-full break-words rounded-md px-2 py-1 text-left text-sm text-ui-on-selection hover:bg-ui-toolbar focus-visible:outline';
        tombol.textContent = `${item.kode} · ${item.nama}`;
        tombol.addEventListener('click', () => {
          kode.value = item.kode;
          state.pilihan = item.kode;
          hasil.replaceChildren();
          status.textContent = `Dipilih: ${item.kode} · ${item.nama}`;
          kode.focus();
        });
        opsi.append(tombol);
        hasil.append(opsi);
      }
    } catch {
      if (!controller.signal.aborted && form.isConnected) status.textContent = 'Katalog ICD-10 tidak dapat dimuat.';
    }
  }, 300);
});

document.addEventListener('keydown', event => {
  const form = event.target.closest('[data-form-triase]');
  const panel = form?.querySelector('[data-saran-icd-triase]');
  if (!panel || panel.hidden) return;
  const input = form.elements.keluhan;
  const dalamPanel = panel.contains(event.target);
  if (event.target !== input && !dalamPanel) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    const state = pencarian.get(form);
    state?.controller.abort();
    clearTimeout(state?.timer);
    panel.hidden = true;
    if (dalamPanel) input.focus();
  } else if (event.key === 'ArrowDown' || (event.key === 'ArrowUp' && dalamPanel)) {
    const tombol = [...panel.querySelectorAll('button')];
    if (!tombol.length) return;
    const posisi = tombol.indexOf(event.target);
    event.preventDefault();
    if (event.key === 'ArrowUp' && posisi === 0) input.focus();
    else tombol[Math.min(tombol.length - 1, posisi + (event.key === 'ArrowDown' ? 1 : -1))].focus();
  }
});
