for (const wrapper of document.querySelectorAll('[data-katalog]')) {
  const input = wrapper.querySelector('[data-cari-katalog]');
  const jenis = input.form.elements.jenis;
  const kodeTerpilih = wrapper.querySelector('[data-kode-katalog]');
  const pilihan = wrapper.querySelector('[data-pilihan-katalog]');
  const token = input.form.elements.csrf_token.value;
  let timer;
  let pencarian;

  function bersihkan() {
    clearTimeout(timer);
    pencarian?.abort();
    pilihan.replaceChildren();
    pilihan.hidden = true;
  }

  input.addEventListener('input', () => {
    bersihkan();
    if (kodeTerpilih) kodeTerpilih.value = '';
    const q = input.value.trim();
    const layanan = jenis?.value;
    if (q.length < 2 || (jenis && !layanan)) return;
    const body = new URLSearchParams({ q });
    if (layanan) body.set('jenis', layanan);
    if (wrapper.dataset.kunjunganId) body.set('kunjungan_id', wrapper.dataset.kunjunganId);
    const controller = new AbortController();
    pencarian = controller;
    timer = setTimeout(async () => {
      try {
        const response = await fetch(wrapper.dataset.katalog, {
          method: 'POST',
          headers: { 'X-CSRF-Token': token },
          body,
          signal: controller.signal,
        });
        if (!response.ok) return;
        const daftar = await response.json();
        if (controller.signal.aborted || input.value.trim() !== q) return;
        for (const { kode, nama } of daftar) {
          const item = document.createElement('li');
          const tombol = document.createElement('button');
          tombol.type = 'button';
          tombol.className = 'w-full break-words px-2 py-1 text-left hover:bg-teal-50';
          tombol.textContent = `${nama} · ${kode}`;
          tombol.addEventListener('click', () => {
            input.value = nama;
            input.dispatchEvent(new Event('input'));
            if (kodeTerpilih) kodeTerpilih.value = kode;
            bersihkan();
            input.focus();
          });
          item.append(tombol);
          pilihan.append(item);
        }
        pilihan.hidden = !daftar.length;
      } catch {
        // The free-text field remains usable.
      }
    }, 250);
  });

  wrapper.addEventListener('focusout', (event) => {
    if (!wrapper.contains(event.relatedTarget)) bersihkan();
  });
  wrapper.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !pilihan.hidden) {
      event.stopPropagation();
      bersihkan();
      input.focus();
    }
  });
  jenis?.addEventListener('change', () => {
    if (kodeTerpilih?.value) input.value = '';
    input.dispatchEvent(new Event('input'));
  });
  input.addEventListener('reset-katalog-obat', bersihkan);
}
