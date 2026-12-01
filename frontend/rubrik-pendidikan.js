const form = document.querySelector('[data-form-rubrik]');
if (form) {
  const daftar = form.querySelector('[data-daftar-kriteria]');
  const contoh = form.querySelector('[data-template-kriteria]');
  const tambah = form.querySelector('[data-tambah-kriteria]');

  function aturAksi() {
    tambah.disabled = daftar.children.length >= 40;
    for (const button of daftar.querySelectorAll('[data-hapus-kriteria]')) {
      button.hidden = false;
      button.disabled = daftar.children.length === 1;
    }
  }

  tambah.hidden = false;
  tambah.addEventListener('click', () => {
    if (tambah.disabled) return;
    daftar.append(contoh.content.cloneNode(true));
    daftar.lastElementChild.querySelector('input').focus();
    aturAksi();
  });
  daftar.addEventListener('click', (event) => {
    const tombol = event.target.closest('[data-hapus-kriteria]');
    if (!tombol || tombol.disabled) return;
    tombol.closest('[data-kriteria]').remove();
    aturAksi();
    tambah.focus();
  });
  aturAksi();
}
