for (const wrapper of document.querySelectorAll('[data-katalog-obat]')) {
  const input = wrapper.querySelector('input');
  const pilihan = wrapper.querySelector('[data-pilihan-obat]');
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
    const q = input.value.trim();
    if (q.length < 2) return;
    const controller = new AbortController();
    pencarian = controller;
    timer = setTimeout(async () => {
      try {
        const response = await fetch('/farmasi/katalog-obat', {
          method: 'POST',
          headers: { 'X-CSRF-Token': token },
          body: new URLSearchParams({ q }),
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
  input.addEventListener('reset-katalog-obat', bersihkan);
}
