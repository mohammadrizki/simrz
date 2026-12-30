const pemindai = document.querySelector('[data-pindai-spesimen]');
if (pemindai) {
  const status = document.getElementById('status-pindai-spesimen');
  function cocokkan() {
    const nilai = pemindai.value.trim();
    const berbeda = Boolean(nilai && nilai !== pemindai.dataset.identitas);
    pemindai.setAttribute('aria-invalid', String(berbeda));
    status.textContent = nilai
      ? (berbeda ? 'ID tidak cocok. Periksa label wadah dan pesanan sebelum melanjutkan.' : 'ID cocok dengan spesimen ini.')
      : '';
    status.classList.toggle('font-semibold', Boolean(nilai));
    status.classList.toggle('text-red-700', berbeda);
    status.classList.toggle('dark:text-red-300', berbeda);
    return !berbeda;
  }
  pemindai.addEventListener('input', cocokkan);
  pemindai.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      cocokkan();
    }
  });
  pemindai.form?.addEventListener('submit', event => {
    if (event.submitter?.value === 'diterima' && !cocokkan()) {
      event.preventDefault();
      pemindai.focus();
    }
  });
}
