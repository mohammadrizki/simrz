for (const form of document.querySelectorAll('[data-form-urutan]')) {
  const status = form.querySelector('[data-status-urutan]');
  const simpan = form.querySelector('button');
  const rows = () => [...document.querySelectorAll('[data-jenis-urut="' + form.dataset.formUrutan + '"]')];
  const awal = rows().map(row => row.dataset.parameterUrut);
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
    const posisi = rows().indexOf(row);
    status.textContent = 'Posisi di halaman: ' + (posisi + 1) + ' dari ' + awal.length + '.';
    simpan.disabled = rows().every((item, index) => item.dataset.parameterUrut === awal[index]);
  }

  form.hidden = false;
  const nomor = rows().map(row => row.dataset.nomorUrut);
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
      geser.tujuan = target?.dataset.jenisUrut === form.dataset.formUrutan && target !== geser.dari ? target : null;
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
  form.addEventListener('formdata', ({formData}) => {
    for (const id of awal) formData.append('awal', id);
    for (const nilai of nomor) formData.append('nomor', nilai);
    for (const row of rows()) formData.append('baru', row.dataset.parameterUrut);
  });
}
