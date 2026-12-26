const panel = document.querySelector('[data-editor-panel]');
const akhir = document.querySelector('[data-akhir-anggota]');
const tabel = akhir.parentElement;
const tambah = akhir.querySelector('[data-tambah-anggota]');
const pola = akhir.querySelector('template');
const status = akhir.querySelector('[data-status-anggota]');
const tipe = panel.querySelector('[name="tipe_tagihan"]');
const tarif = panel.querySelector('[name="tarif"]');
const baris = () => [...tabel.querySelectorAll('[data-anggota-panel]')];
let geser;

function perbarui() {
  const daftar = baris();
  const perParameter = tipe.value === 'panel_tarif_per_parameter';
  panel.querySelector('[data-tarif-panel]').hidden = tarif.disabled = perParameter;
  panel.querySelector('[data-tarif-dari-anggota]').hidden = !perParameter;
  daftar.forEach((row, posisi) => {
    const label = row.querySelector('[data-tarif-anggota]');
    const input = label.querySelector('input');
    label.hidden = input.disabled = !perParameter;
    input.required = perParameter;
    row.querySelector('[data-tarif-termasuk]').hidden = perParameter;
    row.querySelector('[data-hapus-anggota]').disabled = daftar.length <= 1;
    row.querySelector('[data-geser-anggota]').disabled = daftar.length <= 1;
    row.querySelector('[data-pindah-anggota="-1"]').disabled = posisi === 0;
    row.querySelector('[data-pindah-anggota="1"]').disabled = posisi === daftar.length - 1;
  });
  tambah.disabled = daftar.length >= 12;
}

function pindah(row, target) {
  const daftar = baris();
  if (!target || row === target) return;
  if (daftar.indexOf(row) < daftar.indexOf(target)) target.after(row);
  else target.before(row);
  baris().forEach((item, indeks) => {
    item.querySelector('[name="urutan_parameter"]').value = (indeks + 1) * 10;
  });
  perbarui();
  row.querySelector('[data-geser-anggota]').focus({preventScroll: true});
  status.textContent = 'Urutan diubah. Simpan panel untuk menerapkan.';
}

tipe.addEventListener('change', perbarui);
tambah.addEventListener('click', () => {
  akhir.before(pola.content.cloneNode(true));
  baris().at(-1).querySelector('[name="kode_parameter"]').focus();
  perbarui();
});
tabel.addEventListener('click', event => {
  const tombol = event.target.closest('[data-hapus-anggota], [data-pindah-anggota]');
  if (!tombol || tombol.disabled) return;
  const row = tombol.closest('[data-anggota-panel]');
  if (tombol.hasAttribute('data-hapus-anggota')) {
    row.remove();
    tambah.focus();
    perbarui();
    status.textContent = 'Parameter dikeluarkan dari panel setelah disimpan.';
    return;
  }
  const daftar = baris();
  pindah(row, daftar[daftar.indexOf(row) + Number(tombol.dataset.pindahAnggota)]);
});
tabel.addEventListener('pointerdown', event => {
  const pegangan = event.target.closest('[data-geser-anggota]');
  if (!pegangan || pegangan.disabled || !event.isPrimary || event.button !== 0 || geser) return;
  geser = {id: event.pointerId, row: pegangan.closest('[data-anggota-panel]')};
  pegangan.setPointerCapture(event.pointerId);
});
tabel.addEventListener('pointermove', event => {
  if (geser?.id !== event.pointerId) return;
  geser.target?.removeAttribute('data-tujuan-geser');
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-anggota-panel]');
  geser.target = target && target !== geser.row ? target : null;
  geser.target?.setAttribute('data-tujuan-geser', '');
});
function selesai(event) {
  if (geser?.id !== event.pointerId) return;
  const {row, target} = geser;
  geser = null;
  target?.removeAttribute('data-tujuan-geser');
  if (event.type === 'pointerup') pindah(row, target);
}
for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) tabel.addEventListener(event, selesai);
perbarui();
