const penanda = /\b(?:kelurahan\/desa|kelurahan|kel\.?|desa)\s+/iu;
const wilayahLengkap = /\bKelurahan\/Desa ([^,\n]*)(, Kecamatan [^\n]*?, Provinsi [^,\n]+(?:, Kode Pos \d{5})?)(?=,|\n|$)/iu;
const setara = (a, b) => a.trim().replace(/\s+/g, ' ').toLowerCase() === b.trim().replace(/\s+/g, ' ').toLowerCase();

export function hapusRincianWilayah(sebelum, sesudah, kursor) {
  const wilayah = wilayahLengkap.exec(sebelum);
  if (!wilayah || sebelum === sesudah) return null;
  const sekarang = wilayahLengkap.exec(sesudah);
  if (sekarang && setara(sekarang[1], wilayah[1])) return null;
  const awalNama = wilayah.index + 'Kelurahan/Desa '.length;
  const akhirNama = awalNama + wilayah[1].length;
  const akhirWilayah = akhirNama + wilayah[2].length;
  let kiri = 0;
  while (kiri < Math.min(sebelum.length, sesudah.length) && sebelum[kiri] === sesudah[kiri]) kiri++;
  let kanan = 0;
  while (kanan < Math.min(sebelum.length, sesudah.length) - kiri
    && sebelum.at(-1 - kanan) === sesudah.at(-1 - kanan)) kanan++;
  const akhirEdit = sebelum.length - kanan;
  if (akhirEdit < awalNama || kiri > akhirNama || akhirEdit >= akhirWilayah) return null;
  // Editing the separator or a suffix field alone does not change the village.
  if (kiri === akhirNama && akhirEdit > akhirNama) return null;
  const delta = sesudah.length - sebelum.length;
  const potongAwal = Math.max(akhirNama, akhirEdit) + delta;
  const potongAkhir = akhirWilayah + delta;
  return {
    nilai: sesudah.slice(0, potongAwal) + sesudah.slice(potongAkhir),
    kursor: kursor - Math.max(0, Math.min(kursor, potongAkhir) - potongAwal),
  };
}

