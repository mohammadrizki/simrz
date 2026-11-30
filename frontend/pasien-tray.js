for (const form of document.querySelectorAll('[data-identitas-pasien]')) {
  const dasar = form.elements.dasar_identitas;
  const surat = form.querySelector('[data-surat-pengantar]');
  const grupNama = form.querySelector('[data-nama-identitas]');
  const grupNik = form.querySelector('[data-nik-identitas]');
  const catatanSementara = form.querySelector('[data-identitas-sementara]');
  const sosial = form.querySelector('[data-sosial-pasien]');

  function aturDasarIdentitas() {
    const melaluiSurat = dasar.value === 'surat_pengantar';
    const tidakDikenal = dasar.value === 'tidak_dikenal';
    const melaluiNik = dasar.value === 'nik';
    grupNama.hidden = tidakDikenal;
    grupNik.hidden = tidakDikenal;
    catatanSementara.hidden = !tidakDikenal;
    form.elements.nama_lengkap.disabled = tidakDikenal;
    form.elements.nama_lengkap.required = !tidakDikenal;
    form.elements.nik.disabled = tidakDikenal;
    surat.hidden = !melaluiSurat;
    surat.disabled = !melaluiSurat;
    form.elements.nik.required = melaluiNik;
    for (const isian of surat.querySelectorAll('input')) isian.required = melaluiSurat;
    for (const isian of sosial.querySelectorAll('input')) isian.required = melaluiNik;
  }

  dasar.addEventListener('change', aturDasarIdentitas);
  form.addEventListener('reset', () => queueMicrotask(aturDasarIdentitas));
  aturDasarIdentitas();
}

const nomorRM = document.getElementById('antrean-no-rm');
const pencarian = document.getElementById('cari-pasien-antrean');
const daftarKunjungan = document.getElementById('daftarkan-kunjungan');
const status = document.getElementById('status-pasien-baru');

function pilihPasien(noRM, nama) {
  nomorRM.value = noRM;
  pencarian.value = `${noRM} · ${nama}`;
  daftarKunjungan.disabled = false;
}

const trayCari = document.getElementById('tray-cari-pasien');
if (trayCari && pencarian) {
  const hasilPencarian = document.getElementById('pilihan-pasien');
  const tutupPencarian = document.getElementById('tutup-cari-pasien');

  function aturPosisiPencarian() {
    if (!trayCari.hidden) {
      trayCari.style.setProperty('--posisi-hasil-pasien', `${Math.ceil(pencarian.getBoundingClientRect().bottom) + 8}px`);
    }
  }

  function tutupHasil(kembalikanFokus = false) {
    trayCari.hidden = true;
    if (kembalikanFokus) pencarian.focus();
  }

  pencarian.addEventListener('input', () => {
    window.htmx?.trigger(pencarian, 'htmx:abort');
    nomorRM.value = '';
    daftarKunjungan.disabled = true;
    status.textContent = '';
    const kataKunci = pencarian.value.trim();
    hasilPencarian.textContent = kataKunci ? 'Mencari pasien…' : '';
    trayCari.hidden = !kataKunci;
    aturPosisiPencarian();
  });
  pencarian.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !nomorRM.value) event.preventDefault();
    if (event.key === 'ArrowDown' && !trayCari.hidden) {
      const hasilPertama = hasilPencarian.querySelector('[data-pilih-rm]');
      if (hasilPertama) {
        event.preventDefault();
        hasilPertama.focus();
      }
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !trayCari.hidden &&
        (event.target === pencarian || trayCari.contains(event.target))) {
      event.preventDefault();
      tutupHasil(true);
    }
  });
  window.addEventListener('resize', aturPosisiPencarian);
  window.addEventListener('scroll', aturPosisiPencarian, { passive: true });
  tutupPencarian.addEventListener('click', () => tutupHasil(true));
  trayCari.addEventListener('click', (event) => {
    const hasil = event.target.closest('[data-pilih-rm]');
    if (!hasil) return;
    pilihPasien(hasil.dataset.pilihRm, hasil.dataset.pilihNama);
    tutupHasil(true);
  });
}

const tray = document.getElementById('tray-pasien-baru');
const buka = document.getElementById('buka-pasien-baru');

