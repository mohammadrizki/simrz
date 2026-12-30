const master = document.querySelector('[data-master-lab]');
if (master) {
  function tampilkanKomponen(rincian) {
    const induk = rincian.closest('[data-grup-panel]').dataset.grupPanel;
    const baris = master.querySelectorAll('[data-induk-panel="' + induk + '"]');
    for (const komponen of baris) komponen.hidden = !rincian.open;
  }

  for (const rincian of master.querySelectorAll('[data-rincian-komponen-panel]')) {
    tampilkanKomponen(rincian);
    rincian.addEventListener('toggle', () => tampilkanKomponen(rincian));
  }
}