export function fragmenWilayah(nilai, kursor) {
  const lengkap = wilayahLengkap.exec(nilai);
  if (lengkap && kursor >= lengkap.index && kursor <= lengkap.index + lengkap[0].length) return null;
  const awalBaris = nilai.lastIndexOf('\n', kursor - 1) + 1;
  const akhirBaris = nilai.indexOf('\n', kursor);
  const baris = nilai.slice(awalBaris, akhirBaris === -1 ? undefined : akhirBaris);
  const lokal = kursor - awalBaris;
  const komaKiri = baris.lastIndexOf(',', lokal - 1);
  const komaKanan = baris.indexOf(',', lokal);
  const akhir = komaKanan === -1 ? baris.length : komaKanan;
  let awal = komaKiri + 1;
  let kecamatan = '';
  const segmen = baris.slice(awal, akhir);
  const kec = /^\s*(?:kecamatan|kec\.?)\s+(.*)$/iu.exec(segmen);
  if (kec && komaKiri !== -1) {
    kecamatan = kec[1].trim();
    awal = baris.lastIndexOf(',', komaKiri - 1) + 1;
  }
  const bagian = baris.slice(awal, kec ? komaKiri : akhir);
  const tanda = penanda.exec(bagian);
  const q = (tanda ? bagian.slice(tanda.index + tanda[0].length) : bagian).trim();
  if (!q || q.length < 2 || q.length > 80 || kecamatan.length > 80
      || !/^[\p{L}][\p{L}\p{M}.'’() -]*$/u.test(q)
      || /^(?:jl\.?|jalan|gang|gg\.?|dusun|rt|rw|kab\.?|kabupaten|kota|provinsi|kecamatan|kec\.?)\s/iu.test(q)) return null;
  const awalan = tanda ? tanda.index : bagian.length - bagian.trimStart().length;
  return { q, kecamatan, awal: awalBaris + awal + awalan, akhir: awalBaris + akhir };
}

export function teksWilayah(item) {
  return `Kelurahan/Desa ${item.kelurahan}, Kecamatan ${item.kecamatan}, ${item.kabupaten}, Provinsi ${item.provinsi}`
    + (item.kode_pos ? `, Kode Pos ${item.kode_pos}` : '');
}

export function pasangAutocompleteAlamat() {
  for (const [index, textarea] of [...document.querySelectorAll('textarea[data-alamat-pasien]')].entries()) {
    const form = textarea.form;
    const daftar = textarea.closest('[data-autocomplete-alamat]').querySelector('[data-kandidat-wilayah]');
    const status = textarea.closest('[data-autocomplete-alamat]').querySelector('[data-status-wilayah]');
    daftar.id = `kandidat-wilayah-${index + 1}`;
    textarea.setAttribute('aria-controls', daftar.id);
    textarea.setAttribute('aria-autocomplete', 'list');
    let sebelumnya = textarea.value;
    let timer;
    let permintaan;
    let opsi = [];
    let aktif = -1;
    let fragmen;
    let sedangMenyunting = false;

    function tutup() {
      clearTimeout(timer);
      permintaan?.abort();
      daftar.hidden = true;
      daftar.replaceChildren();
      textarea.removeAttribute('aria-activedescendant');
      status.textContent = '';
      opsi = [];
      aktif = -1;
    }

    function pilih(item) {
      const sebelum = textarea.value.slice(0, fragmen.awal);
      const sesudah = textarea.value.slice(fragmen.akhir);
      const wilayah = teksWilayah(item);
      if ((sebelum + wilayah + sesudah).length > textarea.maxLength) {
        status.textContent = 'Rincian wilayah tidak muat. Ringkas alamat terlebih dahulu.';
        return;
      }
      textarea.value = sebelum + wilayah + sesudah;
      sebelumnya = textarea.value;
      sedangMenyunting = false;
      tutup();
      textarea.focus();
      textarea.setSelectionRange(sebelum.length + wilayah.length, sebelum.length + wilayah.length);
      status.textContent = item.kode_pos ? 'Rincian wilayah dilengkapi.' : 'Rincian wilayah dilengkapi. Kode pos belum tersedia di referensi.';
    }

    function tampilkan(hasil, total) {
      opsi = hasil;
      daftar.replaceChildren(...hasil.map((item, posisi) => {
        const pilihan = document.createElement('div');
        pilihan.id = `${daftar.id}-${posisi}`;
        pilihan.dataset.posisi = posisi;
        pilihan.setAttribute('role', 'option');
        pilihan.setAttribute('aria-selected', 'false');
        pilihan.className = 'cursor-pointer px-3 py-2 hover:bg-ui-selection';
        const nama = document.createElement('strong');
        nama.className = 'block text-sm';
        nama.textContent = `${item.kelurahan} · Kec. ${item.kecamatan}`;
        const detail = document.createElement('span');
        detail.className = 'block text-xs text-ui-muted';
        detail.textContent = [item.kabupaten, item.provinsi, item.kode_pos].filter(Boolean).join(' · ');
        pilihan.append(nama, detail);
        return pilihan;
      }));
      daftar.hidden = !hasil.length;
      if (hasil.length) status.textContent = total > hasil.length
        ? `${total} kandidat. Perjelas nama atau tambahkan “, Kecamatan …”.`
        : `${total} kandidat wilayah.`;
    }

    function cari() {
      tutup();
      fragmen = fragmenWilayah(textarea.value, textarea.selectionStart);
      if (!fragmen) return;
      const nilai = textarea.value;
      const { q, kecamatan } = fragmen;
      timer = setTimeout(async () => {
        const controller = new AbortController();
        permintaan = controller;
        try {
          const respons = await fetch('/api/cari-wilayah', {
            method: 'POST',
            signal: controller.signal,
            body: new URLSearchParams({ q, kecamatan, csrf_token: form.elements.csrf_token.value }),
          });
          if (!respons.ok) throw new Error('Wilayah tidak dapat dimuat.');
          const { hasil, total } = await respons.json();
          if (controller.signal.aborted || textarea.value !== nilai || document.activeElement !== textarea) return;
          if (!sedangMenyunting && total === 1 && setara(hasil[0].kelurahan, q)
              && (!kecamatan || setara(hasil[0].kecamatan, kecamatan))) pilih(hasil[0]);
          else tampilkan(hasil, total);
        } catch {
          if (!controller.signal.aborted) status.textContent = 'Pencarian wilayah sedang tidak tersedia.';
        }
      }, 200);
    }

    textarea.addEventListener('input', event => {
      const diubah = hapusRincianWilayah(sebelumnya, textarea.value, textarea.selectionStart);
      if (diubah) {
        textarea.value = diubah.nilai;
        textarea.setSelectionRange(diubah.kursor, diubah.kursor);
        sedangMenyunting = true;
      }
      sebelumnya = textarea.value;
      if (!event.isComposing) cari();
    });
    textarea.addEventListener('compositionend', cari);
    textarea.addEventListener('blur', tutup);
    textarea.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        tutup();
      } else if (opsi.length && ['ArrowUp', 'ArrowDown'].includes(event.key)) {
        event.preventDefault();
        if (aktif >= 0) daftar.children[aktif].setAttribute('aria-selected', 'false');
        aktif = aktif < 0 && event.key === 'ArrowUp' ? opsi.length - 1
          : (aktif + (event.key === 'ArrowDown' ? 1 : -1) + opsi.length) % opsi.length;
        const pilihan = daftar.children[aktif];
        pilihan.setAttribute('aria-selected', 'true');
        textarea.setAttribute('aria-activedescendant', pilihan.id);
        pilihan.scrollIntoView({ block: 'nearest' });
      } else if (event.key === 'Enter' && aktif >= 0 && !event.isComposing) {
        event.preventDefault();
        pilih(opsi[aktif]);
      }
    });
    daftar.addEventListener('mousedown', event => event.preventDefault());
    daftar.addEventListener('click', event => {
      const pilihan = event.target.closest('[data-posisi]');
      if (pilihan) pilih(opsi[Number(pilihan.dataset.posisi)]);
    });
    form.addEventListener('reset', () => {
      tutup();
      sedangMenyunting = false;
      queueMicrotask(() => { sebelumnya = textarea.value; });
    });
  }
}
