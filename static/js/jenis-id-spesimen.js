const label = document.querySelector('[data-jenis-di-samping-id]');
if (label) {
  const form = document.querySelector('input[aria-describedby="jenis-di-samping-id"]').form;
  const aktual = form.querySelector('[data-cari-spesimen]');
  const kode = form.querySelector('[data-kode-spesimen]');
  const manual = form.elements.jenis_spesimen;
  function tampilkanJenis() {
    const jenis = kode.value ? aktual.value : manual.value.trim() || label.dataset.bawaan;
    label.textContent = jenis || 'Jenis belum dipilih';
  }
  form.addEventListener('input', tampilkanJenis);
  kode.addEventListener('change', tampilkanJenis);
}
