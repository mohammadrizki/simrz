const editor = document.querySelector('[data-editor-rujukan]');
const form = editor.querySelector('input').form;
const tipe = form.elements.tipe;
const kelamin = editor.querySelector('[data-variasi-kelamin]');
const umur = editor.querySelector('[data-variasi-umur]');
const bagian = editor.querySelector('#aturan-rujukan-lab');
const daftar = editor.querySelector('[data-daftar-aturan]');
const template = editor.querySelector('template');
const tambah = editor.querySelector('[data-tambah-aturan]');
const mode = form.elements.mode_variasi;
const tersimpan = new Map();
const pilihan = () => umur.checked ? (kelamin.checked ? 'gabungan' : 'umur') : kelamin.checked ? 'kelamin' : '';
let aktif = pilihan();

function buatBaris(kode = '*', satuan = '') {
  const row = template.content.firstElementChild.cloneNode(true);
  row.querySelector('[name="variasi_kelamin"]').value = kode;
  row.querySelector('[name="variasi_satuan"]').value = satuan;
  daftar.append(row);
  return row;
}

function periksa() {
  const punyaUmur = aktif !== 'kelamin';
  [...daftar.children].forEach((row, i) => {
    const jenis = row.querySelector('[name="variasi_kelamin"]');
    const satuan = row.querySelector('[name="variasi_satuan"]');
    const min = row.querySelector('[name="variasi_minimum"]');
    const max = row.querySelector('[name="variasi_maksimum"]');
    row.querySelector('[data-pilih-kelamin]').hidden = aktif !== 'gabungan';
    row.querySelector('[data-batas-usia]').hidden = !punyaUmur;
    row.querySelector('[data-judul-aturan]').textContent = punyaUmur ? 'Kelompok umur ' + (i + 1) : jenis.selectedOptions[0].textContent;
    row.querySelector('[data-aksi-kelompok]').hidden = !punyaUmur;
    row.querySelector('[data-pindah="-1"]').disabled = i === 0;
    row.querySelector('[data-pindah="1"]').disabled = i === daftar.children.length - 1;
    satuan.required = aktif === 'umur';
    row.querySelector('[data-hapus-aturan]').disabled = daftar.children.length <= 1;
    min.setCustomValidity(satuan.value && !min.value && !max.value ? 'Isi salah satu batas umur.' : '');
    max.setCustomValidity(max.value && Number(max.value) <= Number(min.value) ? 'Batas atas harus lebih besar.' : '');
  });
  tambah.hidden = aktif === 'kelamin';
  tambah.disabled = daftar.children.length >= 30;
}

function sinkronkan() {
  const kuantitatif = tipe.value === 'kuantitatif';
  const kategori = ['kualitatif', 'deskriptif_ringkas'].includes(tipe.value);
  const umum = document.querySelector('[data-batas-umum]');
  const normal = document.querySelector('[data-normal-kategori]');
  const berikut = pilihan();
  umum.hidden = umum.disabled = !kuantitatif || Boolean(berikut);
  normal.hidden = normal.disabled = !kategori;
  editor.hidden = editor.disabled = !kuantitatif;
  if (aktif !== berikut) {
    if (aktif) tersimpan.set(aktif, [...daftar.children]);
    daftar.replaceChildren(...(tersimpan.get(berikut) || []));
    aktif = berikut;
  }
  mode.value = aktif;
  bagian.hidden = bagian.disabled = !aktif || !kuantitatif;
  if (aktif === 'kelamin') {
    const kode = new Set([...daftar.querySelectorAll('[name="variasi_kelamin"]')].map(field => field.value));
    for (const jenis of ['L', 'P']) {
      if (!kode.has(jenis)) buatBaris(jenis);
    }
  } else if (aktif && !daftar.children.length) {
    buatBaris('*', 'tahun');
  }
  periksa();
}

for (const field of [tipe, kelamin, umur]) field.addEventListener('change', sinkronkan);
tambah.addEventListener('click', () => {
  const row = buatBaris(aktif === 'gabungan' ? 'L' : '*', 'tahun');
  periksa();
  row.querySelector('[name="variasi_satuan"]').focus();
});
daftar.addEventListener('input', periksa);
document.querySelector('[data-master-lab]').addEventListener('input', event => {
  if (!event.target.matches('[data-batas="ll"], [data-batas="ul"]')) return;
  const kelompokBatas = event.target.closest('[data-batas-angka]');
  const ll = kelompokBatas.querySelector('[data-batas="ll"]').value.trim();
  const ul = kelompokBatas.querySelector('[data-batas="ul"]').value.trim();
  let nilai = kelompokBatas.dataset.rujukanLama || '—';
  if (ll && ul) nilai = `${ll}–${ul}`;
  else if (ll) nilai = `≥ ${ll}`;
  else if (ul) nilai = `≤ ${ul}`;
  kelompokBatas.querySelector('[data-nilai-normal]').value = nilai;
});
daftar.addEventListener('click', event => {
  const tombol = event.target.closest('[data-hapus-aturan], [data-pindah]');
  if (!tombol || tombol.disabled) return;
  const row = tombol.closest('[data-aturan]');
  if (tombol.hasAttribute('data-hapus-aturan')) {
    row.remove();
    tambah.focus();
  } else if (tombol.dataset.pindah === '-1') {
    row.previousElementSibling.before(row);
  } else {
    row.nextElementSibling.after(row);
  }
  periksa();
});
sinkronkan();
