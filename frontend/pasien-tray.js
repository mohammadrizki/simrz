import { pasangPencarianDemografi } from './demografi-pasien.js';

for (const form of document.querySelectorAll('[data-identitas-pasien]')) {
  const dasar = form.elements.dasar_identitas;
  const surat = form.querySelector('[data-surat-pengantar]');
  const grupNama = form.querySelector('[data-nama-identitas]');
  const grupNik = form.querySelector('[data-nik-identitas]');
  const catatanSementara = form.querySelector('[data-identitas-sementara]');
  const sosial = form.querySelector('[data-sosial-pasien]');
  pasangPencarianDemografi(sosial);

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
    for (const isian of sosial.querySelectorAll('[data-demografi-input], select:not([hidden])')) isian.required = melaluiNik;
    aturPekerjaanLainnya();
  }

  function aturPekerjaanLainnya() {
    const aktif = form.elements.pekerjaan.value === 'Lainnya';
    sosial.querySelector('[data-pekerjaan-lainnya]').hidden = !aktif;
    form.elements.pekerjaan_lainnya.disabled = !aktif;
    form.elements.pekerjaan_lainnya.required = aktif;
  }

  form.elements.pekerjaan.addEventListener('change', aturPekerjaanLainnya);
  dasar.addEventListener('change', aturDasarIdentitas);
  form.addEventListener('reset', () => queueMicrotask(aturDasarIdentitas));
  aturDasarIdentitas();
}

const nomorRM = document.getElementById('antrean-no-rm');
const pencarian = document.getElementById('cari-pasien-antrean');
const daftarKunjungan = document.getElementById('daftarkan-kunjungan');
const status = document.getElementById('status-pasien-baru');

const sidebar = document.getElementById('antrean-sidebar');
const hasilPencarian = document.getElementById('pilihan-pasien');
const tray = document.getElementById('tray-pasien-baru');
const panelKunjungan = document.getElementById('panel-daftar-kunjungan');
const buka = document.getElementById('buka-pasien-baru');

function tampilkanPanel(panel, bentangkan = true) {
  for (const bagian of sidebar.children) bagian.hidden = bagian !== panel;
  if (panel && bentangkan) panel.dispatchEvent(new Event('workspace:expand-panel', { bubbles: true }));
}

function pilihPasien(noRM, nama) {
  nomorRM.value = noRM;
  pencarian.value = `${noRM} · ${nama}`;
  document.getElementById('identitas-pendaftaran').textContent = `${nama} · No. RM ${noRM}`;
  daftarKunjungan.disabled = false;
  tutupHasilPencarian();
  panelKunjungan.hidden = false;
  document.getElementById('layanan-pendaftaran').focus();
}

function tutupHasilPencarian() {
  window.htmx?.trigger(pencarian, 'htmx:abort');
  hasilPencarian.hidden = true;
  hasilPencarian.replaceChildren();
}

