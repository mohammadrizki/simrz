const penandaBagian = /^\s*([SOAP])\s*(?:\([^)]*\)\s*)?:\s*/i;
const penandaResep = /^(?:R\s*\/\s*:?|(?:obat|resep)\s*:)\s*/i;
const kekuatan = /^([\p{L}][\p{L}\p{N} .+()/\-]*?\s+\d+(?:[.,]\d+)?\s*(?:mcg|µg|mg|g|ml|iu|%)(?:\s*\/\s*\d*(?:[.,]\d+)?\s*(?:ml|g))?)(?:\s+|$)(.*)$/iu;
const bukanResep = /^(?:(?:bila|jika|evaluasi|pertimbangkan|edukasi|hindari|hentikan|stop|tunda|riwayat|alergi|tidak|jangan|tanpa|ganti|ubah|kontrol|rujuk|observasi|konsultasi)\b)/i;

const nomorResep = /^(.+?)\s+No\.?\s+(\S+)(?:\s+([^\d\s].*))?$/i;
const signaResep = /^S\s*\.\s*\S/i;
const angkaRomawi = { I: 1, V: 5, X: 10, L: 50, C: 100, D: 500, M: 1000 };

function jumlahResep(teks) {
  if (/^\d+$/.test(teks)) return teks;
  const romawi = teks.toUpperCase();
  if (!/^[IVXLCDM]+$/.test(romawi) || !/^M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$/.test(romawi)) {
    return '';
  }
  const angka = [...romawi].map(huruf => angkaRomawi[huruf]);
  return String(angka.reduce((jumlah, nilai, index) => jumlah + (nilai < angka[index + 1] ? -nilai : nilai), 0));
}

export function bacaBarisResep(baris) {
  const teks = baris.trim();
  const penanda = teks.match(penandaResep);
  const isi = teks.slice(penanda?.[0].length ?? 0).trim();
  if (!isi || bukanResep.test(isi)) return null;

  const nomor = penanda && !isi.includes('|') ? isi.match(nomorResep) : null;
  if (nomor) {
    const [, obat, jumlah, satuan = ''] = nomor;
    return { obat: obat.trim(), aturan_pakai: '', jumlah: jumlahResep(jumlah), satuan };
  }


  const [nama, aturan = '', kuantitas = '', ...tambahan] = isi.split('|').map((bagian) => bagian.trim());
  if (!nama) return null;
  const dosis = nama.match(kekuatan);
  if (!penanda && (!dosis || !/^\d+\s*[x×]\s*\d/i.test(dosis[2] || aturan))) return null;
  const jumlah = tambahan.length ? null : kuantitas.match(/^(\d+)\s+([^\d\s].*)$/);
  return {
    obat: dosis && !aturan ? dosis[1] : nama,
    aturan_pakai: aturan || dosis?.[2] || '',
    jumlah: jumlah?.[1] ?? '',
    satuan: jumlah?.[2] ?? '',
  };
}

export function kandidatResep(teks) {
  let bagian;
  let resepSebelumnya;
  const hasil = new Map();

  function simpan(sumber, isian) {
    if (!hasil.has(sumber)) hasil.set(sumber, isian);
  }

  for (const baris of teks.split('\n')) {
    const judul = baris.match(penandaBagian);
    if (judul) bagian = judul[1].toUpperCase();
    const sumber = baris.slice(judul?.[0].length ?? 0).trim();

    if (resepSebelumnya) {
      const [barisObat, isian] = resepSebelumnya;
      resepSebelumnya = undefined;
      if (!judul && bagian === 'P' && signaResep.test(sumber)) {
        simpan(`${barisObat}\n${sumber}`, { ...isian, aturan_pakai: sumber });
        continue;
      }
      simpan(barisObat, isian);
    }

    if (bagian !== 'P') continue;
    const isian = bacaBarisResep(sumber);
    if (!isian) continue;
    if (penandaResep.test(sumber) && !isian.aturan_pakai) resepSebelumnya = [sumber, isian];
    else simpan(sumber, isian);
  }
  if (resepSebelumnya) simpan(...resepSebelumnya);
  return hasil;
}

