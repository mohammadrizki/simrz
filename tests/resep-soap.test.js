import assert from 'node:assert/strict';
import test from 'node:test';
import { kandidatResep, namaStokDiKursor } from '../frontend/resep-soap.js';

test('mengaitkan signa dan jumlah Romawi dengan setiap obat di bagian P', () => {
  const resep = kandidatResep([
    'A: R/ Contoh bukan resep No. IV',
    'P: R/ Paracetamol mg 500 No. XV',
    '    S.p.r.n.3.d.d.I',
    'R/ Obat B 10 mg No. ix tablet',
    'S. Instruksi uji',
  ].join('\n'));
  assert.deepEqual([...resep.values()], [
    { obat: 'Paracetamol mg 500', aturan_pakai: 'S.p.r.n.3.d.d.I', jumlah: '15', satuan: '' },
    { obat: 'Obat B 10 mg', aturan_pakai: 'S. Instruksi uji', jumlah: '9', satuan: 'tablet' },
  ]);
});

test('mempertahankan format pipa dan mengabaikan bilangan Romawi tidak baku', () => {
  const resep = kandidatResep('P:\nR/ Obat A 5 mg | Instruksi uji | 6 tablet\nR/ Obat B No. IIX\nA: Catatan\nS. Tidak terkait');
  assert.deepEqual([...resep.values()], [
    { obat: 'Obat A 5 mg', aturan_pakai: 'Instruksi uji', jumlah: '6', satuan: 'tablet' },
    { obat: 'Obat B', aturan_pakai: '', jumlah: '', satuan: '' },
  ]);
});

test('autocomplete mencari nama pada baris R/ di P tanpa membaca jumlah atau signa', () => {
  assert.equal(namaStokDiKursor('A: Narasi\nP: R/ Paracetamol tab mg 500 No. XV'), 'Paracetamol tab mg 500');
  assert.equal(namaStokDiKursor('P:\nR/ Paracet'), 'Paracet');
  assert.equal(namaStokDiKursor('P: R/ Paracetamol No. XV\nS.p.r.n.'), '');
  assert.equal(namaStokDiKursor('A: R/ Paracetamol'), '');
});
