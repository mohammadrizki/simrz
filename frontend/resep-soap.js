const penandaBagian = /^\s*([SOAP])\s*(?:\([^)]*\)\s*)?:\s*/i;
const penandaResep = /^(?:R\s*\/\s*:?|(?:obat|resep)\s*:)\s*/i;
const kekuatan = /^([\p{L}][\p{L}\p{N} .+()/\-]*?\s+\d+(?:[.,]\d+)?\s*(?:mcg|µg|mg|g|ml|iu|%)(?:\s*\/\s*\d*(?:[.,]\d+)?\s*(?:ml|g))?)(?:\s+|$)(.*)$/iu;
const bukanResep = /^(?:(?:bila|jika|evaluasi|pertimbangkan|edukasi|hindari|hentikan|stop|tunda|riwayat|alergi|tidak|jangan|tanpa|ganti|ubah|kontrol|rujuk|observasi|konsultasi)\b)/i;

export function bacaBarisResep(baris) {
  const teks = baris.trim();
  const penanda = teks.match(penandaResep);
  const isi = teks.slice(penanda?.[0].length ?? 0).trim();
  if (!isi || bukanResep.test(isi)) return null;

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
  const hasil = new Map();
  for (const baris of teks.split('\n')) {
    const judul = baris.match(penandaBagian);
    if (judul) bagian = judul[1].toUpperCase();
    if (bagian !== 'P') continue;
    const sumber = baris.slice(judul?.[0].length ?? 0).trim();
    const isian = bacaBarisResep(sumber);
    if (isian && !hasil.has(sumber)) hasil.set(sumber, isian);
  }
  return hasil;
}

export function pasangTrayResep(editor, tray) {
  if (!tray) return;
  const form = tray.querySelector('form');
  const sumber = tray.querySelector('[data-sumber-resep]');
  const pilihan = tray.querySelector('[data-pilihan-resep]');
  const status = tray.querySelector('[role="status"]');
  const pemberitahuan = document.getElementById('status-resep-soap');
  const tombol = form.querySelector('button[type="submit"]');
  const tutup = tray.querySelector('[data-tutup-resep]');
  const buka = document.getElementById('buka-tray-resep');
  const isian = ['obat', 'aturan_pakai', 'jumlah', 'satuan'].map((nama) => form.elements[nama]);
  const dibatalkan = new Set();
  const terkirim = new Set();
  const perubahan = new Map();
  let daftar = new Map();
  let aktif;
  let diedit = false;
  let sibuk = false;
  let perluKonfirmasi = false;
  let timer;

  function isiResep(teks) {
    aktif = teks;
    diedit = perubahan.has(teks);
    perluKonfirmasi = false;
    pilihan.value = teks;
    sumber.textContent = teks;
    for (const [nama, nilai] of Object.entries(perubahan.get(teks) ?? daftar.get(teks))) form.elements[nama].value = nilai;
    form.elements.obat.dispatchEvent(new Event('reset-katalog-obat'));
    status.textContent = '';
    tombol.disabled = false;
    tray.hidden = false;
    buka.setAttribute('aria-expanded', 'true');
  }

  function sinkronkan() {
    daftar = kandidatResep(editor.getText({ blockSeparator: '\n' }));
    const tersedia = [...daftar.keys()].filter((teks) => !terkirim.has(teks));
    if (sibuk) return;
    tombol.textContent = tersedia.length > 1 ? `Kirim ${tersedia.length} obat` : 'Kirim resep';
    buka.hidden = !tersedia.length;
    buka.setAttribute('aria-expanded', String(!tray.hidden));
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
      return;
    }
    const berikut = tersedia.find((teks) => !dibatalkan.has(teks));
    if (berikut) isiResep(berikut);
    else {
      tray.hidden = true;
      buka.setAttribute('aria-expanded', 'false');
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
  buka.addEventListener('click', () => {
    dibatalkan.clear();
    sinkronkan();
    if (!tray.hidden) pilihan.focus();
  });
  function tutupTray() {
    for (const teks of daftar.keys()) dibatalkan.add(teks);
    const fokusDiTray = tray.contains(document.activeElement);
    tray.hidden = true;
    buka.setAttribute('aria-expanded', 'false');
    aktif = undefined;
    diedit = false;
    if (fokusDiTray) editor.commands.focus();
  }

  tutup.addEventListener('click', tutupTray);
  tray.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !sibuk) tutupTray();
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
    const item = sumberKirim.map((teks) => perubahan.get(teks) ?? daftar.get(teks));
    const kurang = item.findIndex(({ obat, aturan_pakai, jumlah, satuan }) =>
      !obat.trim() || obat.length > 150 || !aturan_pakai.trim() || aturan_pakai.length > 250
      || !/^\d+$/.test(jumlah) || Number(jumlah) < 1 || Number(jumlah) > 2147483647
      || !satuan.trim() || satuan.length > 40);
    if (kurang !== -1) {
      isiResep(sumberKirim[kurang]);
      status.textContent = `Lengkapi isian obat ${kurang + 1} sebelum mengirim daftar.`;
      form.reportValidity();
      return;
    }
    sibuk = true;
    tombol.disabled = true;
    tutup.disabled = true;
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
      tutup.disabled = false;
      pilihan.disabled = false;
      for (const input of isian) input.readOnly = false;
      if (!aktif) {
        const fokusDiTray = tray.contains(document.activeElement);
        sinkronkan();
        if (tray.hidden && fokusDiTray) editor.commands.focus();
        else if (!tray.hidden && fokusDiTray) pilihan.focus();
      }
    }
  });
}
