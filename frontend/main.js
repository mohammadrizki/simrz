import './style.css';
import 'preline';
import htmx from 'htmx.org';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';

window.htmx = htmx;

// Daftar Templat Cepat Klinis (Snippet)
const CLINICAL_SNIPPETS = {
  soap_umum: `
    <p><strong>S (Subjektif):</strong> Keluhan utama..., riwayat penyakit sekarang...</p>
    <p><strong>O (Objektif):</strong> KU: Baik, Kesadaran: Compos Mentis. TD: 120/80 mmHg, N: 80x/mnt, RR: 20x/mnt, S: 36.5°C.</p>
    <p><strong>A (Asesmen):</strong> Diagnosis kerja (ICD-10)...</p>
    <p><strong>P (Plan):</strong> Terapi medikamentosa, edukasi pasien, kontrol ulang bila keluhan memberat.</p>
  `,
  pemeriksaan_fisik: `
    <p><strong>Pemeriksaan Fisik Sistematis:</strong></p>
    <ul>
      <li><strong>Kepala/Leher:</strong> Konjungtiva anemis (-/-), sklera ikterik (-/-), pembesaran KGB (-)</li>
      <li><strong>Thoraks (Cor/Pulmo):</strong> S1/S2 tunggal reguler, murmur (-), vesikuler (+/+), rhonki (-/-), wheezing (-/-)</li>
      <li><strong>Abdomen:</strong> Supel, bising usus (+) normal, nyeri tekan (-)</li>
      <li><strong>Ekstremitas:</strong> Akral hangat, CRT &lt; 2 detik, edema (-)</li>
    </ul>
  `,
  edukasi_pulang: `
    <p><strong>Edukasi &amp; Instruksi Pulang:</strong></p>
    <ul>
      <li>Minum obat secara teratur sesuai dosis dan jadwal yang tertera pada etiket.</li>
      <li>Istirahat cukup dan perbanyak konsumsi air putih minimal 2 liter/hari.</li>
      <li>Segera kembali ke IGD / Poli jika muncul tanda bahaya (demam tinggi menetap, sesak napas, atau nyeri hebat).</li>
    </ul>
  `,
};

document.addEventListener('DOMContentLoaded', () => {
  const editorElement = document.querySelector('#tiptap-soap-editor');
  const hiddenInput = document.querySelector('#soap-json-input');

  if (editorElement) {
    const editor = new Editor({
      element: editorElement,
      extensions: [StarterKit],
      content: '<p><strong>S (Subjektif):</strong> Pasien mengeluh...</p><p><strong>O (Objektif):</strong> TD 120/80 mmHg...</p>',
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

    // Tombol sisipkan templat klinis (Snippet)
    document.querySelectorAll('[data-snippet]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const key = btn.dataset.snippet;
        const htmlSnippet = CLINICAL_SNIPPETS[key];
        if (!htmlSnippet) return;

        // Jika mode replace (misal tombol SOAP Lengkap), ganti seluruh isi; selain itu sisipkan di kursor
        if (btn.dataset.mode === 'replace') {
          editor.chain().focus().setContent(htmlSnippet.trim()).run();
        } else {
          editor.chain().focus().insertContent(htmlSnippet.trim()).run();
        }
      });
    });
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
    e.preventDefault();
    const searchInput = document.getElementById('global-patient-search');
    if (searchInput) {
      searchInput.focus();
      searchInput.select();
    }
  }
});
