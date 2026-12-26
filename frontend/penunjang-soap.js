import { Node, Extension, mergeAttributes } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

export const ParameterPenunjang = Node.create({
  name: 'parameterPenunjang',
  group: 'inline',
  inline: true,
  atom: true,
  addAttributes() {
    return {
      jenis: { default: null, parseHTML: (el) => el.dataset.jenis },
      kode: { default: null, parseHTML: (el) => el.dataset.kode },
      nama: { default: null, parseHTML: (el) => el.textContent },
    };
  },
  parseHTML() {
    return [{ tag: 'span[data-parameter-penunjang]' }];
  },
  renderHTML({ node, HTMLAttributes }) {
    return ['span', mergeAttributes(HTMLAttributes, {
      'data-parameter-penunjang': '',
      'data-jenis': node.attrs.jenis,
      'data-kode': node.attrs.kode,
      class: 'tag-penunjang',
    }), node.attrs.nama];
  },
  renderText({ node }) {
    return node.attrs.nama ?? '';
  },
});

const kunciPicker = new PluginKey('pickerPenunjang');
export const PickerPenunjang = Extension.create({
  name: 'pickerPenunjang',
  addProseMirrorPlugins() {
    return [new Plugin({
      key: kunciPicker,
      state: {
        init: () => DecorationSet.empty,
        apply(tr, lama) {
          const picker = tr.getMeta(kunciPicker);
          if (picker === null) return DecorationSet.empty;
          if (!picker) return lama.map(tr.mapping, tr.doc);
          return DecorationSet.create(tr.doc, [
            Decoration.widget(picker.pos, picker.element, { side: 1 }),
          ]);
        },
      },
      props: { decorations: (state) => kunciPicker.getState(state) },
    })];
  },
});

function konteksP(editor) {
  const { selection, doc } = editor.state;
  if (!selection.empty || !selection.$from.parent.isTextblock) return null;
  const baris = doc.textBetween(0, selection.from, '\n', (node) =>
    node.type.name === 'hardBreak' ? '\n' : '\ufffc').split('\n');
  let bagian;
  let terakhir;
  for (let teks of baris) {
    const judul = teks.match(/^\s*([SOAP])\s*(?:\([^)]*\)\s*)?:\s*/i);
    if (judul) {
      bagian = judul[1].toUpperCase();
      teks = teks.slice(judul[0].length);
    }
    terakhir = teks;
  }
  if (bagian !== 'P') return null;
  const pemicu = terakhir.match(/^\s*(lab(?:oratorium)?|radiologi)(?::\s*|\s+|$)(.*)$/i);
  if (!pemicu) return null;
  const teks = pemicu[2];
  const setelahTag = teks.slice(teks.lastIndexOf('\ufffc') + 1);
  if (teks.includes('\ufffc') && !/^\s*,/.test(setelahTag)) return null;
  const q = (teks.includes('\ufffc') ? setelahTag.replace(/^\s*,\s*/, '') : teks).trimStart();
  if (q.length > 150) return null;
  return {
    jenis: pemicu[1].toLowerCase() === 'radiologi' ? 'radiologi' : 'laboratorium',
    pos: selection.from,
    dari: selection.from - q.length,
    q: q.trim(),
  };
}

function identitas({ jenis, kode }) {
  return `${jenis}:${kode}`;
}