export function namaStokDiKursor(teks) {
  let bagian;
  let sumber = '';
  for (const baris of teks.split('\n')) {
    const judul = baris.match(penandaBagian);
    if (judul) bagian = judul[1].toUpperCase();
    sumber = baris.slice(judul?.[0].length ?? 0).trim();
  }
  const penanda = sumber.match(penandaResep);
  if (bagian !== 'P' || !penanda || sumber.includes('|')) return '';
  return sumber.slice(penanda[0].length).split(/\s+No\.?(?:\s|$)/i)[0].trim();
}

function formatNomor(sumber) {
  const baris = sumber.split('\n')[0];
  const penanda = baris.match(penandaResep);
  return Boolean(penanda && !baris.includes('|') && nomorResep.test(baris.slice(penanda[0].length)));
}

function pasangStokResep(editor, panel, perbaruiTray) {
  const info = panel.querySelector('[data-status-stok-resep]');
  const pilihan = panel.querySelector('[data-pilihan-stok-resep]');
  const token = panel.closest('form').elements.csrf_token.value;
  const hasil = new Map();
  const terpilih = new Map();
  const memuat = new Map();
  let timer;

  function cari(nama) {
    if (nama.length < 2 || nama.length > 500 || hasil.has(nama) || memuat.has(nama)) return;
    const proses = fetch(panel.dataset.url, {
      method: 'POST', headers: { 'X-CSRF-Token': token }, body: new URLSearchParams({ q: nama }),
    }).then(async respons => {
      if (!respons.ok) throw new Error('Stok tidak dapat dimuat.');
      hasil.set(nama, await respons.json());
    }).catch(() => hasil.set(nama, null)).finally(() => {
      memuat.delete(nama);
      tampilkan();
      perbaruiTray();
    });
    memuat.set(nama, proses);
  }

  function pilihanStok(nama) {
    if (terpilih.has(nama)) return terpilih.get(nama);
    const tepat = hasil.get(nama)?.filter(item => item.tepat);
    return tepat?.length === 1 ? tepat[0] : null;
  }

  function namaAktif() {
    const { doc, selection } = editor.state;
    return editor.isFocused && selection.empty ? namaStokDiKursor(doc.textBetween(0, selection.from, '\n', '\n')) : '';
  }

  function pilihSediaan(nama, item) {
    terpilih.set(nama, item);
    if (!item.tepat) {
      const { doc, selection: { $from }, tr } = editor.state;
      const awal = $from.start();
      const sebelum = doc.textBetween(awal, $from.pos, '\n', '\n');
      const awalBaris = awal + sebelum.lastIndexOf('\n') + 1;
      const baris = doc.textBetween(awalBaris, $from.end(), '\n', '\n').split('\n')[0];
      const judul = baris.match(penandaBagian)?.[0].length ?? 0;
      const barisResep = baris.slice(judul);
      const spasi = barisResep.length - barisResep.trimStart().length;
      const penanda = barisResep.trimStart().match(penandaResep);
      if (penanda && namaStokDiKursor(doc.textBetween(0, $from.pos, '\n', '\n')) === nama) {
        const mulai = awalBaris + judul + spasi + penanda[0].length;
        const obat = baris.slice(mulai - awalBaris).split(/\s+No\.?(?:\s|$)/i)[0].trimEnd();
        terpilih.set(item.nama, item);
        editor.view.dispatch(tr.insertText(item.nama, mulai, mulai + obat.length));
      }
    }
    editor.commands.focus();
    tampilkan();
    perbaruiTray();
  }

  function tampilkan(nama = namaAktif()) {
    panel.hidden = nama.length < 2;
    pilihan.replaceChildren();
    if (panel.hidden) return;
    const daftar = hasil.get(nama);
    const stok = pilihanStok(nama);
    if (stok) {
      info.textContent = `Sediaan terpilih: ${stok.nama} · ${stok.satuan}`;
    } else if (!hasil.has(nama)) {
      info.textContent = 'Mencari sediaan di stok lokasi…';
    } else if (!daftar?.length) {
      info.textContent = daftar ? 'Tidak ada sediaan yang cocok di stok lokasi.' : 'Stok belum dapat dimuat.';
    } else {
      info.textContent = 'Konfirmasi sediaan yang dimaksud.';
    }
    for (const item of daftar ?? []) {
      if (item === stok && daftar.length === 1) continue;
      const li = document.createElement('li');
      const tombol = document.createElement('button');
      tombol.type = 'button';
      tombol.className = 'text-left text-sm text-teal-800 hover:underline';
      tombol.textContent = `${item.nama} · ${item.satuan} · ${item.kode}`;
      tombol.addEventListener('mousedown', event => event.preventDefault());
      tombol.addEventListener('click', () => pilihSediaan(nama, item));
      li.append(tombol);
      pilihan.append(li);
    }
  }

  function jadwalkan() {
    clearTimeout(timer);
    const nama = namaAktif();
    tampilkan(nama);
    timer = setTimeout(() => cari(nama), 250);
  }
  editor.on('update', jadwalkan);
  editor.on('selectionUpdate', jadwalkan);
  editor.on('focus', jadwalkan);
  editor.on('blur', ({ event }) => {
    if (!panel.contains(event.relatedTarget)) panel.hidden = true;
  });

  return { cari, pilihanStok, hasil };
}