if (hasilPencarian) {
  const areaPencarian = document.getElementById('pencarian-antrean');
  const form = document.getElementById('form-pasien-tray');
  const galat = document.getElementById('galat-pasien-baru');
  const simpan = form.querySelector('button[type="submit"]');

  pencarian.addEventListener('input', () => {
    tutupHasilPencarian();
    hasilPencarian.hidden = !pencarian.value.trim();
    nomorRM.value = '';
    daftarKunjungan.disabled = true;
    panelKunjungan.hidden = true;
    status.textContent = '';
  });
  pencarian.addEventListener('htmx:beforeRequest', (event) => {
    if (hasilPencarian.hidden) event.preventDefault();
  });
  areaPencarian.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !hasilPencarian.hidden) {
      event.preventDefault();
      pencarian.focus();
      tutupHasilPencarian();
    }
    if (event.key === 'ArrowDown' && event.target === pencarian) {
      const hasilPertama = hasilPencarian.querySelector('[data-pilih-rm], [data-buka-pasien-baru]');
      if (!hasilPencarian.hidden && hasilPertama) {
        event.preventDefault();
        hasilPertama.focus();
      }
    }
  });
  document.addEventListener('click', (event) => {
    if (!areaPencarian.contains(event.target)) tutupHasilPencarian();
  });
  hasilPencarian.addEventListener('click', (event) => {
    if (event.target.closest('[data-buka-pasien-baru]')) {
      bukaPendaftaran(event, pencarian.value.trim());
      return;
    }
    const hasil = event.target.closest('[data-pilih-rm]');
    if (hasil && !pencarian.readOnly) pilihPasien(hasil.dataset.pilihRm, hasil.dataset.pilihNama);
  });

  function bukaPendaftaran(event, kataKunci = '') {
    if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    if (pencarian.readOnly) return;
    tutupHasilPencarian();
    galat.hidden = true;
    tampilkanPanel(tray);

    const { dasar_identitas: dasar, nama_lengkap: nama, nik } = form.elements;
    let fokus = nama.disabled ? dasar : nama;
    if (!nik.disabled && !nik.value && /^[0-9]{16}$/.test(kataKunci)) {
      nik.value = kataKunci;
    } else if (!nama.disabled && !nama.value && kataKunci.length <= nama.maxLength
      && /^\p{L}[\p{L}\p{M} .,'’-]*$/u.test(kataKunci)) {
      nama.value = kataKunci;
      if (!nik.disabled && !nik.value) fokus = nik;
    }
    fokus.focus();
  }
  buka.addEventListener('click', bukaPendaftaran);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (simpan.disabled) return;
    galat.hidden = true;
    simpan.disabled = true;
    pencarian.readOnly = true;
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
      form.reset();
      tray.hidden = true;
      pilihPasien(hasil.no_rm, hasil.nama_lengkap);
      status.textContent = `${hasil.nama_lengkap} tersimpan · No. RM ${hasil.no_rm}`;
    } catch (error) {
      galat.textContent = error instanceof TypeError || error instanceof SyntaxError
        ? 'Penyimpanan belum terkonfirmasi. Cari pasien sebelum mencoba kembali.'
        : error.message;
      galat.hidden = false;
    } finally {
      simpan.disabled = false;
      pencarian.readOnly = false;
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
    const konteks = ['no_rm', 'jenis', 'unit_layanan_id', 'tempat_tidur_id', 'penjamin_id', 'dokter_id'].map(nama => data.get(nama)).join('|');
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
        panelKunjungan.hidden = true;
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

const panelPindah = document.getElementById('panel-pindah-antrean');
if (panelPindah) {
  const isi = document.getElementById('isi-pindah-antrean');
  const galat = document.getElementById('galat-pindah-antrean');
  const judul = document.getElementById('judul-pindah-antrean');
  const statusAksi = document.getElementById('status-aksi-antrean');
  let permintaan;
  let menyimpan = false;

  document.addEventListener('click', async (event) => {
    const tautan = event.target.closest('a[data-pindah-antrean], a[data-admisi-antrean]');
    if (!tautan || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    if (menyimpan || pencarian?.readOnly) return;
    permintaan?.abort();
    permintaan = new AbortController();
    const { signal } = permintaan;
    judul.textContent = tautan.textContent.trim();
    galat.hidden = true;
    isi.textContent = 'Memuat formulir…';
    tampilkanPanel(panelPindah);
    judul.focus();
    try {
      const respons = await fetch(tautan.dataset.pindahAntrean || tautan.href, { signal, redirect: 'error' });
      if (!respons.ok) throw new Error('Formulir belum dapat dibuka. Periksa kembali posisi dan akses pasien.');
      const markup = await respons.text();
      if (!signal.aborted && !panelPindah.hidden) isi.innerHTML = markup;
    } catch (error) {
      if (signal.aborted || panelPindah.hidden) return;
      isi.replaceChildren();
      galat.textContent = error instanceof TypeError ? 'Formulir gagal dimuat. Coba buka kembali.' : error.message;
      galat.hidden = false;
    }
  });

  isi.addEventListener('change', (event) => {
    if (event.target.name !== 'tempat_tidur_id') return;
    const ringkasan = isi.querySelector('[data-ringkasan-pindah]');
    const tujuan = event.target.selectedOptions[0];
    const asal = isi.querySelector('[data-posisi-asal]');
    ringkasan.hidden = !tujuan.value;
    ringkasan.textContent = tujuan.value ? `${asal.textContent} → ${tujuan.textContent}` : '';
  });

  isi.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (menyimpan) return;
    menyimpan = true;
    const form = event.target;
    const tindakan = form.hasAttribute('data-form-admisi') ? 'Admisi Rawat Inap' : 'Perpindahan';
    const simpan = form.querySelector('button[type="submit"]');
    simpan.disabled = true;
    galat.hidden = true;
    statusAksi.replaceChildren();
    if (pencarian) pencarian.readOnly = true;
    try {
      const respons = await fetch(form.action, {
        method: 'POST',
        body: new FormData(form),
        headers: { Accept: 'application/json' },
        redirect: 'error',
      });
      const hasil = await respons.json();
      if (!respons.ok) {
        throw new Error(typeof hasil.detail === 'string' ? hasil.detail : 'Periksa kembali isian formulir.');
      }
      const tujuan = new URLSearchParams({ posisi: 'rawat_inap', unit_id: hasil.unit_id });
      const lihat = document.createElement('a');
      lihat.href = `/rawat-jalan?${tujuan}`;
      lihat.textContent = 'Lihat di tujuan';
      lihat.className = 'underline';
      statusAksi.replaceChildren(`${tindakan} ke ${hasil.unit} tersimpan. `, lihat);
      panelPindah.hidden = true;
      isi.replaceChildren();
      lihat.focus({ preventScroll: true });
      window.htmx?.trigger(document.getElementById('tabel-antrean'), 'antrean:refresh', { langsung: true });
    } catch (error) {
      galat.textContent = error instanceof TypeError || error instanceof SyntaxError
        ? `${tindakan} belum terkonfirmasi. Periksa posisi pasien sebelum mencoba lagi.`
        : error.message;
      galat.hidden = false;
    } finally {
      simpan.disabled = false;
      menyimpan = false;
      if (pencarian) pencarian.readOnly = false;
    }
  });
}
