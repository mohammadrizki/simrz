function istilahAssessment(editor) {
  const { selection } = editor.state;
  const { $from, empty } = selection;
  if (!empty || $from.depth !== 1 || !$from.parent.isTextblock) return null;

  let bagian = null;
  let teks = $from.parent.textBetween(0, $from.parentOffset, '\n', '\n');
  const index = $from.index(0);
  editor.state.doc.forEach((node, _offset, i) => {
    if (i > index) return;
    const heading = node.textContent.match(/^\s*([SOAP])\s*(?:\([^)]*\)\s*)?:/i);
    if (heading) {
      bagian = heading[1].toUpperCase();
      if (i === index) teks = teks.slice(heading[0].length);
    }
  });
  if (bagian !== 'A') return null;
  const istilah = teks.split(/[;,\n]/).at(-1).trim();
  if (istilah.length < 2 || istilah.length > 80) return null;
  return { istilah, akhir: $from.end() };
}

export function pasangSaranIcd(editor, panel) {
  if (!panel) return;
  const token = panel.closest('form').elements.csrf_token.value;
  const status = panel.querySelector('[data-status-icd]');
  const hasil = panel.querySelector('[data-hasil-icd]');
  let timer;
  let request;
  let dibisukan = false;

  function perbarui() {
    clearTimeout(timer);
    request?.abort();
    hasil.replaceChildren();
    const konteks = istilahAssessment(editor);
    panel.hidden = !konteks || dibisukan;
    if (panel.hidden) return;

    status.textContent = 'Mencari kandidat…';
    const controller = new AbortController();
    request = controller;
    timer = setTimeout(async () => {
      try {
        const response = await fetch('/api/katalog-icd', {
          method: 'POST',
          headers: { 'X-CSRF-Token': token },
          body: new URLSearchParams({ q: konteks.istilah }),
          signal: controller.signal,
        });
        if (!response.ok) throw new Error('Pencarian gagal');
        const daftar = await response.json();
        if (controller.signal.aborted) return;
        status.textContent = daftar.length
          ? 'Pilih untuk menambahkan kode ke narasi A.'
          : 'Tidak ada kandidat di katalog lokal.';
        for (const { versi, kode, nama } of daftar) {
          const label = `ICD-${versi} ${kode} · ${nama}`;
          const item = document.createElement('li');
          const tombol = document.createElement('button');
          tombol.type = 'button';
          tombol.className = 'text-left text-sm text-teal-800 hover:underline';
          tombol.textContent = label;
          tombol.addEventListener('click', () => {
            dibisukan = true;
            const { tr } = editor.state;
            editor.view.dispatch(tr.insertText(` [${label}]`, konteks.akhir).setMeta('pilihanIcd', true));
            editor.commands.focus();
            perbarui();
          });
          item.append(tombol);
          hasil.append(item);
        }
      } catch {
        if (!controller.signal.aborted) status.textContent = 'Katalog ICD tidak dapat dimuat.';
      }
    }, 300);
  }

  editor.on('selectionUpdate', perbarui);
  editor.on('update', ({ transaction }) => {
    if (!transaction.getMeta('pilihanIcd')) dibisukan = false;
    perbarui();
  });
}
