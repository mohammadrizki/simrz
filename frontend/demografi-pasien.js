const normalisasi = teks => teks.toLocaleLowerCase('id').replace(/[\s()/.-]+/g, ' ').trim();

export function pasangPencarianDemografi(scope) {
  for (const select of scope.querySelectorAll('[data-demografi-search]')) {
    const id = `demografi-${document.querySelectorAll('[data-demografi-input]').length + 1}`;
    const input = document.createElement('input');
    input.type = 'text';
    input.className = select.className;
    input.dataset.demografiInput = '';
    input.autocomplete = 'off';
    input.placeholder = `Cari ${select.dataset.demografiSearch.toLocaleLowerCase('id')}`;
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-label', select.dataset.demografiSearch);
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', id);
    input.setAttribute('aria-expanded', 'false');

    const daftar = document.createElement('div');
    daftar.id = id;
    daftar.className = 'demografi-kandidat rounded-lg border border-ui-line bg-white text-ui-text shadow-lg';
    daftar.setAttribute('role', 'listbox');
    daftar.setAttribute('aria-label', select.dataset.demografiSearch);
    daftar.hidden = true;
    const kontrol = document.createElement('span');
    kontrol.className = 'relative block min-w-0';
    kontrol.append(input, daftar);
    select.after(kontrol);
    select.hidden = true;
    select.required = false;
    input.value = select.value;

    const opsi = [...select.options].filter(option => option.value);
    let hasil = [];
    let aktif = -1;

    function tutup() {
      daftar.hidden = true;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
      aktif = -1;
    }

    function tampilkan(semua = false) {
      const kata = normalisasi(input.value);
      hasil = opsi.filter(option => semua || normalisasi(option.label).includes(kata));
      hasil.sort((a, b) => Number(normalisasi(b.label).startsWith(kata)) - Number(normalisasi(a.label).startsWith(kata)));
      aktif = -1;
      input.removeAttribute('aria-activedescendant');
      daftar.replaceChildren(...hasil.map((option, index) => {
        const item = document.createElement('div');
        item.id = `${id}-${index}`;
        item.dataset.index = index;
        item.className = 'cursor-pointer px-3 py-2 hover:bg-ui-selection';
        item.setAttribute('role', 'option');
        item.setAttribute('aria-selected', 'false');
        item.textContent = option.label;
        return item;
      }));
      if (!hasil.length) daftar.textContent = 'Tidak ada pilihan yang cocok.';
      daftar.hidden = false;
      input.setAttribute('aria-expanded', 'true');
    }

    function pilih(option) {
      const nilai = option?.value || '';
      input.value = nilai;
      input.setCustomValidity('');
      if (select.value !== nilai) {
        select.value = nilai;
        select.dispatchEvent(new Event('change', { bubbles: true }));
      }
      tutup();
    }

    function cocok() {
      const kata = normalisasi(input.value);
      if (!kata) return null;
      return opsi.find(option => normalisasi(option.value) === kata) ??
        (hasil.length === 1 ? hasil[0] : null);
    }

    input.addEventListener('focus', () => input.select());
    input.addEventListener('click', () => { if (daftar.hidden) tampilkan(true); });
    input.addEventListener('input', () => {
      input.setCustomValidity(input.value.trim() ? 'Pilih salah satu saran yang tersedia.' : '');
      tampilkan();
    });
    input.addEventListener('blur', () => {
      if (input.value === select.value) {
        input.setCustomValidity('');
        tutup();
      } else if (!input.value.trim() || cocok()) {
        pilih(cocok());
      } else {
        tutup();
      }
    });

    input.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key === 'Escape') {
        pilih(opsi.find(option => option.value === select.value));
        return;
      }
      if (event.key === 'Tab') {
        const option = !daftar.hidden && aktif >= 0 ? hasil[aktif] : cocok();
        if (option || !input.value.trim()) pilih(option);
        return;
      }
      if (event.key === 'Enter' && !daftar.hidden) {
        event.preventDefault();
        if (hasil.length) pilih(hasil[aktif] ?? cocok() ?? hasil[0]);
        return;
      }
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      event.preventDefault();
      if (daftar.hidden) tampilkan(input.value === select.value);
      if (!hasil.length) return;
      if (aktif >= 0) daftar.children[aktif].setAttribute('aria-selected', 'false');
      const langkah = event.key === 'ArrowDown' ? 1 : -1;
      aktif = aktif < 0 && langkah < 0 ? hasil.length - 1 : (aktif + langkah + hasil.length) % hasil.length;
      const item = daftar.children[aktif];
      item.setAttribute('aria-selected', 'true');
      input.setAttribute('aria-activedescendant', item.id);
      item.scrollIntoView({ block: 'nearest' });
    });

    daftar.addEventListener('mousedown', event => event.preventDefault());
    daftar.addEventListener('click', event => {
      const item = event.target.closest('[data-index]');
      if (item) pilih(hasil[Number(item.dataset.index)]);
    });
    select.form.addEventListener('reset', () => queueMicrotask(() => {
      input.value = select.value;
      input.setCustomValidity('');
      tutup();
    }));
  }
}