export function pasangTrayResep(editor, tray) {
  if (!tray) return;
  const form = tray.querySelector('form');
  const sumber = tray.querySelector('[data-sumber-resep]');
  const pilihan = tray.querySelector('[data-pilihan-resep]');
  const status = tray.querySelector('[role="status"]');
  const pemberitahuan = document.getElementById('status-resep-soap');
  const tombol = form.querySelector('button[type="submit"]');
  const isian = ['obat', 'aturan_pakai', 'jumlah', 'satuan'].map((nama) => form.elements[nama]);
  const terkirim = new Set();
  const perubahan = new Map();
  let daftar = new Map();
  let aktif;
  let diedit = false;
  let sibuk = false;
  let perluKonfirmasi = false;
  let timer;
  const panelStok = document.getElementById('saran-stok-resep');
  const stokResep = panelStok && pasangStokResep(editor, panelStok, sinkronkan);

  function isianResep(teks) {
    const isian = perubahan.get(teks) ?? daftar.get(teks);
    if (!stokResep || !formatNomor(teks)) return isian;
    const stok = stokResep.pilihanStok(daftar.get(teks).obat);
    return stok ? { ...isian, obat: stok.nama, satuan: stok.satuan } : { ...isian, satuan: '' };
  }

  function isiStok(tampilkanStatus = true) {
    if (!stokResep || !aktif || !daftar.has(aktif)) return;
    const tradisional = formatNomor(aktif);
    form.elements.obat.readOnly = tradisional;
    form.elements.satuan.readOnly = tradisional;
    if (!tradisional) return;
    const { obat, satuan } = isianResep(aktif);
    form.elements.obat.value = obat;
    form.elements.satuan.value = satuan;
    if (!tampilkanStatus) return;
    const hasil = stokResep.hasil.get(daftar.get(aktif).obat);
    if (satuan) status.textContent = '';
    else if (!stokResep.hasil.has(daftar.get(aktif).obat)) status.textContent = 'Mencari sediaan di stok lokasi…';
    else status.textContent = hasil?.length
      ? 'Pilih sediaan dari autocomplete pada baris R/ di bagian P.'
      : 'Sediaan belum ditemukan di stok lokasi. Periksa nama dan kekuatan obat.';
  }

  function isiResep(teks) {
    aktif = teks;
    diedit = perubahan.has(teks);
    perluKonfirmasi = false;
    pilihan.value = teks;
    sumber.textContent = teks;
    for (const [nama, nilai] of Object.entries(isianResep(teks))) form.elements[nama].value = nilai;
    form.elements.obat.dispatchEvent(new Event('reset-katalog-obat'));
    status.textContent = '';
    isiStok();
    tombol.disabled = false;
    const panel = tray.closest('.workspace-right-sidebar');
    const kosong = !panel?.querySelector(':scope > :not([hidden])');
    tray.hidden = false;
    if (kosong) tray.dispatchEvent(new Event('workspace:expand-panel', { bubbles: true }));
  }

  function sinkronkan() {
    daftar = kandidatResep(editor.getText({ blockSeparator: '\n' }));
    for (const [sumber, isian] of daftar) {
      if (formatNomor(sumber)) stokResep?.cari(isian.obat);
    }
    const tersedia = [...daftar.keys()].filter((teks) => !terkirim.has(teks));
    if (sibuk) return;
    tombol.textContent = tersedia.length > 1 ? `Kirim ${tersedia.length} obat` : 'Kirim resep';
    const opsi = tersedia.map((teks) => new Option(teks, teks));
    if (aktif && !daftar.has(aktif) && diedit && !tray.hidden) {
      opsi.unshift(new Option(aktif, aktif));
    }
    pilihan.size = Math.max(1, Math.min(opsi.length, 5));
    pilihan.replaceChildren(...opsi);
    if (aktif && !tray.hidden && (daftar.has(aktif) || diedit)) {
      pilihan.value = aktif;
      if (!daftar.has(aktif)) {
        perluKonfirmasi = true;
        status.textContent = 'Baris P sudah berubah. Pilih baris terbaru sebelum mengirim.';
        tombol.disabled = true;
      } else if (perluKonfirmasi) {
        perluKonfirmasi = false;
        status.textContent = '';
        tombol.disabled = false;
      }
      if (!perluKonfirmasi) isiStok();
      return;
    }
    const berikut = tersedia[0];
    if (berikut) isiResep(berikut);
    else {
      tray.hidden = true;
      aktif = undefined;
    }
  }

  editor.on('update', () => {
    clearTimeout(timer);
    timer = setTimeout(sinkronkan, 650);
  });
  pilihan.addEventListener('change', () => {
    if (daftar.has(pilihan.value)) isiResep(pilihan.value);
  });
  for (const input of isian) input.addEventListener('input', () => {
    if (!aktif) return;
    diedit = true;
    perubahan.set(aktif, Object.fromEntries(isian.map((field) => [field.name, field.value])));
  });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (sibuk || !aktif || perluKonfirmasi) return;
    sinkronkan();
    if (!aktif || perluKonfirmasi) return;
    const sumberKirim = [...daftar.keys()].filter((teks) => !terkirim.has(teks));
    if (sumberKirim.length > 50) {
      status.textContent = 'Satu pengiriman dapat memuat hingga 50 obat.';
      return;
    }
    const item = sumberKirim.map(isianResep);
    const kurang = item.findIndex(({ obat, aturan_pakai, jumlah, satuan }) =>
      !obat.trim() || obat.length > 500 || !aturan_pakai.trim() || aturan_pakai.length > 250
      || !/^\d+$/.test(jumlah) || Number(jumlah) < 1 || Number(jumlah) > 2147483647
      || !satuan.trim() || satuan.length > 40);
    if (kurang !== -1) {
      isiResep(sumberKirim[kurang]);
      if (!formatNomor(sumberKirim[kurang]) || item[kurang].satuan) {
        status.textContent = `Lengkapi isian obat ${kurang + 1} sebelum mengirim daftar.`;
      }
      form.reportValidity();
      return;
    }
    sibuk = true;
    tombol.disabled = true;
    pilihan.disabled = true;
    for (const input of isian) input.readOnly = true;
    status.textContent = 'Mengirim resep…';
    try {
      const respons = await fetch(form.action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': form.elements.csrf_token.value },
        body: JSON.stringify({ id_permintaan: form.elements.id_permintaan.value, item }),
        redirect: 'error',
      });
      if (!respons.ok) {
        status.textContent = respons.status === 409
          ? 'Resep tidak dapat dikirim. Periksa status kunjungan dan resep yang sudah tersimpan.'
          : 'Resep belum dikirim. Periksa isian dan sesi Anda.';
        return;
      }
      const hasil = await respons.json();
      form.elements.id_permintaan.value = hasil.id_permintaan_berikut;
      for (const teks of sumberKirim) terkirim.add(teks);
      status.textContent = 'Resep terkirim ke Farmasi.';
      pemberitahuan.hidden = false;
      pemberitahuan.textContent = `${hasil.jumlah_item} obat terkirim ke Farmasi. Draf SOAP tetap terbuka.`;
      aktif = undefined;
      diedit = false;
    } catch {
      status.textContent = 'Pengiriman belum terkonfirmasi. Coba kirim kembali.';
    } finally {
      sibuk = false;
      tombol.disabled = false;
      pilihan.disabled = false;
      for (const input of isian) input.readOnly = false;
      if (aktif) isiStok(false);
      if (!aktif) {
        const fokusDiTray = tray.contains(document.activeElement);
        sinkronkan();
        if (tray.hidden && fokusDiTray) editor.commands.focus();
        else if (!tray.hidden && fokusDiTray) pilihan.focus();
      }
    }
  });
}
