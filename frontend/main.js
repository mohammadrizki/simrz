import './style.css';
import './workspace.js';
import './rubrik-pendidikan.js';
import './pasien-tray.js';
import './triase-antrean.js';
import './saran-icd-triase.js';
import { pasangAutocompleteAlamat } from './alamat-pasien.js';
import './saran-katalog.js';
import { pasangSaranIcd } from './saran-icd.js';
import { ParameterPenunjang, PickerPenunjang, pasangPenunjangSoap } from './penunjang-soap.js';
import { pasangTrayResep } from './resep-soap.js';
import 'preline';
import htmx from 'htmx.org';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';

window.htmx = htmx;
pasangAutocompleteAlamat();

function perbaruiSaranTriase(event) {
  const form = event.target.closest('[data-form-triase]');
  if (!form) return;
  const fields = form.elements;
  if (!fields.mulai_at.value) fields.mulai_at.value = new Date().toISOString();
  const komponen = [fields.gcs_e, fields.gcs_v, fields.gcs_m];
  const total = komponen.every(input => input.value !== '' && input.validity.valid)
    ? komponen.reduce((jumlah, input) => jumlah + Number(input.value), 0) : null;
  form.querySelector('[data-total-gcs]').value = total ?? '—';

  const doa = fields.kondisi_tiba.value === 'doa';
  const napasHenti = fields.pola_napas.value === 'apnea';
  const nadiTidakTeraba = fields.kekuatan_nadi.value === 'tidak_teraba';
  const resusitasi = !doa && (napasHenti || nadiTidakTeraba);
  const prioritas = doa ? 'hitam' : resusitasi ? 'merah'
    : fields.prioritas?.value || fields.level?.selectedOptions[0]?.dataset.zona;
  for (const tombol of form.querySelectorAll('[data-simpan-resusitasi]')) {
    tombol.hidden = !resusitasi || (tombol.dataset.simpanResusitasi === 'napas' && !napasHenti)
      || (tombol.dataset.simpanResusitasi === 'nadi' && !nadiTidakTeraba);
  }
  const zona = form.querySelector('[data-zona-triase]');
  zona.hidden = !prioritas;
  zona.textContent = prioritas ? `Zona ${prioritas.toUpperCase()}${resusitasi ? ' · Resusitasi segera' : ''}` : '';

  const ukur = input => input.value !== '' && input.validity.valid ? Number(input.value) : null;
  const saturasi = ukur(fields.saturasi);
  const respirasi = ukur(fields.respirasi);
  const sistolik = ukur(fields.sistolik);
  const tanda = [
    [fields.saturasi, saturasi !== null && saturasi < 90, 'SpO₂ < 90%'],
    [fields.respirasi, respirasi !== null && (respirasi < 10 || respirasi > 30), 'RR di luar 10–30/menit'],
    [form.querySelector('[data-total-gcs]'), total !== null && total <= 8, 'GCS ≤ 8'],
    [fields.sistolik, sistolik !== null && sistolik < 90, 'Sistolik < 90 mmHg'],
  ];
  for (const [element, kritis] of tanda) element.classList.toggle('triase-nilai-kritis', kritis);
  const pesanKritis = form.querySelector('[data-peringatan-kritis]');
  const daftarKritis = tanda.filter(([, kritis]) => kritis).map(([, , label]) => label);
  pesanKritis.hidden = !daftarKritis.length;
  pesanKritis.textContent = daftarKritis.length ? `Peringatan nilai kritis: ${daftarKritis.join(', ')}` : '';

  const diBawah = (nilai, batas) => nilai !== null && batas !== '' && nilai < Number(batas);
  const merahSop = diBawah(saturasi, form.dataset.spo2Bawah) || diBawah(total, form.dataset.gcsBawah);
  const temuan = fields.iitt_temuan?.value;
  const saran = resusitasi || doa ? ''
    : fields.iitt_temuan ? (temuan === 'tidak_ada' ? 'hijau' : temuan) : (merahSop ? 'merah' : '');
  const perluAlasan = saran === 'risiko' || Boolean(saran && prioritas && prioritas !== saran && prioritas !== 'merah');
  for (const pesan of form.querySelectorAll('[data-saran-triase]')) pesan.hidden = pesan.dataset.saranTriase !== saran;
  form.querySelector('[data-alasan-override]').hidden = !perluAlasan;
  fields.alasan_override.required = perluAlasan;
}
document.addEventListener('input', perbaruiSaranTriase);
document.addEventListener('change', perbaruiSaranTriase);

const CLINICAL_SNIPPETS = {
  soap_umum: `
    <p><strong>S (Subjektif):</strong></p>
    <p><strong>O (Objektif):</strong></p>
    <p><strong>A (Asesmen):</strong></p>
    <p><strong>P (Rencana):</strong></p>
  `,
  pemeriksaan_fisik: `
    <p><strong>Pemeriksaan fisik:</strong></p>
    <ul>
      <li>Kepala dan leher:</li>
      <li>Toraks:</li>
      <li>Abdomen:</li>
      <li>Ekstremitas:</li>
    </ul>
  `,
  edukasi_pulang: `
    <p><strong>Edukasi dan instruksi pulang:</strong></p>
    <ul>
      <li>Instruksi perawatan:</li>
      <li>Tanda bahaya yang perlu dipantau:</li>
      <li>Rencana tindak lanjut:</li>
    </ul>
  `,
};