if (tray && buka) {
  const form = document.getElementById('form-pasien-tray');
  const galat = document.getElementById('galat-pasien-baru');
  const tutup = document.getElementById('tutup-pasien-baru');
  const simpan = form.querySelector('button[type="submit"]');
  let tersimpan;

  buka.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    galat.hidden = true;
    tray.showModal();
    (form.elements.nama_lengkap.disabled ? form.elements.dasar_identitas : form.elements.nama_lengkap).focus();
  });
  tutup.addEventListener('click', () => tray.close());
  tray.addEventListener('cancel', (event) => {
    if (simpan.disabled) event.preventDefault();
  });
  tray.addEventListener('close', () => {
    if (tersimpan) {
      pilihPasien(tersimpan.no_rm, tersimpan.nama_lengkap);
      status.textContent = `${tersimpan.nama_lengkap} tersimpan · No. RM ${tersimpan.no_rm}`;
      tersimpan = undefined;
      pencarian.focus();
    } else {
      buka.focus();
    }
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (simpan.disabled) return;
    galat.hidden = true;
    simpan.disabled = true;
    tutup.disabled = true;
    try {
      const respons = await fetch(form.action, {
        method: 'POST',
        headers: { Accept: 'application/json' },
        body: new FormData(form),
        redirect: 'manual',
      });
      if (respons.type === 'opaqueredirect' || respons.status === 403) {
        throw new Error('Sesi tidak tersedia. Muat ulang halaman sebelum mencoba kembali.');
      }
      const hasil = await respons.json();
      if (!respons.ok) throw new Error(typeof hasil.detail === 'string' ? hasil.detail : 'Periksa kembali data pasien.');
      tersimpan = hasil;
      form.reset();
      tray.close();
    } catch (error) {
      galat.textContent = error instanceof TypeError || error instanceof SyntaxError
        ? 'Penyimpanan belum terkonfirmasi. Cari pasien sebelum mencoba kembali.'
        : error.message;
      galat.hidden = false;
    } finally {
      simpan.disabled = false;
      tutup.disabled = false;
    }
  });
}

const formKunjungan = document.getElementById('form-daftar-kunjungan');
if (formKunjungan) {
  const pesan = document.getElementById('status-kunjungan');
  const galat = document.getElementById('galat-kunjungan');
  let percobaan;
  let menyimpan = false;

  formKunjungan.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (menyimpan || !nomorRM.value) return;

    const data = new FormData(formKunjungan);
    const konteks = ['no_rm', 'unit_layanan_id', 'penjamin_id', 'dokter_id'].map(nama => data.get(nama)).join('|');
    if (!percobaan || percobaan.konteks !== konteks) {
      percobaan = { konteks, id: crypto.randomUUID?.() };
    }
    if (percobaan.id) data.set('id_permintaan', percobaan.id);

    menyimpan = true;
    daftarKunjungan.disabled = true;
    pencarian.readOnly = true;
    galat.hidden = true;
    pesan.replaceChildren();
    try {
      const respons = await fetch(formKunjungan.action, {
        method: 'POST',
        headers: { Accept: 'application/json' },
        body: data,
        redirect: 'manual',
      });
      if (respons.type === 'opaqueredirect' || respons.status === 403) {
        throw new Error('Sesi tidak tersedia. Muat ulang halaman sebelum mencoba kembali.');
      }
      const hasil = await respons.json();
      if (!respons.ok) throw new Error(typeof hasil.detail === 'string' ? hasil.detail : 'Periksa kembali isian kunjungan.');

      // If the user chose another patient while this request was pending, keep the new selection.
      if (nomorRM.value === data.get('no_rm')) {
        nomorRM.value = '';
        pencarian.value = '';
        status.textContent = '';
      }
      percobaan = undefined;
      const tautan = document.createElement('a');
      tautan.href = hasil.url;
      tautan.className = 'underline';
      tautan.textContent = 'Buka kunjungan';
      pesan.append('Kunjungan terdaftar. ', tautan);
      window.htmx?.trigger(document.getElementById('tabel-antrean'), 'antrean:refresh', { langsung: true });
      pencarian.focus();
    } catch (error) {
      galat.textContent = error instanceof TypeError || error instanceof SyntaxError
        ? 'Pendaftaran belum terkonfirmasi. Coba lagi dengan isian yang sama.'
        : error.message;
      galat.hidden = false;
    } finally {
      menyimpan = false;
      pencarian.readOnly = false;
      daftarKunjungan.disabled = !nomorRM.value;
    }
  });
}
