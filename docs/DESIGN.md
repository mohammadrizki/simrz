# SIMRZ design notes

Current design and proposed next steps, in priority order. Code blocks illustrate the design.

## Arsitektur modular monolith dan profil faskes

SIMRZ menggunakan satu aplikasi FastAPI, satu skema SQLAlchemy, satu riwayat Alembic, dan satu paket rilis. Modul berbagi transaksi database melalui layanan aplikasi. Pada tahap awal, satu instalasi melayani satu organisasi dengan beberapa lokasi dan unit layanan. Klinik independen memakai instalasi sendiri. Multi-organisasi dalam satu instalasi memerlukan desain isolasi data tersendiri.

Profil awal mencakup kelompok fasilitas yang dirujuk SATUSEHAT, termasuk praktik mandiri, Puskesmas, klinik, rumah sakit, apotek, laboratorium, balai, dan fasilitas lain. Unit transfusi darah (UTD) mendapat profil tersendiri karena alurnya berpusat pada donor dan kantong darah. Profil berikut adalah konfigurasi produk yang diusulkan. [Cakupan fasyankes SATUSEHAT](https://satusehat.kemkes.go.id/faq/platform/50c0fb80-1c3b-4bd2-bff1-119b51b96afe/siapa-yang-harus-terintegrasi-dengan-satusehat-platform) · [Registrasi institusi SATUSEHAT](https://satusehat.kemkes.go.id/platform/docs/id/registration-guide/regis-institution/)

### Kepemilikan modul

| Modul | Data dan proses yang dimiliki |
|---|---|
| Fasilitas dan master | Organisasi, lokasi, unit, layanan, tenaga kesehatan, penempatan tenaga, penjamin, dan pemetaan kode eksternal. |
| Identitas dan akses | Akun, peran, cakupan lokasi atau unit, sesi, dan audit akses. |
| Pasien dan partisipan | Identitas orang, nomor rekam medis, identitas eksternal, dan kontak. Modul layanan menyimpan data khusus peran, seperti kelayakan donor. |
| Kunjungan dan rujukan | Jadwal, registrasi, antrean, episode pelayanan, status kunjungan, rujukan, dan transfer antarunit. Rawat jalan yang ada menjadi alur pertama modul ini. |
| Rekam klinis | CPPT, tanda vital, diagnosis, prosedur, dan koreksi catatan. Memakai referensi kunjungan dan menyajikan riwayat lintas kunjungan sesuai izin. |
| Layanan klinis khusus | IGD memiliki triase dan disposisi. Rawat inap memiliki admisi dan penempatan tempat tidur. Gigi memiliki odontogram. Persalinan, operasi, dan rehabilitasi ditambahkan sebagai alur dengan data dan transisi sendiri. |
| Diagnostik | Permintaan internal maupun eksternal, spesimen dan hasil laboratorium, pemeriksaan dan laporan radiologi, serta referensi citra. Laboratorium dan radiologi memiliki alur verifikasi masing-masing. |
| Farmasi dan persediaan | Resep dari SIMRZ maupun dari luar, telaah dan penyerahan obat, jurnal stok per lokasi, batch, kedaluwarsa, dan retur. |
| Kesehatan masyarakat | Kegiatan berbasis wilayah dan sasaran, layanan lapangan, surveilans, serta agregasi kegiatan. Interaksi individual dapat ditautkan ke pasien dan kunjungan bila tersedia. |
| Transfusi darah | Donor, pengambilan, pengujian, pengolahan komponen, pelacakan kantong, dan distribusi. Cantumkan tautan ke penerima saat pelayanan transfusi tersedia. |
| Pembayaran dan klaim | Tarif, tagihan, pembayaran, dan klaim. Status pembayaran berdiri sendiri dari status pelayanan. |
| Pelaporan dan integrasi | Rekap operasional, adaptor SATUSEHAT/BPJS, pemetaan payload, dan antrean pengiriman yang dapat diulang. |
| Pendidikan klinis | Stase, penempatan, pasien yang ditugaskan, izin baca per bagian, karya latihan, versi, rubrik, dan umpan balik. |

### Profil dan modul yang aktif

Fondasi untuk setiap profil terdiri dari konfigurasi fasilitas, identitas dan akses, audit, serta identitas orang. Tabel ini menunjukkan paket awal di luar fondasi. Admin memilih layanan yang tersedia per lokasi atau unit setelah memilih profil.

| Profil | Paket awal | Tambahan sesuai layanan |
|---|---|---|
| Praktik mandiri dokter atau nakes | Kunjungan sederhana dan rekam klinis | Penjadwalan, resep, tagihan, dan template profesi |
| Praktik mandiri dokter gigi | Kunjungan, rekam klinis, dan odontogram | Rujukan diagnostik dan tagihan |
| Klinik pratama atau utama | Antrean rawat jalan, rekam klinis, dan rujukan | Farmasi, diagnostik, pembayaran, persalinan, atau rawat inap |
| Puskesmas | Rawat jalan, rekam klinis, rujukan, kesehatan masyarakat, dan pelaporan | Persalinan, rawat inap, farmasi, diagnostik, dan layanan lapangan per lokasi |
| Rumah sakit umum atau khusus | Kunjungan, rekam klinis, serta alur IGD dan rawat inap sesuai layanan | Diagnostik, farmasi, klaim, operasi, rehabilitasi, dan layanan spesialis |
| Apotek | Resep eksternal, penyerahan obat, dan persediaan | Pembayaran dan integrasi resep |
| Laboratorium mandiri | Permintaan eksternal, spesimen, dan hasil tervalidasi | Pembayaran dan pengiriman hasil |
| Balai atau fasilitas khusus | Paket sesuai layanan, misalnya diagnostik atau kunjungan rehabilitasi | Pilihan yang sama dari katalog modul |
| UTD | Donor, pengujian, komponen, dan distribusi | Integrasi permintaan darah dengan fasilitas penerima |

Pendidikan klinis dapat ditambahkan pada fasilitas yang menjadi wahana pendidikan. Apotek dan laboratorium mandiri dapat menerima resep atau permintaan dari luar tanpa membuat kunjungan poli. Kegiatan kesehatan masyarakat dapat dicatat sebelum data peserta tersedia.

### Aturan komposisi dan transaksi

- Simpan tipe fasilitas dan modul aktif sebagai konfigurasi. Penyediaan profil mengisi nilai awal, sedangkan fasilitas menyimpan aktivasi per lokasi dan unit. Menu memakai konfigurasi yang sama dengan pemeriksaan izin di server. Mengaktifkan modul memerlukan dependensinya. Menonaktifkan modul menghentikan transaksi baru sambil mempertahankan akses riwayat untuk petugas berwenang.
- Setiap modul memiliki tabel dan layanan tulis sendiri. Modul lain memanggil layanan tersebut melalui kontrak aplikasi dan menyimpan referensi ID. Gunakan satu transaksi untuk perubahan yang harus berhasil bersama, seperti penyimpanan SOAP, transisi kunjungan dan audit. Router memanggil layanan. Pelaporan mengambil data dari kueri baca.
- Pengiriman ke sistem eksternal memakai tabel antrean pengiriman. Simpan tugas pengiriman bersama transaksi lokal, lalu jalankan di luar transaksi pelayanan dengan kunci idempotensi dan riwayat percobaan.
- Pemeriksaan akses memakai peran dan cakupan lokasi atau unit. Akses mahasiswa tetap memerlukan penugasan aktif dan izin pembimbing per bagian. Modul pendidikan membaca rekam klinis lewat layanan baca yang memeriksa izin tersebut dan menulis karya hanya ke penyimpanannya sendiri.
- Siapkan struktur paket per domain ketika kode dipindahkan, dengan router, layanan, model, dan kueri baca yang dikelompokkan jika diperlukan. Selama migrasi struktur, pertahankan URL, ID, dan tabel yang sudah dipakai. Rakit router di `app/main.py` dan pertahankan satu jalur migrasi.

### Profil awal yang tersedia

Admin memilih profil organisasi di Master Fasilitas. Profil Umum mempertahankan layanan tambahan yang tersedia pada instalasi sebelumnya. Praktik Mandiri memulai dengan rawat jalan dan rekam klinis. Klinik menambahkan Farmasi sebagai layanan bawaan. Lokasi dapat mengikuti profil atau menentukan status Laboratorium, Radiologi, dan Farmasi secara eksplisit. Konfigurasi lokasi menentukan pilihan pada ruang kerja dan izin membuat permintaan baru di server. Antrean petugas tetap menerima penyelesaian pekerjaan yang sudah ada, dan riwayat tetap bisa diakses sesuai peran serta cakupan unit. Pengaturan per unit dan profil fasilitas lainnya menjadi tahap lanjutan.

### Fondasi fasilitas yang berjalan

Migrasi `d8ba6d6ce712` menyiapkan satu organisasi, Lokasi Utama, Poli Umum, dan penjamin Umum. Admin dapat mengubah nama organisasi dan menambah lokasi, unit rawat jalan, serta penjamin melalui **Master Fasilitas**. Kode lokasi dan penjamin unik per instalasi. Kode unit unik di lokasi masing-masing.

Kunjungan baru menggunakan unit dan penjamin dari master. Lokasi mengikuti unit, dan database menolak pasangan unit dan lokasi yang berbeda. Kunjungan lama dikaitkan ke Lokasi Utama dengan teks poli dan penjamin asli. Referensi unit dan penjamin untuk riwayat itu belum dipetakan. Lokasi pada antrean berfungsi sebagai filter. Cakupan akses petugas tersedia per unit dan aktivasi layanan tambahan tersedia per lokasi.

### Progres implementasi

| Tahap | Hasil |
|---|---|
| Rekam klinis dan pendidikan | SOAP per kunjungan. Penugasan pasien, izin baca per bagian, dan penyimpanan karya mahasiswa berjalan. Editor SOAP latihan dan layar telaah serta penilaian pembimbing tersedia. |
| Rawat jalan dan master fasilitas | Loket mendaftarkan kunjungan memakai unit serta penjamin. Antrean dapat difilter per lokasi. Kunjungan historis tetap mempertahankan label yang tersimpan. |
| Penempatan dokter dan DPJP | Migrasi `5fbd7ac8c219` menambah penempatan dokter per unit. Admin dapat menempatkan, menonaktifkan, atau mengaktifkan kembali penempatan. Loket dapat memilih DPJP aktif di unit kunjungan. Pilihan ini opsional agar fasilitas dapat mendaftarkan pasien sebelum DPJP diketahui. DPJP tampil di antrean dan CPPT, termasuk setelah penempatannya dinonaktifkan. |

SIMRZ memakai akun `doctor` dan `teacher` aktif sebagai sumber daftar dokter saat ini. Peran `doctor` dapat menjalankan alur klinis. Akses fitur pembimbing tetap mengikuti peran akademik yang sudah ada. Penempatan menentukan kelayakan dipilih sebagai DPJP. Cakupan otorisasi terhadap antrean dan CPPT masih mengikuti peran yang berlaku. Setelah registrasi, loket dan admin dapat menetapkan atau mengganti DPJP pada kunjungan aktif dari ringkasan pasien. Perubahan dicatat di audit kunjungan. Pilihan dokter mengikuti unit kunjungan dan formulir lama ditolak jika DPJP sudah berubah.

### Tampilan IGD

Menu **IGD** membuka **Antrean Pasien** dengan posisi IGD. Filter **Belum triase**, **Merah**, **Kuning**, dan **Hijau** memakai penilaian terakhir serta mempertahankan cakupan unit petugas. Pendaftaran dari tampilan IGD memilih Rawat Darurat saat unit IGD tersedia. Registrasi, triase, dan perubahan tahap memakai layanan dan transaksi yang sama dengan Antrean Pasien.

Administrator memilih **triase rutin 3 warna** atau **ESI/ATS 5 tingkat** di Master Fasilitas. Panduan IITT tersedia sebagai bagian opsional pada mode 3 warna. Pada mode 5 tingkat, pilihan petugas dan zona antrean disimpan terpisah. Zona ESI 2, ATS 2, dan ATS 5 mengikuti pengaturan fasilitas. Antrean ATS menghitung target menurut level tercatat (segera, 10, 30, 60, dan 120 menit). Penilaian lama mempertahankan level dan warna yang telah disimpan. [WHO IITT](https://www.who.int/tools/triage) · [ENA ESI](https://www.ena.org/education/emergency-nursing-triage-education-program/triage-portfolio) · [ACEM ATS](https://acem.org.au/Content-Sources/Advancing-Emergency-Medicine/Better-Outcomes-for-Patients/Triage)

Penilaian ulang menghasilkan baris baru pada `triase`. Kedatangan memakai `kunjungan.masuk_at`, akhir triase memakai `triase.dicatat_at`, petugas berasal dari akun aktif, dan dokter pertama memakai `kunjungan.dokter_melihat_at`. Pada triase rutin, petugas mengisi cara datang, jenis kasus, dan kondisi tiba. Kartu ABCDE memuat pilihan cepat, tanda vital, dan komponen GCS dengan total terhitung. Temuan kritis ditandai pada formulir dan riwayat. Henti napas atau nadi tidak teraba memungkinkan simpan cepat ke zona merah tanpa isian administratif dan tanda vital lengkap. DOA merupakan pilihan kondisi tiba yang eksplisit. Penyelesaian kunjungan mencatat disposisi. Ringkasan waktu respons di rekam medis dan detail baris Antrean Pasien menampilkan waktu datang, mulai triase pertama, triase pertama selesai, dan dokter pertama. Antrean IGD menampilkan durasi dari kedatangan hingga dokter pertama setelah waktu tersebut tercatat. Detail baris untuk peran klinis menampilkan waktu, keluhan, tanda vital, dan peringatan dari penilaian triase terakhir. Jika petugas lain sudah memulai pemeriksaan, dokter dapat mencatat kontak pertama dari baris pasien di antrean. Penyimpanan mencatat audit dan memperbarui antrean dengan filter yang masih aktif. Ringkasan operasional menghitung pasien aktif yang belum ditriase, menunggu dokter setelah triase, mendekati target dokter, dan lewat target dokter. Peringatan mendekati target berlaku sejak sisa waktu lima menit hingga tepat pada tenggat. Hitungan mengikuti cakupan lokasi dan unit yang dapat diakses petugas, serta tetap terlihat ketika daftar disaring menurut warna. Petugas dapat membuka filter operasional dari angka ringkasan, menggabungkannya dengan filter warna, dan menghapusnya secara terpisah.

Untuk integrasi, Encounter IGD menggunakan kelas `EMER`. Formulir triase menyarankan kandidat ICD-10 dari katalog lokal berdasarkan frasa keluhan dan padanan istilah Indonesia–Inggris. Petugas memilih kode, dan keluhan berkode divalidasi terhadap katalog ICD-10 dan diagnosis IGD memakai ICD-10. Tanda vital terpilih menyimpan kode LOINC dan AVPU menyimpan kode SNOMED CT sesuai playbook. Kondisi pasien tiba pada playbook menggunakan Observation terkait Encounter dengan LOINC `75910-0` (CTAS). Pemetaan ke CTAS dan pengiriman FHIR memerlukan implementasi lanjutan. [Playbook IGD SATUSEHAT](https://satusehat.kemkes.go.id/platform/docs/id/interoperability/igd/)

### Layout antarmuka

Workspace SIMRZ mengambil rujukan dari `hepatika-tailwind`, adaptasi tema admin oleh Mohammad Rizki di fork pribadinya dari mLITE, pada checkout lokal `43b054be`. Bar atas menampilkan pintasan dan menu akun. Modul dikelompokkan di sidebar desktop yang dapat dilipat atau dibuka lewat dialog di ponsel. Pencarian dan aksi kontekstual berada di area kerja. Halaman masuk memakai dua panel di desktop dan satu kartu di ponsel.

### Ruang kerja berpusat pada pasien

Pencarian, daftar pasien dan antrean membuka `/pasien/{id}`. Jika dibuka dari antrean, workspace memilih kunjungan dari baris tersebut. Ringkasan menampilkan identitas dan konteks kunjungan. Jika ada beberapa kunjungan aktif dan belum ada yang dipilih, petugas memilih dari tabel. Tabel menampilkan tanggal, unit/lokasi, DPJP, status dan tindakan. Di ponsel, unit/lokasi dan DPJP dapat dilihat setelah kunjungan dibuka.

Loket melihat data administrasi kunjungan dan dapat membuka formulir pendaftaran dengan nomor RM yang sudah terisi. Staf klinis dapat membaca CPPT per kunjungan dan menulis pada kunjungan aktif. Catatan dibuka dari tabel CPPT. Mahasiswa tetap memakai ruang kerja pendidikan dan akses baca sesuai izin pembimbing. Cakupan otorisasi lokasi dan unit merupakan tahap lanjutan. Tahap ini memakai skema kunjungan dan SOAP yang ada.

### Alur kunjungan berbasis status

Pasien menjadi pusat riwayat dan tindakan. Kunjungan menjadi satuan alur operasional. Petugas yang membuka pasien dari antrean langsung melihat tahap kunjungan, lokasi pelayanan terakhir yang dikonfirmasi, dan tindakan yang dapat dilakukan menurut perannya. Tabel antrean dan ruang kerja pasien membaca status dari sumber yang sama.

Alur utama rawat jalan yang diusulkan dimulai dari registrasi, persiapan atau triase jika diaktifkan, pemeriksaan, lalu penyelesaian. Profil fasilitas menentukan tahap dan syarat perpindahannya. Rawat jalan sederhana dapat melewati triase. IGD dapat memakai jalur triase sendiri. Ketika petugas mengambil atau menyerahkan pelayanan secara fisik, SIMRZ mencatat lokasi dan waktu sesuai tindakan itu. Perubahan status administratif sendiri hanya mengubah tujuan antrean.

Permintaan laboratorium, radiologi, farmasi, dan pembayaran memiliki status pekerjaan masing-masing yang terkait dengan kunjungan yang sama. Contohnya, menandatangani permintaan lab memasukkan pekerjaan ke antrean laboratorium dan menampilkan statusnya di ruang kerja pasien. Jika hasilnya menjadi prasyarat penyelesaian, tindakan penyelesaian menunjukkan alasan masih tertahan. Pemeriksaan yang bisa berjalan bersamaan tetap memiliki antrean masing-masing. Hasil diterima kembali pada kunjungan yang sama dan pemenuhan syarat membuka tindakan lanjutan sesuai peran.

Di modular monolith FastAPI, layanan transisi akan memeriksa status asal, peran, cakupan unit dan syarat layanan pada server. Transisi, catatan audit, dan penempatan pekerjaan lokal disimpan dalam transaksi yang sama. Pengiriman eksternal dapat memakai antrean pengiriman yang sudah direncanakan, dengan pengulangan aman. HL7/FHIR dapat membawa data dan status yang relevan melalui adaptor. Keputusan klinis seperti penetapan prioritas triase berasal dari petugas berwenang atau protokol fasilitas yang telah ditetapkan.

Dasbor operasional dirancang sebagai tabel per tahap dan unit, dengan jumlah kunjungan, waktu sejak masuk tahap, serta alasan tertahan. Setiap baris yang dapat diakses membuka kunjungan terkait. Tabel Antrean Pasien saat ini diperbarui setiap 30 detik dengan HTMX ketika halaman aktif dan tabel sedang tidak digunakan. Akses lintas unit mengikuti cakupan petugas.

**Implementasi awal.** Antrean Pasien merangkum jumlah pasien per tahap, durasi tahap, dan langkah berikutnya. Ringkasan kunjungan di ruang kerja pasien menampilkan langkah sesuai tahap dan peran. Loket atau admin dapat membatalkan kunjungan yang terdaftar, staf klinis dapat memulai pemeriksaan secara eksplisit, dan penyelesaian tersedia setelah CPPT pertama dicatat. Penyimpanan CPPT langsung pada kunjungan terdaftar tetap memulai tahap diperiksa. Aksi di ruang kerja pasien memakai transisi yang sama dengan antrean. Tabel Perjalanan Kunjungan merangkum registrasi, waktu petugas memulai pemeriksaan, CPPT pertama, dan penyelesaian atau pembatalan. Umur tahap pemeriksaan memakai waktu mulai yang tercatat di audit atau waktu CPPT pertama jika tahap dimulai melalui penyimpanan CPPT. Untuk kunjungan historis, waktu yang tidak dicatat tetap kosong. Modul lanjutan dapat menambah log transisi tersendiri saat triase, perpindahan fisik, dan pekerjaan penunjang tersedia.

#### Prototipe tabel conveyor

Satu baris mewakili satu kunjungan aktif. Tujuh kolom desktop adalah Pasien, Stasiun saat ini, Progres pelayanan, Waktu, Penanggung jawab, Hambatan, dan Aksi berikutnya. Kolom pasien dan header dikunci dalam area gulir. Di layar kecil, Pasien, Stasiun, Waktu, dan Aksi tetap terlihat. **Buka detail** memuat konteks administratif, serta progres dan hambatan yang tidak muat di tabel kecil.

Prototipe menunjukkan tahap registrasi, pemeriksaan, dan penyelesaian. Waktu di tahap dan total durasi ditampilkan terpisah. Hambatan aktual saat ini adalah CPPT belum tersimpan sebelum penyelesaian. Loket mengetik nomor RM atau nama pada formulir. Kandidat dari seluruh master pasien dimuat lewat AJAX dan muncul di panel kanan sambil mempertahankan fokus pada field. Panel pendaftaran pasien baru dibuka melalui tombol tersendiri. Setelah disimpan, nomor RM terisi di formulir kunjungan dan pilihan unit serta penjamin tetap tersedia. Pendaftaran kunjungan memperbarui tabel tanpa berpindah halaman dan menyediakan tautan ke kunjungan yang baru dibuat. Percobaan ulang dengan ID permintaan yang sama mengembalikan kunjungan yang sudah tersimpan. Aksi utama mengikuti peran dan kesiapan kunjungan. Mulai, selesai, dan batal dari tabel melakukan transisi tanpa berpindah halaman, lalu memperbarui baris dan jumlah pasien per tahap. Target operasional per tahap dapat diatur melalui `TARGET_MENUNGGU_MENIT` dan `TARGET_DIPERIKSA_MENIT`. Jika diatur, Antrean Pasien menampilkan selisih durasi dan mengurutkan kunjungan yang melewati target berdasarkan selisih terbesar. Kunjungan dengan selisih yang sama tetap mengikuti urutan registrasi. Staf dengan akses klinis dapat menetapkan atau mencabut penanda Emergensi dari detail baris kunjungan aktif. Antrean menempatkan kunjungan bertanda Emergensi di atas kunjungan biasa, sebelum pengurutan lewat target. Penanda ditetapkan oleh petugas dan perubahan dicatat di audit. Petugas klinis dapat mencatat triase opsional beserta catatan penilaian dari ruang kerja kunjungan aktif. Antrean menampilkan prioritas terakhir: penanda Emergensi manual didahulukan, kemudian triase merah, kuning, dan antrean biasa yang mencakup hijau serta kunjungan tanpa triase. Dalam setiap kelompok, pengurutan tetap mengikuti selisih target durasi dan urutan registrasi. Penilaian ulang menyimpan riwayat petugas, waktu, catatan, dan prioritas tanpa mengubah tahap kunjungan. Progres permintaan penunjang dirangkum di kolom Progres pelayanan. Pembaruan berkala mempertahankan baris detail yang terbuka serta posisi gulir tabel.

### Antrean Pasien lintas layanan

Tabel Antrean Pasien menampilkan satu baris per pasien dalam cakupan akses petugas. Pasien tetap terpantau selama kunjungan aktif atau ada pekerjaan Laboratorium, Radiologi, atau Farmasi yang belum selesai, termasuk setelah kunjungan pengirim ditutup. Jika ada beberapa kunjungan, sistem menampilkan posisi utama aktif dan meletakkan kunjungan terkait di detail baris. Filter posisi dapat memilih layanan utama, unit atau bangsal tertentu, atau pekerjaan penunjang yang belum selesai. Filter Lab atau Radiologi menunjukkan pekerjaan penunjang yang terkait dengan pasien. Posisi utama, bangsal, dan tempat tidur tetap berasal dari kunjungan atau admisi yang tercatat. Bangsal bernama ICU dapat dipilih sebagai unit; jenis perawatan ICU tersendiri dan alur IGD masih menunggu implementasi. Filter lokasi tetap mengikuti fasilitas fisik.

### Identitas pasien saat pendaftaran

Tray Antrean Pasien dan halaman Pendaftaran memakai formulir dan validasi yang sama. SIMRZ membuat nomor RM dan meminta nama, NIK 16 digit, serta data sosial (agama, pekerjaan, pendidikan, dan status perkawinan) untuk pendaftaran biasa. Tanggal lahir, jenis kelamin, alamat, telepon, dan kontak terdekat dicatat bila tersedia.

Apabila identitas tidak tersedia, petugas dapat memilih dasar surat pengantar dan mengisi nama sesuai dasar identitas, instansi penerbit, serta nomor surat. Data sosial yang tersedia tetap dapat dicatat. SIMRZ menyimpan referensi surat dan aksi pendaftaran di audit. Petugas memeriksa kewenangan dan keaslian dokumen. Migrasi menjaga informasi yang sudah ada dan membiarkan kolom baru pada data lama kosong sampai informasinya tersedia. [Permenkes 24/2022, Pasal 14](https://jdih.kemkes.go.id/common/dokumen/2022permenkes024.pdf#page=7)

Jika nama, NIK, dan surat belum diketahui, opsi **Tidak dikenal** membuat rekam sementara dengan nomor RM sendiri dan nama yang dibedakan oleh nomor itu. NIK serta referensi surat disimpan kosong. Data seperti jenis kelamin dapat ditambahkan bila diketahui saat pendaftaran. Rekam menampilkan status **Identitas sementara**. Loket dan admin dapat memakai **Lengkapi identitas** untuk memperbarui rekam yang sama berdasarkan NIK atau surat pengantar. Pembaruan mempertahankan nomor RM dan relasi kunjungan, direkam di audit, serta berhenti jika NIK sudah ada pada rekam lain. Jika terjadi konflik, **Bandingkan kedua rekam** menampilkan identitas dan lima kunjungan terbaru masing-masing rekam. Peninjauan dibatasi untuk loket atau admin dan tercatat di audit. Loket dapat mengajukan tinjauan duplikat dari layar pembanding. Admin membuka **Tinjauan Identitas** untuk memeriksa pasangan dan mencatat keputusan serta alasannya. Setelah keputusan Orang yang sama, admin dapat membuka pratinjau dampak konsolidasi. Pratinjau menunjukkan rekam rujukan, jumlah data terkait, penempatan mahasiswa yang beririsan, dan keputusan lain untuk rekam sementara yang sama. Membuka pratinjau tercatat di audit. Admin dapat mengaktifkan atau mencabut satu tautan rujukan dari rekam sementara. Tautan tampil di ruang kerja pasien, tanpa mengubah kunjungan atau penugasan. Selama tautan aktif, perbarui identitas pada rekam rujukan melalui prosedur yang sesuai atau cabut tautan sebelum melengkapi rekam sementara. Penggabungan rekam merupakan alur tersendiri.

### Pemeriksaan terstruktur per kunjungan

Migrasi `c6415ffc0cb5` menambah tabel `tanda_vital` dan `diagnosis`. Staf klinis mencatat pengukuran yang tersedia, termasuk tekanan darah, nadi, respirasi, suhu, SpO₂, dan berat. Dokter, dosen klinis, dan admin dapat mencatat diagnosis melalui input kode dan keterangan manual dengan versi ICD-10 atau ICD-11. Satu kunjungan memiliki paling banyak satu diagnosis utama.

Ruang kerja pasien menampilkan data dalam tabel pada kunjungan yang dipilih. Catatan menyimpan waktu dan pencatat serta masuk ke audit. Pencatatan baru dibatasi pada kunjungan aktif. Pada kunjungan selesai, petugas berwenang dapat mengoreksi catatan pemeriksaan yang sudah ada. Peralihan status dan penyelesaian kunjungan tetap mengikuti alur CPPT. Pembimbing dapat membuka akses baca mahasiswa untuk kedua tabel secara terpisah. Di editor CPPT, tombol **Tanda vital terakhir** menyalin pengukuran yang berlaku untuk kunjungan tersebut ke bagian Objektif. Nilai yang kosong tidak disertakan. Templat SOAP, pemeriksaan fisik, dan edukasi pulang menambah isi setelah teks yang sudah ada. Pencarian katalog ICD menjadi pekerjaan lanjutan.

### Koreksi catatan pemeriksaan

Migrasi `bb6d1014d182` menambah riwayat koreksi tanda vital dan diagnosis. Petugas berwenang memilih **Koreksi** dari tabel kunjungan aktif atau selesai. Koreksi pada kunjungan selesai dicatat sebagai amendemen di audit serta mempertahankan status dan waktu selesai kunjungan. CPPT yang telah disimpan tetap tersedia untuk dibaca. Formulir mengisi nilai yang berlaku dan meminta alasan. SIMRZ mempertahankan nilai lama, menandainya sebagai sudah diganti, dan menyimpan versi pengganti beserta pencatat, waktu, dan alasan. Penyimpanan versi pengganti dan audit berada dalam satu transaksi. Mahasiswa dengan izin baca melihat versi yang berlaku.

Diagnosis utama dibatasi pada satu versi berlaku per kunjungan. Koreksi lintas kunjungan dan penggantian ulang versi yang sama ditolak. Kunjungan yang selesai tetap baca-saja. Migrasi menolak downgrade setelah koreksi tersimpan agar versi klinis dan alasannya tetap terjaga.

Ruang kerja rekam rujukan menampilkan nomor RM sementara yang tertaut aktif dan dapat diakses oleh petugas. Pemilihan tautan membuka ruang kerja nomor RM asal dengan riwayatnya sendiri. Pencabutan tautan menghapus navigasi kedua arah. Evaluasi kebutuhan penggabungan fisik setelah penggunaan alur ini, dengan perhatian pada kunjungan aktif, relasi CPPT, audit, penugasan mahasiswa, dan pemulihan data.

### Cakupan akses petugas rawat jalan

Admin memberi atau mencabut akses per unit di **Master Fasilitas → Akses Unit Petugas**. Satu akun dapat menerima beberapa unit di lokasi yang sama atau berbeda. Pembatasan berlaku setelah `BATASI_AKSES_UNIT=true` diatur dan aplikasi dimulai ulang. Admin tetap dapat membuka semua unit. Penempatan DPJP dan cakupan akses petugas diatur secara terpisah.

Untuk staf klinis, cakupan diterapkan pada pencarian pasien, ruang kerja pasien, antrean, serta akses langsung dan perubahan kunjungan. Loket tetap mencari seluruh master pasien untuk pendaftaran dan pemeriksaan identitas. Kunjungan yang tampil dan unit tujuan yang dapat dipilih tetap dibatasi. Kunjungan lama yang belum memiliki unit tersedia bagi admin saat pembatasan aktif. Akses mahasiswa tetap mengikuti penugasan dan izin pembimbing.

### Proyeksi pengembangan

| Urutan | Cakupan | Kriteria selesai |
|---|---|---|
| 1. Cakupan akses dan penugasan | Cakupan unit rawat jalan tersedia. Verifikasi pemberian akses pada setiap lokasi sebelum mengaktifkan pembatasan. Terapkan cakupan yang sama pada modul baru. | Tes akses lintas unit mencakup halaman dan POST langsung. Data historis tetap dapat dibaca oleh petugas berwenang. |
| 2. Rawat jalan terstruktur | Lanjutkan tabel tanda vital dan diagnosis yang sudah tersedia dengan katalog ICD dan alur amendemen setelah kunjungan selesai. | Data terikat pada kunjungan pasien yang benar. Akses mahasiswa tetap dibatasi penugasan aktif dan izin pembimbing. |
| 3. Profil fasilitas pertama | Paket praktik mandiri dan klinik tersedia melalui konfigurasi organisasi serta pengaturan per lokasi. Editor SOAP latihan, permintaan revisi, dan penilaian pembimbing tersedia. | Instalasi satu lokasi dapat dipakai dengan konfigurasi minimal. Instalasi klinik dua lokasi lolos uji pemisahan akses dan migrasi. |
| 4. Penunjang dan perluasan | Bangun farmasi serta laboratorium dengan permintaan internal dan eksternal. Lanjutkan kesehatan masyarakat, IGD, rawat inap, radiologi, transfusi, pembayaran, serta klaim menurut kebutuhan fasilitas. | Profil apotek dan laboratorium dapat diuji mandiri. Setiap profil baru melewati uji instalasi, upgrade, batas akses, dan integrasi yang relevan. |

## 0. Academic workflow (teaching hospital)

SIMRZ is used in an academic hospital: students (koas / residents) practise completing an electronic medical record, and teachers grade the work and give feedback.

**Core rule: students never write into the real medical record.** The real chart (`catatan_soap`) belongs to the treating doctors. A student writes their *own version* of the record in a separate table (`karya_mahasiswa`). It is a practice copy: it never appears in the patient's real chart and nothing a student does can interrupt the doctor-patient record.

**Implemented** (`app/models/academic.py`, `auth.py`, `audit.py`, `app/services/workflow.py`, migration `a6de298e818f`, `tests/test_workflow.py`):

```
draft --submit--> submitted --grade--------> graded (final)
                      |
                      +--request_revision--> revision_requested --submit--> submitted
```

- **Roles:** admin, registrar, student, teacher, doctor, nurse, pharmacist.
- **Placement (`Penempatan`):** a student is assigned to a rotation (`Stase`) under one supervising teacher for a period.
- **Patient access (`PenugasanPasien`):** a student can open and work on a patient only if the patient is assigned to one of their *active* placements. The supervising teacher (or an admin) assigns patients, with start and optional end dates. Assignments lapse when the date range or the placement ends.
- **Audit (`AuditLog`):** every patient view, creation, submission, grade and revision request is logged, and so are denied attempts (committed immediately so they survive the rollback of the failed request).
- **Snapshots (`KaryaVersi`):** every submission stores an immutable copy. Grades and comments point to a version, so editing after a revision request never changes what was graded.
- **Rubrics:** weighted criteria per work type (SOAP, anamnesis, case report, reflection). The grade is normalised to 0-100 and every criterion must be scored.
- **Feedback:** per-criterion comments, an overall Tiptap feedback block, and inline comments anchored to a section (S/O/A/P) with an optional quoted passage. A revision request needs at least one comment.
- Only the supervising teacher of the placement can review or grade; students see only their own work.

**Real-chart access for students (supervisor-controlled, read-only).** A student sees nothing of the real chart by default. The supervising teacher switches individual parts of the chart on or off per student and per patient (`AksesBagian`, screen `/pembimbing/akses`):

- Default deny: no row means no access. Revoking applies on the next page load, because access is checked on every read.
- Access requires both an active assignment (patient linked to the student's active placement) and the switch for that section; when the assignment or placement ends, access ends even if the switch is still on.
- Sections available to grant: doctors' notes (SOAP), vital signs, and diagnosis. Each section is checked independently on every request and the student workspace only displays granted sections. Lab, radiology, and prescriptions stay reserved. Existing SOAP grants carry over. Vital sign and diagnosis permissions start off until granted.
- Only the student's own supervisor (or an admin) can change a switch; changes (`grant` / `revoke`), reads (`view`) and refusals (`denied`) are all audit-logged.
- The student view (`/mahasiswa/pasien/{id}/chart`) is read-only and clearly labelled; students have no route that writes to the real chart.

**Student workspace.** From Pasien Saya, students open SOAP latihan for an active patient assignment and placement. They can save a draft, read supervisor comments and submitted versions, and send the exercise or a requested revision to their supervisor. Work remains in the academic tables even when read access to the real chart has never been granted.

**Supervisor workspace.** The Telaah karya queue lists the supervisor's assigned students' submitted SOAP versions, revision requests, and graded work. The detail page pairs the submitted snapshot with rubric scoring or a revision request tied to a SOAP section and optional quote. Students can reopen the grade and feedback from their own active assignment. For local evaluation, a sample rubric can be created with `uv run python -m app.cli buat-rubrik-soap-demo`.

**Administration.** Admins can create student and supervisor accounts, set up rotations, create placements and update their end dates, and build weighted SOAP rubrics. A rubric's criteria stay fixed once created, so changing the scoring design means creating a new rubric. Deactivation removes a rubric from new grading without changing prior grades. Patient assignments and read grants remain in Akses Chart Mahasiswa.

**Teaching dashboard.** The dashboard summarizes SOAP progress and average final grades per rotation. Teachers see their own supervision scope. Admins see installation-wide aggregates. The active filter includes current placements and counts only current patient assignments in the assignment columns. Work columns count existing works in the selected placements. The average uses the latest final grade for each work's current graded version, excluding missing grades.

**Not built yet (next):**

1. Ward-based assignment (needs visits/wards, see section 2).

**Open decisions:**

- **Comparison view.** Optionally let the teacher view the student's record next to the real one during grading.
- **Grading scale and passing mark** per institution; multiple graders per work (e.g. second examiner) are not modelled.
- **Anonymised export** of graded work for portfolios and accreditation (patient name and NIK removed).

## 1. Authentication, roles, audit (implemented; hardening notes)

**Implemented:** session login (argon2id hashing, signed HttpOnly SameSite=Lax cookie, 8 h), role checks on every route, CSRF tokens on all POSTs, login throttling (5 failures per username+IP per 5 min), audit log. The doctor name on real notes now comes from the logged-in user. Students are excluded from the real EMR, registration and module pages.

**Still to do:** password change/reset, forced change of initial passwords, an in-process throttle only works for one worker (move to Redis/DB when scaling), session revocation on password change, `Secure` cookies and HSTS behind HTTPS (`COOKIE_HTTPS_ONLY=true`), and DB-level append-only rules for `audit_log`.

**Original rationale:** `/simpan-soap` hardcoded the doctor name and every route was public.

### Models

```python
class Role(str, enum.Enum):
    ADMIN = "admin"
    REGISTRAR = "registrar"   # loket pendaftaran
    DOCTOR = "doctor"
    NURSE = "nurse"
    PHARMACIST = "pharmacist"

class User(Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))   # argon2id
    full_name: Mapped[str] = mapped_column(String(150))
    role: Mapped[Role]
    str_number: Mapped[str | None] = mapped_column(String(30))  # STR (practice registration), doctors/nurses
    is_active: Mapped[bool] = mapped_column(default=True)

class AuditLog(Base):   # implemented in app/models/audit.py
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    action: Mapped[str] = mapped_column(String(30))     # view / create / update / print
    entity: Mapped[str] = mapped_column(String(50))     # "pasien", "catatan_soap", ...
    entity_id: Mapped[int]
    ip: Mapped[str | None] = mapped_column(String(45))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

### Implementation notes

- Session cookie (HttpOnly, SameSite=Lax, Secure in production) with server-side sessions, which fits HTMX better than JWT. Add CSRF tokens on POST forms.
- A `require_role(*roles)` FastAPI dependency; replace the hardcoded doctor with `current_user`.
- **Log reads, not just writes.** Viewing a medical record is the access that matters for privacy audits.
- Make audit rows append-only (no update/delete routes; revoke UPDATE/DELETE on PostgreSQL).
- Rate-limit `/login`.

## 2. Alur kunjungan dan pemetaan mLite

mLite memakai kerangka PHP modular dan skema MySQL/MariaDB. Analisis ini memakai checkout lokal `43b054be` beserta perubahan kerja yang tersedia, dengan rujukan utama `mlite_db.sql`, `plugins/pasien`, `plugins/rawat_jalan/Admin.php` dan `plugins/dokter_ralan/Admin.php`. Alur rumah sakit diterapkan di FastAPI dengan model, migrasi, dan antarmuka SIMRZ.

| Area | Rujukan mLite | Rencana dan status SIMRZ |
|---|---|---|
| Identitas dan master | `pasien.no_rkm_medis`, `poliklinik`, `dokter`, `penjab` | `Pasien.no_rm` tetap identitas lokal. Loket memilih unit dan penjamin berkode. Label disimpan bersama kunjungan untuk riwayat. Loket dapat memilih DPJP dari penempatan aktif di unit. |
| Registrasi dan antrean | `reg_periksa.no_rawat` menghubungkan pasien, poli, dokter, penjamin, dan status. `no_reg` adalah nomor antrean terpisah. `booking_registrasi` menyimpan pemesanan sebelum kunjungan aktual. | `Kunjungan` menghubungkan pasien dan konteks rawat jalan. Loket mendaftarkan pasien lewat nomor RM, lalu staf klinis membuka CPPT dari antrean. Nomor kunjungan dihasilkan secara independen. Nomor antrean per poli, pemesanan, rujukan internal, dan penjadwalan masih dalam rencana. |
| Pemeriksaan dan diagnosis | `pemeriksaan_ralan` menyimpan temuan, ukuran vital, penilaian, dan instruksi per `no_rawat`. `diagnosa_pasien` menyimpan diagnosis dan prioritasnya. | `CatatanSOAP` wajib terkait ke kunjungan pasien yang sama dan tetap memakai Tiptap. Selanjutnya tambahkan `TandaVital` dan `Diagnosis` terstruktur dengan kode, versi ICD, dan penanda diagnosis utama. |
| Penunjang | Plugin `laboratorium`, `radiologi`, `mini_pacs`, dan `orthanc` menangani permintaan, pemeriksaan, serta hasil. | Kaitkan permintaan dan hasil dengan kunjungan. Tambahkan data terstruktur, kemudian aktifkan bagian baca-saja di layar pembimbing per bagian yang sudah tersedia. |
| Farmasi dan pembayaran | `resep_obat`, `apotek_ralan`, `farmasi`, `kasir_rawat_jalan`; `reg_periksa` mempunyai status pembayaran sendiri. | Tambahkan resep dan penyerahan obat yang merujuk kunjungan. Simpan status pembayaran di entitas tagihan agar perubahan pembayaran berdiri sendiri. |
| IGD dan rawat inap | Plugin `igd`, `rawat_inap`, `dokter_igd`, dan `dokter_ranap`. | Kembangkan triase IGD dan perpindahan bangsal setelah fondasi kunjungan stabil. Dari situ, penugasan mahasiswa dapat diperluas ke pasien di bangsal. |
| Integrasi eksternal | Plugin `jkn_mobile`, `vclaim`, `pcare` dan `satu_sehat`. | Tambahkan adaptor setelah kode master dan identitas eksternal disepakati. Lihat bagian 3. |
| Pengajaran | Alur klinis mLite memberi konteks untuk kasus praktik. | Penempatan dan akses baca mahasiswa tetap berlandaskan penugasan pasien dan izin pembimbing. Penulisan, versi, rubrik, serta nilai tetap di alur akademik pada bagian 0. |

### Rawat jalan di FastAPI

- Loket dan admin dapat membuat kunjungan `terdaftar` di `/rawat-jalan` dan membatalkannya sebelum pemeriksaan. Staf klinis yang berwenang dapat membuka CPPT. Aksi mulai pemeriksaan atau penyimpanan SOAP pertama mengubah status menjadi `diperiksa`. Penyelesaian memerlukan SOAP tersimpan. Riwayat kunjungan selesai tetap bisa dibuka dari rekam pasien.
- Status dan catatan berubah dalam satu transaksi. Aksi pembuatan, penyelesaian, pembatalan, pembacaan CPPT, dan penulisan SOAP masuk ke audit log. Sesi, peran, dan CSRF memakai mekanisme yang sudah ada.
- Migrasi Alembic `7b21e180c4ab` membuat satu kunjungan historis berstatus selesai per SOAP lama. Waktu dan pasien berasal dari catatan asli. Poli, DPJP, dan penjamin tetap kosong karena data lama belum menyimpannya. `LEGACY-<id SOAP>` adalah penanda rekonstruksi riwayat SIMRZ.
- Impor mLite adalah fase tersendiri. Pertahankan pemetaan eksplisit untuk `no_rkm_medis` dan `no_rawat`, rekonsiliasi master sebelum mengaitkan pemeriksaan, dan tentukan padanan untuk status di luar alur dasar seperti `Dirujuk` dan `Dirawat`. Status `Sudah` perlu verifikasi makna operasional sebelum dipetakan ke `diperiksa` atau `selesai`. Validasi pemetaan lewat data sintetis dan pertahankan kunci sumber agar impor dapat diulang tanpa duplikasi.

### Related fixes

- **No-RM generation:** stop deriving it from `max(id)+1`. Use a counter table (or a PostgreSQL sequence) updated in the same transaction, so concurrent registrations can't collide. Keep the number independent from the row id.
- **Patient fields:** date of birth, sex, address, phone, and emergency contact are missing; add them with registration. Age and sex drive most clinical decisions.
- **Soft delete:** medical records should not be hard-deleted; use `is_voided` plus reason and actor.
- **Structured SOAP:** consider four Tiptap fields (S, O, A, P) or a JSON schema with named sections, so Assessment can link to coded diagnoses.

## 3. Integrations (later)

- **SATUSEHAT** (Kemenkes) FHIR API: map `Pasien`, `Kunjungan`, `Diagnosis` to FHIR `Patient`, `Encounter`, `Condition`.
- **BPJS** (VClaim / Antrean) if serving JKN patients.
- **ICD-11**: WHO ICD API for diagnosis search; keep `versi_icd` so ICD-10 and ICD-11 can coexist during transition.

## 4. Engineering hygiene

- Tests: workflow tests exist (`uv run pytest`); add httpx `AsyncClient` route tests next, starting with registration duplicate-NIK and SOAP save/render.
- CI: GitHub Actions running ruff, pytest, and `npm run build`.
- PostgreSQL dengan `asyncpg` menjadi acuan pengembangan dan deployment SIMRZ. Verifikasi migrasi Alembic dan perilaku yang bergantung pada transaksi, constraint, atau konkurensi di PostgreSQL. Tes SQLite yang ada tetap dapat dipakai untuk regresi cepat. Pemindahan data instalasi SQLite direncanakan terpisah.
- Run `uv lock` after the Python version change so `uv.lock` matches `pyproject.toml`.

### Katalog ICD lokal untuk Assessment

SIMRZ mencari kode atau nama dalam katalog lokal saat dokter, dosen klinis, atau admin mengetik di bagian A pada template SOAP. Pemilihan kandidat menambahkan kode dan nama ke narasi. Simpan CPPT untuk menyimpan narasi. Gunakan formulir Diagnosis untuk mencatat diagnosis terstruktur dan menentukan diagnosis utama.

Dump mLITE yang ditinjau memiliki skema tabel penyakit dengan kolom `kd_penyakit` dan `nm_penyakit`, tanpa isi katalog. Setelah migrasi, impor CSV UTF-8 dari katalog yang digunakan faskes. CSV harus memiliki kolom `kode,nama`. Jalankan `uv run python -m app.cli impor-icd --versi 10 katalog.csv` atau pilih versi `11` untuk kode tunggal ICD-11. Impor ulang memperbarui nama menurut pasangan versi dan kode. Pencarian berjalan di SIMRZ dan tidak mengirim narasi ke layanan eksternal.

### Permintaan dan progres penunjang

Dokter, dosen klinis, atau admin mengirim permintaan laboratorium atau radiologi dari ruang kerja kunjungan yang sedang diperiksa. Pemeriksaan dapat dipilih dari katalog lokal per layanan atau diisi sebagai teks. Permintaan berkode menyimpan nama saat dibuat dan kode dari katalog sehingga impor ulang katalog tidak mengganti nama pada permintaan sebelumnya. Petugas laboratorium dan radiologi membuka antrean layanan masing-masing, dengan cakupan berdasarkan unit pengirim jika pembatasan unit aktif. Saat permintaan mulai diproses dan saat hasil diterbitkan, status permintaan tercatat di audit dan ditampilkan di ruang kerja pasien serta Antrean Pasien. Peminta berwenang dapat membatalkan permintaan yang masih menunggu. Pelayanan penunjang berjalan paralel dengan kunjungan utama dan dapat diselesaikan setelah kunjungan ditutup. Petugas layanan menerbitkan hasil naratif dari permintaan berstatus Diproses. Penerbitan menyelesaikan permintaan dan menyimpan isi, petugas, serta waktu dalam satu transaksi. Staf klinis yang berwenang membacanya di ruang kerja kunjungan dengan audit akses. Hasil tetap tersedia setelah kunjungan ditutup. Permintaan lama yang selesai tanpa hasil ditandai Hasil belum tercatat. Petugas penunjang dapat menerbitkan amendemen hasil lengkap dengan alasan dari Riwayat hasil. Hasil berlaku tampil terlebih dahulu, sementara versi awal dan amendemen terdahulu tetap tersimpan. Katalog diimpor dari CSV UTF-8 dengan kolom kode dan nama melalui perintah impor-pemeriksaan, secara terpisah untuk laboratorium dan radiologi. Integrasi LIS/RIS dikembangkan terpisah.

### Resep dan antrean Farmasi

Dokter, dosen klinis, dan admin dapat mengirim satu item obat per pengiriman dari kunjungan yang sedang diperiksa. Nama dan kekuatan obat, aturan pakai, jumlah, serta satuan diisi manual. Pengiriman ulang dengan ID permintaan yang sama mempertahankan resep yang sudah tersimpan. Apoteker atau admin membuka antrean Farmasi dan mencatat status Menunggu, Disiapkan, lalu Diserahkan. Dokter berwenang dapat membatalkan resep saat masih menunggu. Ruang kerja kunjungan dan Antrean Pasien menampilkan progres, dengan rincian obat tersedia di ruang kerja klinis dan Farmasi sesuai peran. Bila pembatasan unit aktif, apoteker mendapat akses berdasarkan unit pengirim. Penyelesaian resep dapat dilakukan setelah kunjungan selesai. Katalog obat, telaah klinis terstruktur, dan pengelolaan stok merupakan tahap tersendiri.

Pada CPPT kunjungan yang diperiksa, baris obat di bagian P membuka tray resep. Pengenalan lokal menerima penanda R/, Obat:, atau Resep:, serta pola nama obat dengan kekuatan dan aturan frekuensi yang jelas. Pemisah `|` dapat membagi nama dan kekuatan, aturan pakai, serta jumlah dan satuan. Nilai yang belum ditulis tetap kosong. Untuk beberapa baris, dokter dapat meninjau dan mengubah setiap item, lalu mengirim seluruh daftar dalam satu transaksi. Jika satu item tidak lengkap, daftar tetap di sidebar untuk dilengkapi. Pengiriman ke Farmasi berlangsung tanpa memuat ulang atau mengubah draf SOAP.

### Katalog obat

Formulir resep manual dan sidebar SOAP menawarkan nama obat dari katalog lokal saat dokter mengetik nama atau kode. Memilih kandidat mengisi nama dan kekuatan sesuai katalog. Aturan pakai, jumlah, dan satuan tetap berasal dari isian dokter. Resep menyimpan nama yang dikonfirmasi, sehingga pemutakhiran katalog tidak mengubah teks pada resep terdahulu.

Impor CSV UTF-8 dari daftar resmi milik faskes dengan kolom `kode,nama`. Cantumkan kekuatan dan bentuk dalam kolom `nama` bila diperlukan untuk membedakan produk. Jalankan `uv run python -m app.cli impor-obat katalog-obat.csv`. Kode menjadi kunci pembaruan saat impor ulang.


### Telaah resep

Apoteker atau admin menelaah resep yang menunggu dalam cakupan unitnya. Keputusan setuju membuka aksi persiapan. Keputusan tahan memerlukan alasan dan tampil di ruang kerja pasien untuk ditindaklanjuti; Antrean Pasien menampilkan jumlah resep tertahan. Telaah berikutnya menambah riwayat keputusan, petugas, catatan, dan waktu. Resep yang sudah disiapkan sebelum fitur ini tetap dapat diserahkan.


### Stok Farmasi

Apoteker atau admin mencatat penerimaan obat per unit penyimpanan dengan kode katalog, jumlah, satuan, dan referensi penerimaan. Saldo dan riwayat mutasi dapat dibuka dari menu Stok obat. Saat resep diserahkan, petugas memilih stok dengan nama obat dan satuan yang sesuai. SIMRZ mengurangi saldo, menyimpan mutasi, dan mencatat penyerahan secara atomik. Stok harus tersedia dalam cakupan unit dan cukup untuk jumlah yang diresepkan. Resep dengan nama bebas yang belum sesuai katalog memerlukan pencocokan nama sebelum dapat diserahkan melalui stok. Tahap awal mencatat penerimaan dan penyerahan dalam satu satuan per obat per unit. Setiap penerimaan baru mencatat nomor batch dan tanggal kedaluwarsa. Saat penyerahan, pilihan diurutkan menurut tanggal kedaluwarsa terdekat dan mencakup batch yang masih berlaku. Jika satu batch kurang, SIMRZ membagi jumlah dalam satu unit penyimpanan, dengan kedaluwarsa terdekat didahulukan. Mutasi menyimpan batch yang digunakan. Saldo lama tanpa batch tetap tercatat dan ditandai terpisah sampai ditelusuri, tetapi belum bisa dipilih untuk penyerahan. Apoteker meninjau pembagian sebelum mencatat penyerahan. Jika pembagian berubah, SIMRZ meminta peninjauan ulang. Mutasi tiap batch dan status disimpan bersama. Stok opname per batch mencatat hasil hitung fisik dan referensi, termasuk hitungan tanpa selisih. Total stok, saldo batch, dan mutasi diperbarui dalam satu transaksi. Jika ada mutasi batch setelah formulir dibuka, hasil hitung perlu dikonfirmasi ulang di formulir terbaru. Apoteker dapat mencatat retur penuh atau parsial dari mutasi penyerahan batch. Jumlah kumulatif dibatasi jumlah penyerahan batch itu. Riwayat retur mencatat jumlah, alasan, waktu, dan petugas. Retur disimpan terpisah dari saldo siap serah dan jumlahnya tampil pada resep di ruang kerja klinis.

Dalam bagian P pada SOAP, penanda Lab: atau Radiologi: memunculkan kandidat nama dari katalog layanan di editor. Parameter yang dipilih tersimpan sebagai tag pada draf SOAP. Penambahan tag membuka sidebar penunjang dengan keterangan dan informasi klinis terpisah per layanan. Dokter mengonfirmasi pengiriman seluruh parameter dari sidebar. Permintaan tersimpan sekaligus, dan draf SOAP tetap terbuka. Penerima melihat keterangan dan informasi klinis pada antrean layanannya.


### Admisi rawat inap

Admin menambahkan bangsal dan tempat tidur dari modul Rawat Inap. Bangsal menggunakan unit layanan bertipe rawat inap dan ikut dalam cakupan akses petugas. Loket atau admin membuat admisi dengan nomor RM pasien dan tempat tidur tersedia. Kunjungan rawat inap memiliki riwayat sendiri di ruang kerja pasien dan tampil di Antrean Pasien dengan posisi bangsal. Filter Rawat Jalan hanya menampilkan kunjungan rawat jalan. PostgreSQL dan SQLite membatasi satu admisi aktif per pasien serta satu pasien aktif per tempat tidur. Penyelesaian oleh staf klinis atau admin mencatat waktu keluar dan mengosongkan tempat tidur dalam satu transaksi. Pada admisi aktif, staf klinis atau admin dapat memindahkan pasien ke tempat tidur kosong dalam lokasi fasilitas yang sama. Cakupan petugas diperiksa pada bangsal asal dan tujuan. SIMRZ mencatat asal, tujuan, petugas, waktu, dan alasan, lalu memperbarui posisi Antrean Pasien tanpa membuat kunjungan baru. Durasi di posisi dihitung ulang dari perpindahan terakhir. Ruang kerja admisi mendukung CPPT, tanda vital, diagnosis, resep, serta permintaan laboratorium dan radiologi jika layanan di lokasi aktif. Pesanan terkait kunjungan rawat inap dan tetap terpantau melalui filter Pekerjaan aktif setelah admisi selesai. Pesanan baru memerlukan admisi yang sedang diperiksa. Perpindahan lintas lokasi dan penugasan pendidikan berbasis bangsal dikembangkan terpisah.
