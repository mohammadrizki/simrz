import './style.css';
import './workspace.js';
import './rubrik-pendidikan.js';
import './pasien-tray.js';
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
