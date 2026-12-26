for (const editor of document.querySelectorAll('[data-editor-loinc]')) {
  const kode = editor.querySelector('[name="loinc"]');
  const cari = editor.querySelector('[data-cari-loinc]');
  const status = editor.querySelector('[data-status-loinc]');
  const kandidat = editor.querySelector('#kandidat-loinc');
  const fields = kode.form.elements;
  const nama = fields.nama || fields.nama_panel;
  const panel = fields.kode_panel;
  let timer;
  let controller;

  function sembunyikan() {
    kandidat.hidden = true;
    kandidat.replaceChildren();
  }

  function cariKandidat() {
    clearTimeout(timer);
    controller?.abort();
    sembunyikan();
    const q = cari.value.trim();
    status.textContent = '';
    if (q.length < 2) return;
    controller = new AbortController();
    const {signal} = controller;
    timer = setTimeout(async () => {
      status.textContent = 'Mencari kandidat…';
      try {
        const params = new URLSearchParams({q, panel: editor.dataset.panel});
        const response = await fetch('/penunjang/laboratorium/katalog-loinc?' + params, {signal});
        if (!response.ok) throw new Error('Pencarian gagal');
        const rows = await response.json();
        if (signal.aborted) return;
        for (const item of rows) {
          const li = document.createElement('li');
          const pilih = document.createElement('button');
          pilih.type = 'button';
          pilih.className = 'w-full break-words rounded-lg px-2 py-1 text-left text-sm hover:bg-ui-toolbar';
          pilih.textContent = item.kode + ' · ' + item.nama;
          pilih.addEventListener('click', () => {
            kode.value = item.kode;
            kode.dispatchEvent(new Event('change', {bubbles: true}));
            sembunyikan();
            status.textContent = pilih.textContent;
            cari.focus();
          });
          li.append(pilih);
          kandidat.append(li);
        }
        kandidat.hidden = !rows.length;
        status.textContent = rows.length ? 'Pilih padanan yang sesuai.' : 'Kandidat tidak ditemukan. Coba istilah lain atau masukkan kode langsung.';
      } catch {
        if (!signal.aborted) status.textContent = 'Kandidat LOINC tidak dapat dimuat.';
      }
    }, 300);
  }

  function dariNama() {
    const pilihan = panel?.list?.options;
    const namaPanel = pilihan ? Array.from(pilihan).find(option => option.value === panel.value)?.label : '';
    cari.value = nama?.value.trim() || namaPanel || '';
    cariKandidat();
  }

  cari.addEventListener('input', cariKandidat);
  nama?.addEventListener('input', dariNama);
  panel?.addEventListener('change', dariNama);
  cari.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      clearTimeout(timer);
      controller?.abort();
      sembunyikan();
    }
    if ((event.key === 'ArrowDown' || event.key === 'Enter') && !kandidat.hidden) {
      event.preventDefault();
      kandidat.querySelector('button')?.focus();
    }
  });
  dariNama();
}
