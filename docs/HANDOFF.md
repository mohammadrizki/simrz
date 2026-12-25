# Serah terima pengembangan SIMRZ

## Titik awal

Baca [AGENTS.md](../AGENTS.md) sebelum melanjutkan. SIMRZ memakai satu workspace pelayanan dengan beberapa tampilan dan alur kerja yang dapat berjalan bersamaan. Antrean Pasien berada di `/rawat-jalan`. Formulir klinis dan layar kerja khusus tetap dibuka dari workspace atau rekam kunjungan.

Saat catatan ini dibuat, HEAD lokal adalah `af3bfa5` (`Konsolidasi UI Pasien`) di cabang `main`. Perubahan sesi ini masih berada di working tree dan belum dikomit. Periksa `git status --short --branch` sebelum mengubah apa pun. Desain domain yang lebih luas ada di [DESIGN.md](DESIGN.md).

## Yang sudah dikerjakan

| Area | Perilaku yang sudah tersedia |
| --- | --- |
| Antrean Pasien | Tampilan gabungan, Rawat Jalan, Rawat Inap, dan IGD mengambil maksimal 50 baris utama per halaman melalui SQL. Satu baris mewakili satu kunjungan. Nomor halaman dapat diklik dan mempertahankan filter. Refresh mempertahankan halaman yang sedang dibuka. Riwayat admisi tetap memakai tautan **Admisi lebih lama**. |
| Bangsal dan pekerjaan paralel | Posisi perawatan dan tempat tidur tetap terlihat saat pekerjaan laboratorium, radiologi, dan farmasi berjalan. Satu pesanan dapat selesai tanpa menyelesaikan pesanan lain. Tautan ke kunjungan terkait tetap tunduk pada cakupan akses. |
| Urutan IGD | Di antara kunjungan yang sudah ditriase, warna adalah urutan utama. Dalam warna yang sama, kunjungan lewat target respons dokter tampil dulu, kemudian waktu kedatangan dan ID. Urutan tiga warna adalah merah lewat target, merah belum lewat, kuning lewat, kuning belum lewat, hijau lewat, hijau belum lewat. Pencatatan respons dokter menghapus prioritas tambahan karena lewat target. Hitungan kategori dan status operasional mencakup seluruh hasil yang memenuhi cakupan dasar. |
| Filter pekerjaan aktif | Laboratorium, radiologi, dan farmasi dapat dicentang bersamaan. Semua pilihan harus cocok pada kunjungan yang sama. Filter dapat digabungkan dengan lokasi dan unit. Backend menerima parameter `pekerjaan` berulang dan format dipisahkan koma yang dipakai tautan halaman. Tautan lama dengan satu layanan masih diterima. |
| Ketersediaan layanan dan akses | Pilihan filter mengikuti profil fasilitas, pengaturan lokasi, dan cakupan petugas. Filter langsung memakai aturan yang sama. Perubahan profil atau pengaturan lokasi ditolak dengan HTTP 409 jika akan mematikan layanan yang masih punya pekerjaan aktif. Pada PostgreSQL, pembuatan pesanan baru dan perubahan konfigurasi memakai penguncian dengan urutan profil lalu lokasi. Riwayat pesanan tetap dapat dibuka dari rekam kunjungan oleh petugas yang berwenang. |

Implementasi utama ada di [router antrean](../app/routers/rawat_jalan.py), [template filter](../app/templates/partials/filter_posisi_antrean.html), [template tabel dan paginasi](../app/templates/partials/tabel_antrean.html), [layanan profil fasilitas](../app/services/profil_fasilitas.py), dan [tes rute](../tests/test_routes.py).

## PostgreSQL lokal dan data demo