export function pasangPenunjangSoap(editor, panel) {
  if (!panel) return;
  const form = panel.querySelector('form');
  const token = form.elements.csrf_token.value;
  const tombol = form.querySelector('button[type="submit"]');
  const bidang = [...form.querySelectorAll('fieldset')];
  const layanan = new Set(bidang.map((grup) => grup.dataset.jenis));
  const status = panel.querySelector('[role="status"]');
  const pemberitahuan = document.getElementById('status-penunjang-soap');
  const terkirim = new Set();
  let konteks;
  let tertunda;
  let pencarian;
  let sibuk = false;

  function tempatkanPicker(picker) {
    editor.view.dispatch(editor.state.tr.setMeta(kunciPicker, picker).setMeta('addToHistory', false));
  }

  function saran() {
    const posisi = konteksP(editor);
    const baru = layanan.has(posisi?.jenis) ? posisi : null;
    if (JSON.stringify(baru) === JSON.stringify(konteks)) return;
    konteks = baru;
    clearTimeout(tertunda);
    pencarian?.abort();
    if (!baru) {
      tempatkanPicker(null);
      return;
    }

    const element = document.createElement('span');
    element.className = 'picker-penunjang';
    element.contentEditable = 'false';
    const label = document.createElement('span');
    label.setAttribute('role', 'status');
    label.textContent = baru.q.length === 1 ? 'Ketik minimal dua karakter' : 'Mencari parameter…';
    element.append(label);
    element.addEventListener('mousedown', (event) => event.preventDefault());
    tempatkanPicker({ pos: baru.pos, element });
    if (baru.q.length === 1) return;
    const request = new AbortController();
    pencarian = request;
    tertunda = setTimeout(async () => {
      try {
        const response = await fetch('/penunjang/katalog', {
          method: 'POST',
          headers: { 'X-CSRF-Token': token },
          body: new URLSearchParams({ jenis: baru.jenis, q: baru.q, kunjungan_id: form.dataset.kunjunganId }),
          signal: request.signal,
        });
        if (!response.ok) throw new Error('Katalog tidak dapat dimuat');
        const daftar = await response.json();
        if (request.signal.aborted) return;
        label.textContent = daftar.length ? 'Pilih parameter' : 'Tidak ada parameter di katalog';
        for (const calon of daftar) {
          const button = document.createElement('button');
          button.type = 'button';
          button.textContent = calon.nama;
          button.addEventListener('click', () => {
            if (JSON.stringify(konteksP(editor)) !== JSON.stringify(baru)) return;
            editor.chain().focus().insertContentAt({ from: baru.dari, to: baru.pos }, [
              { type: 'text', text: ' ' },
              { type: 'parameterPenunjang', attrs: { jenis: baru.jenis, ...calon } },
              { type: 'text', text: ' ' },
            ]).run();
          });
          element.append(button);
        }
      } catch {
        if (!request.signal.aborted) label.textContent = 'Katalog tidak dapat dimuat';
      }
    }, 250);
  }

  function tag() {
    const daftar = new Map();
    // Check the SOAP section at each atom, including tags moved by cut and paste.
    let bagian;
    let awalBaris = true;
    editor.state.doc.descendants((node) => {
      if (node.isTextblock || node.type.name === 'hardBreak') awalBaris = true;
      if (node.isText && awalBaris) {
        const judul = node.text.match(/^\s*([SOAP])\s*(?:\([^)]*\)\s*)?:/i);
        if (judul) bagian = judul[1].toUpperCase();
        awalBaris = false;
      }
      if (bagian === 'P' && node.type.name === 'parameterPenunjang') {
        const item = node.attrs;
        const id = identitas(item);
        if (layanan.has(item.jenis) && item.kode && item.nama && !terkirim.has(id)) daftar.set(id, item);
      }
    });
    return [...daftar.values()];
  }

  function tampilkan() {
    if (sibuk) return;
    const daftar = tag();
    const kosong = !panel.parentElement.querySelector(':scope > :not([hidden])');
    panel.hidden = !daftar.length;
    if (kosong && !panel.hidden) panel.dispatchEvent(new Event('workspace:expand-panel', { bubbles: true }));
    for (const grup of bidang) {
      const items = daftar.filter((item) => item.jenis === grup.dataset.jenis);
      grup.hidden = !items.length;
      const list = grup.querySelector('ul');
      list.replaceChildren(...items.map((item) => {
        const el = document.createElement('li');
        el.className = 'tag-penunjang';
        el.textContent = item.nama;
        return el;
      }));
    }
    tombol.textContent = daftar.length > 1 ? `Kirim ${daftar.length} pemeriksaan` : 'Kirim pemeriksaan';
  }

  editor.on('selectionUpdate', saran);
  editor.on('update', () => { saran(); tampilkan(); });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (sibuk) return;
    const daftar = tag();
    if (!daftar.length) return;
    if (daftar.length > 50) {
      status.textContent = 'Satu pengiriman dapat memuat hingga 50 pemeriksaan.';
      return;
    }
    const catatan = new FormData(form);
    const item = daftar.map(({ jenis, kode, nama }) => ({
      jenis, kode, nama,
      keterangan: catatan.get(`keterangan_${jenis}`),
      informasi_klinis: catatan.get(`informasi_klinis_${jenis}`),
    }));
    sibuk = true;
    tombol.disabled = true;
    bidang.forEach((grup) => { grup.disabled = true; });
    status.textContent = 'Mengirim permintaan…';
    try {
      const response = await fetch(form.action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': token },
        body: JSON.stringify({ id_permintaan: form.elements.id_permintaan.value, item }),
        redirect: 'error',
      });
      if (!response.ok) {
        status.textContent = response.status === 409
          ? 'Permintaan belum dikirim. Periksa status kunjungan dan pilihan katalog.'
          : 'Permintaan belum dikirim. Periksa isian dan sesi Anda.';
        return;
      }
      const hasil = await response.json();
      daftar.forEach((pemeriksaan) => terkirim.add(identitas(pemeriksaan)));
      form.reset();
      form.elements.id_permintaan.value = hasil.id_permintaan_berikut;
      status.textContent = '';
      pemberitahuan.hidden = false;
      pemberitahuan.textContent = `${hasil.jumlah} pemeriksaan terkirim. Draf SOAP tetap terbuka.`;
    } catch {
      status.textContent = 'Pengiriman belum terkonfirmasi. Coba kirim kembali.';
    } finally {
      sibuk = false;
      tombol.disabled = false;
      bidang.forEach((grup) => { grup.disabled = false; });
      tampilkan();
      if (panel.hidden && panel.contains(document.activeElement)) editor.commands.focus();
    }
  });
}
