import assert from 'node:assert/strict';
import test from 'node:test';
import { fragmenWilayah, hapusRincianWilayah, teksWilayah } from '../frontend/alamat-pasien.js';

const lokasi = {
  kelurahan: 'Kassi-Kassi', kecamatan: 'Rappocini', kabupaten: 'Kota Makassar',
  provinsi: 'Sulawesi Selatan', kode_pos: '90222',
};
const alamat = 'Jl. Contoh No. 10, ' + teksWilayah(lokasi);

test('identifies the village and an optional subdistrict without including the street', () => {
  const value = 'Jl. Contoh No. 10, Kelurahan Sukamaju, Kecamatan Cilo';
  assert.deepEqual(fragmenWilayah(value, value.length), {
    q: 'Sukamaju', kecamatan: 'Cilo', awal: 'Jl. Contoh No. 10, '.length, akhir: value.length,
  });
  const plain = 'Jl. Contoh No. 10, Kassi';
  assert.equal(fragmenWilayah(plain, plain.length).q, 'Kassi');
  assert.equal(fragmenWilayah('Jl. Contoh', 10), null);
  assert.equal(fragmenWilayah(alamat, alamat.length), null);
});

test('removes generated fields from a saved address immediately after a village edit', () => {
  const edit = alamat.replace('Kassi-Kassi', 'Kassi-Kass');
  const cursor = edit.indexOf(', Kecamatan');
  const diubah = hapusRincianWilayah(alamat, edit, cursor);
  assert.deepEqual(diubah, { nilai: 'Jl. Contoh No. 10, Kelurahan/Desa Kassi-Kass', kursor: cursor });
  assert.equal(fragmenWilayah(diubah.nilai, diubah.kursor).q, 'Kassi-Kass');
  const gantiPenuh = alamat.replace('Kassi-Kassi', '');
  assert.equal(hapusRincianWilayah(alamat, gantiPenuh, gantiPenuh.indexOf(', Kecamatan')).nilai,
    'Jl. Contoh No. 10, Kelurahan/Desa ');
});

test('preserves existing fields on unrelated edits and keeps unrelated lines on a village edit', () => {
  assert.equal(hapusRincianWilayah(alamat, alamat.replace('No. 10', 'No. 20'), 16), null);
  assert.equal(hapusRincianWilayah(alamat, alamat.replace('90222', '90223'), alamat.length), null);
  const belakang = '\nDekat pasar';
  const edit = alamat.replace('Kassi-Kassi', 'Kassi-K') + belakang;
  assert.ok(hapusRincianWilayah(alamat + belakang, edit, edit.indexOf(', Kecamatan')).nilai.endsWith(belakang));
  assert.ok(!teksWilayah({ ...lokasi, kode_pos: '' }).includes('Kode Pos'));
});