function sisipkanTandaVital(editor, tombol) {
  const doc = editor.state.doc;
  let mulaiObjektif = false;
  let posisi = doc.content.size;
  doc.forEach((node, offset) => {
    if (posisi !== doc.content.size) return;
    if (/^O\s*(?:\(|:)/i.test(node.textContent)) {
      mulaiObjektif = true;
    } else if (/^[AP]\s*(?:\(|:)/i.test(node.textContent)) {
      posisi = offset;
    }
  });

  const waktu = new Intl.DateTimeFormat('id-ID', {
    dateStyle: 'short', timeStyle: 'short',
  }).format(new Date(tombol.dataset.dicatatAt));
  const label = mulaiObjektif ? 'Tanda vital' : 'O (Objektif) · Tanda vital';
  editor.chain().focus().insertContentAt(posisi, {
    type: 'paragraph',
    content: [
      { type: 'text', text: label, marks: [{ type: 'bold' }] },
      { type: 'text', text: ` (dicatat ${waktu}): ${tombol.dataset.tandaVital}.` },
    ],
  }).run();
}

document.addEventListener('DOMContentLoaded', () => {
  const latihan = document.getElementById('form-soap-latihan');
  if (latihan) {
    const editor = new Editor({
      element: latihan.querySelector('[data-editor-latihan]'),
      extensions: [StarterKit],
      content: JSON.parse(latihan.querySelector('[data-isi-latihan]').textContent),
      editorProps: {
        attributes: { class: 'prose prose-sm max-w-none min-h-64 p-4 focus:outline-none', 'aria-label': 'SOAP latihan' },
      },
    });
    const siapkan = () => { latihan.elements.konten.value = JSON.stringify(editor.getJSON()); };
    editor.on('update', siapkan);
    latihan.addEventListener('submit', siapkan);
    siapkan();
    latihan.querySelectorAll('button[type="submit"]').forEach((button) => { button.disabled = false; });
  }

  const editorElement = document.querySelector('#tiptap-soap-editor');
  const hiddenInput = document.querySelector('#soap-json-input');

  if (editorElement) {
    const editor = new Editor({
      element: editorElement,
      extensions: [StarterKit, ParameterPenunjang, PickerPenunjang],
      content: '',
      editorProps: {
        attributes: {
          class: 'prose prose-sm max-w-none min-h-[420px] p-4 focus:outline-none',
        },
      },
      onUpdate: ({ editor }) => {
        if (hiddenInput) {
          hiddenInput.value = JSON.stringify(editor.getJSON());
        }
      },
    });

    if (hiddenInput) {
      hiddenInput.value = JSON.stringify(editor.getJSON());
    }

    pasangSaranIcd(editor, document.getElementById('saran-icd'));
    pasangTrayResep(editor, document.getElementById('tray-resep-soap'));
    pasangPenunjangSoap(editor, document.getElementById('tray-penunjang-soap'));

    // Tombol format dasar
    document.querySelector('[data-cmd="bold"]')?.addEventListener('click', () => {
      editor.chain().focus().toggleBold().run();
    });
    document.querySelector('[data-cmd="italic"]')?.addEventListener('click', () => {
      editor.chain().focus().toggleItalic().run();
    });
    document.querySelector('[data-cmd="bulletList"]')?.addEventListener('click', () => {
      editor.chain().focus().toggleBulletList().run();
    });

    // Tombol bersihkan editor
    document.querySelector('[data-cmd="clear"]')?.addEventListener('click', () => {
      editor.chain().focus().clearContent().run();
    });

    document.querySelectorAll('[data-snippet]').forEach((tombol) => {
      tombol.addEventListener('click', () => {
        const templat = CLINICAL_SNIPPETS[tombol.dataset.snippet];
        if (templat) {
          editor.chain().focus().insertContentAt(editor.state.doc.content.size, templat.trim()).run();
        }
      });
    });
    const tombolVital = document.querySelector('[data-tanda-vital]');
    tombolVital?.addEventListener('click', () => sisipkanTandaVital(editor, tombolVital));

    const pesanAksiKunjungan = document.getElementById('status-aksi-kunjungan');
    document.querySelectorAll('[data-aksi-tahap]').forEach((formulir) => {
      formulir.addEventListener('submit', (event) => {
        if (!editor.isEmpty) {
          event.preventDefault();
          pesanAksiKunjungan.hidden = false;
          pesanAksiKunjungan.querySelector('a').focus();
        }
      });
    });
    if (pesanAksiKunjungan) {
      editor.on('update', () => {
        if (editor.isEmpty) pesanAksiKunjungan.hidden = true;
      });
    }
  }
});

// Inisialisasi ulang Preline setelah swap HTMX
document.body.addEventListener('htmx:afterSwap', () => {
  if (window.HSStaticMethods) {
    window.HSStaticMethods.autoInit();
  }
});

// Tutup dropdown pencarian header saat klik di luar area
document.addEventListener('click', (e) => {
  const wrapper = document.getElementById('search-wrapper');
  const target = document.getElementById('hasil-pencarian-header');
  if (wrapper && target && !wrapper.contains(e.target)) {
    target.innerHTML = '';
  }
});

// Pintasan keyboard desktop macOS: Cmd+K untuk pencarian pasien cepat
document.addEventListener('keydown', (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    const searchInput = document.getElementById('cari-pasien-antrean') || document.getElementById('global-patient-search');
    if (searchInput && !document.querySelector('#workspace-mobile-nav[open]')) {
      e.preventDefault();
      searchInput.focus();
      searchInput.select();
    }
  }
});