- SIMRZ memakai basis data lama `simrz` di `127.0.0.1:5432`. PostgreSQL 18.7 terpasang melalui MacPorts dan server memakai cluster lama di `/opt/local/var/db/postgresql18/defaultdb`. PostgreSQL 19 telah dihapus. Konfigurasi koneksi ada di `.env` lokal yang diabaikan Git.
- Revisi Alembic yang terverifikasi adalah `71e6b4ca932d (head)`. Perubahan sesi ini tidak memerlukan migrasi. Untuk cek ulang gunakan `.venv/bin/alembic current`.
- Lokasi **DEMO Sintetis · 20.000 Kunjungan** berkode `DEMO-20K` dan ber-ID `3` di basis data ini. Saat dimuat, ada 20.000 kunjungan untuk 10.000 pasien sintetis, dengan 5.000 kunjungan aktif. Nomor rekam medis berawalan `SIM20K-`.
- Katalog lokal berisi 8 pemeriksaan contoh laboratorium dan 7 radiologi berkode `DEMO-LAB-*` dan `DEMO-RAD-*`. Ada 42 pesanan contoh pada 21 kunjungan dengan kedua layanan aktif, masing-masing 7 di Rawat Jalan, IGD, dan Rawat Inap. Data demo dan katalognya tersimpan di PostgreSQL lokal.
- Buka [antrean lokasi demo](http://127.0.0.1:8000/rawat-jalan?lokasi_id=3), [IGD demo](http://127.0.0.1:8000/rawat-jalan?lokasi_id=3&posisi=igd), atau [filter Laboratorium + Radiologi](http://127.0.0.1:8000/rawat-jalan?lokasi_id=3&pekerjaan=laboratorium%2Cradiologi). Masuk melalui akun lokal yang punya akses ke lokasi demo.

## Verifikasi dan batas yang diketahui

- Saat serah terima, 72 tes Python dan 10 tes JavaScript lulus. Jalankan ulang dengan `.venv/bin/python -m pytest -q`, `node --test tests/*.test.js`, dan `git diff --check`. Suite Python standar memakai SQLite. Pemeriksaan PostgreSQL lokal selama sesi mencakup filter, paginasi, urutan enam kelompok IGD di 34 halaman, serta penguncian dan penolakan penonaktifan saat pekerjaan masih aktif.
- Pada pengukuran lokal dengan data demo 20.000 kunjungan, penggabungan hitungan IGD memangkas kueri ringkasan dari sekitar 41–43 ms menjadi 15–23 ms. Tampilan IGD terfilter turun dari delapan menjadi enam pernyataan SQL. Median IGD merah + lewat target turun dari sekitar 139 ms ke 53 ms dalam pengukuran itu. Angka tersebut berasal dari satu koneksi dengan 20 sampel hangat per tampilan, sebelum perubahan urutan dan filter berikutnya. Rendering HTTP, beban serentak, dan performa implementasi terkini belum diukur ulang.
- Paginasi SQL membatasi baris utama. Kunjungan terkait untuk pasien pada halaman aktif masih dimuat bersama sebelum render. Detail klinis tetap dibuka dari rekam kunjungan.

## Langkah berikutnya

**Worklist Laboratorium** tersedia di `/rawat-jalan?tampilan=laboratorium` bagi petugas laboratorium dan admin. Daftar aktif menampilkan satu baris per pesanan dengan lokasi perawatan, waktu permintaan, dan tautan tindakan. Filter lokasi dan unit serta paginasi SQL 50 baris berlaku pada halaman dan refresh. Riwayat hasil tetap tersedia pada layar laboratorium. Uji integrasi mencakup dua pesanan pada kunjungan yang sama, pesanan di luar unit, lokasi nonaktif, dan halaman berikutnya.

Setelah itu, keputusan arsitektur di [AGENTS.md](../AGENTS.md) masih mencakup filter petugas dan rentang tanggal, tampilan tersimpan atau bawaan per peran, API antrean bertipe, dan pengukuran beban serentak di PostgreSQL. Konsolidasi layanan yang lain dapat mengikuti pola Worklist setelah alur pertama terverifikasi.


Worklist Laboratorium juga mencatat pengambilan, penerimaan, penolakan dan permintaan pengambilan ulang spesimen. Di **Master Fasilitas → Lokasi → Pengaturan laboratorium**, admin mengisi target TAT dan dapat mengaitkan satu panel parameter dengan kode pemeriksaan katalog per lokasi. Batas kritis parameter bersifat opsional dan menghasilkan peringatan ketika nilai berada di luar batas. Petugas mencatat pemberitahuan dan konfirmasi penerimaan. Pesanan dengan hasil kritis yang belum dikonfirmasi tetap terlihat di Worklist.

TAT memakai waktu penerimaan spesimen dan berhenti saat hasil diterbitkan. Target disalin dari pengaturan lokasi saat spesimen diterima. Pesanan lama tanpa catatan penerimaan tetap dapat diproses melalui kontrak sebelumnya dan tidak memiliki pengukuran TAT. Terapkan migrasi `b84d3f6a1920` sebelum menjalankan versi ini.
