"""Pilihan biodata keluarga F-1.01, lampiran Permendagri 6 Tahun 2026."""

PEKERJAAN = (
    "Belum/Tidak Bekerja", "Mengurus Rumah Tangga", "Pelajar/Mahasiswa", "Pensiunan",
    "Aparatur Sipil Negara (ASN)", "Tentara Nasional Indonesia (TNI)", "Kepolisian RI (POLRI)",
    "Perdagangan", "Petani/Pekebun", "Peternak", "Nelayan/Perikanan", "Industri", "Konstruksi",
    "Transportasi", "Karyawan Swasta", "Karyawan BUMN", "Karyawan BUMD", "Karyawan Honorer",
    "Buruh Harian Lepas", "Buruh Tani/Perkebunan", "Buruh Nelayan/Perikanan", "Buruh Peternakan",
    "Pembantu Rumah Tangga", "Tukang Cukur", "Tukang Listrik", "Tukang Batu", "Tukang Kayu",
    "Tukang Sol Sepatu", "Tukang Las/Pandai Besi", "Tukang Jahit", "Tukang Gigi", "Penata Rias",
    "Penata Busana", "Penata Rambut", "Mekanik", "Seniman", "Tabib", "Paraji", "Perancang Busana",
    "Penerjemah", "Imam Masjid", "Pendeta", "Pastor", "Wartawan", "Ustadz/Mubaligh",
    "Juru Masak", "Promotor Acara", "Anggota DPR-RI", "Anggota DPD", "Anggota BPK", "Presiden",
    "Wakil Presiden", "Anggota Mahkamah Konstitusi", "Anggota Kabinet/Kementerian",
    "Duta Besar/Kepala Perwakilan", "Gubernur", "Wakil Gubernur", "Bupati", "Wakil Bupati",
    "Wali Kota", "Wakil Wali Kota", "Anggota DPRD Provinsi", "Anggota DPRD Kab/Kota", "Dosen",
    "Guru", "Pilot", "Pengacara", "Notaris", "Arsitek", "Akuntan", "Konsultan", "Dokter",
    "Bidan", "Perawat", "Apoteker", "Psikiater/Psikolog", "Penyiar Televisi", "Penyiar Radio",
    "Pelaut", "Peneliti", "Sopir", "Pialang", "Paranormal", "Pedagang", "Perangkat Desa",
    "Kepala Desa", "Biarawati", "Wiraswasta", "Anggota Lembaga Tinggi Lainnya", "Artis", "Atlet",
    "Chef", "Manajer", "Tenaga Tata Usaha", "Operator", "Pekerja Pengolahan, Kerajinan",
    "Teknisi", "Asisten Ahli", "Lainnya", "Gembala", "Uskup", "Biarawan", "Pandita",
    "Pinandita", "Bhikkhu", "Xueshi", "Wenshi", "Jiaosheng",
)

PILIHAN = {
    "agama": ("Islam", "Kristen", "Katolik", "Hindu", "Buddha", "Konghucu",
              "Kepercayaan terhadap Tuhan Yang Maha Esa", "Lainnya (khusus WNA)"),
    "pekerjaan": PEKERJAAN,
    "pendidikan": ("Tidak/Belum Sekolah", "PAUD/TK", "SD/Sederajat", "SLTP/SMP/Sederajat",
                   "SLTA/SMA/Sederajat", "Diploma I/II", "Akademi/Diploma III/Sarjana Muda",
                   "Diploma IV", "Strata I", "Strata II", "Strata III", "Lainnya"),
    "status_perkawinan": ("Belum Kawin", "Kawin Tercatat", "Kawin Belum Tercatat",
                          "Cerai Hidup Tercatat", "Cerai Hidup Belum Tercatat", "Cerai Mati"),
}
