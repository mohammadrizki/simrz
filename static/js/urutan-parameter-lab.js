const form = document.querySelector('[data-form-urutan]');
const status = document.querySelector('[data-status-urutan]');
const simpan = form.querySelector('button');
const kelompok = ['parameter', 'panel'].map(jenis => {
  const rows = () => [...document.querySelectorAll('[data-jenis-urut="' + jenis + '"]')];
  const daftar = rows();
  const awal = daftar.map(row => row.dataset.parameterUrut);
  const nomor = daftar.map(row => row.dataset.nomorUrut);
  return {jenis, rows, awal, nomor, berubah: () => rows().some((row, index) => row.dataset.parameterUrut !== awal[index])};
}).filter(grup => grup.awal.length > 1);

form.hidden = false;
for (const {jenis, rows} of kelompok) {
  let geser;

  function pindah(row, tujuan) {
    const daftar = rows();
    if (!tujuan || row === tujuan) return;
    const komponen = induk => induk.dataset.grupPanel
      ? [...document.querySelectorAll('[data-induk-panel="' + induk.dataset.grupPanel + '"]')]
      : [];
    const grup = [row, ...komponen(row)];
    if (daftar.indexOf(row) < daftar.indexOf(tujuan)) (komponen(tujuan).at(-1) || tujuan).after(...grup);
    else tujuan.before(...grup);
    const berubah = kelompok.some(grup => grup.berubah());
    simpan.disabled = !berubah;
    status.hidden = !berubah;
    status.textContent = berubah ? 'Urutan diubah. Klik Simpan urutan untuk menerapkan.' : '';
  }

  for (const row of rows()) {
    const pegangan = row.querySelector('[data-geser-parameter]');
    pegangan.hidden = false;
    pegangan.addEventListener('pointerdown', event => {
      if (geser || event.button !== 0 || !event.isPrimary) return;
      geser = {id: event.pointerId, dari: row, y: event.clientY};
      pegangan.setPointerCapture(event.pointerId);
    });
    pegangan.addEventListener('pointermove', event => {
      if (geser?.id !== event.pointerId || Math.abs(event.clientY - geser.y) < 4 && !geser.tujuan) return;
      geser.tujuan?.removeAttribute('data-tujuan-geser');
      const terkena = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-jenis-urut], [data-induk-panel]');
      const target = terkena?.dataset.indukPanel
        ? document.querySelector('[data-grup-panel="' + terkena.dataset.indukPanel + '"]')
        : terkena;
      geser.tujuan = target?.dataset.jenisUrut === jenis && target !== geser.dari ? target : null;
      geser.tujuan?.setAttribute('data-tujuan-geser', '');
    });
    function selesai(event) {
      if (geser?.id !== event.pointerId) return;
      const {dari, tujuan} = geser;
      geser = null;
      tujuan?.removeAttribute('data-tujuan-geser');
      if (event.type === 'pointerup') pindah(dari, tujuan);
    }
    for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) {
      pegangan.addEventListener(event, selesai);
    }
    pegangan.addEventListener('keydown', event => {
      if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      const daftar = rows();
      const posisi = daftar.indexOf(row);
      pindah(row, daftar[posisi + (event.key === 'ArrowUp' ? -1 : 1)]);
      pegangan.focus();
    });
  }
}

form.addEventListener('formdata', ({formData}) => {
  for (const grup of kelompok.filter(item => item.berubah())) {
    const akhiran = grup.jenis === 'panel' ? '_panel' : '';
    for (const id of grup.awal) formData.append('awal' + akhiran, id);
    for (const nilai of grup.nomor) formData.append('nomor' + akhiran, nilai);
    for (const row of grup.rows()) formData.append('baru' + akhiran, row.dataset.parameterUrut);
  }
});
