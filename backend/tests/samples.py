"""Synthetic regulation texts and listing-page fixtures shared by the test suite.

The regulations are invented (numbers chosen so they cannot be confused with real
instruments) but follow Indonesian drafting conventions (UU 12/2011, Lampiran II) so
that the structural parsers see realistic input.
"""

# ---------------------------------------------------------------------------------------
# Regulation bodies
# ---------------------------------------------------------------------------------------

POJK_TEXT = """SALINAN
PERATURAN OTORITAS JASA KEUANGAN REPUBLIK INDONESIA
NOMOR 30 TAHUN 2026
TENTANG
PENERAPAN MANAJEMEN RISIKO TEKNOLOGI INFORMASI BAGI BANK UMUM
DENGAN RAHMAT TUHAN YANG MAHA ESA
DEWAN KOMISIONER OTORITAS JASA KEUANGAN,
Menimbang : a. bahwa penggunaan teknologi informasi oleh bank perlu dikelola dengan baik;
b. bahwa berdasarkan pertimbangan tersebut perlu menetapkan Peraturan Otoritas Jasa Keuangan;
Mengingat : Undang-Undang Nomor 21 Tahun 2011 tentang Otoritas Jasa Keuangan;
MEMUTUSKAN:
Menetapkan : PERATURAN OTORITAS JASA KEUANGAN TENTANG PENERAPAN MANAJEMEN RISIKO TEKNOLOGI INFORMASI BAGI BANK UMUM.
BAB I
KETENTUAN UMUM
Pasal 1
Dalam Peraturan Otoritas Jasa Keuangan ini yang dimaksud dengan:
1. Bank adalah bank umum sebagaimana dimaksud dalam undang-undang mengenai perbankan.
2. Teknologi Informasi adalah suatu teknik untuk mengumpulkan, menyiapkan, menyimpan, memproses, dan mengumumkan informasi.
BAB II
PENERAPAN MANAJEMEN RISIKO
Bagian Kesatu
Umum
Pasal 2
(1) Bank wajib menerapkan manajemen risiko secara efektif dalam penggunaan teknologi informasi.
(2) Penerapan manajemen risiko sebagaimana dimaksud pada ayat (1) paling sedikit mencakup:
a. pengawasan aktif direksi dan dewan komisaris;
b. kecukupan kebijakan dan prosedur penggunaan teknologi informasi; dan
c. sistem pengendalian intern atas penggunaan teknologi informasi.
Bagian Kedua
Pelaporan
Pasal 3
Bank wajib menyampaikan laporan penggunaan teknologi informasi kepada Otoritas Jasa Keuangan paling lambat tanggal 15 bulan berikutnya setelah akhir periode pelaporan.
BAB III
KETENTUAN PENUTUP
Pasal 4
Pada saat Peraturan Otoritas Jasa Keuangan ini mulai berlaku, Peraturan Otoritas Jasa Keuangan Nomor 38/POJK.03/2016 tentang Penerapan Manajemen Risiko dalam Penggunaan Teknologi Informasi oleh Bank Umum, dicabut dan dinyatakan tidak berlaku.
Pasal 5
Peraturan Otoritas Jasa Keuangan ini mulai berlaku pada tanggal diundangkan.
Ditetapkan di Jakarta
pada tanggal 10 Maret 2026
KETUA DEWAN KOMISIONER OTORITAS JASA KEUANGAN,
Diundangkan di Jakarta
pada tanggal 12 Maret 2026
PENJELASAN
ATAS
PERATURAN OTORITAS JASA KEUANGAN REPUBLIK INDONESIA
NOMOR 30 TAHUN 2026
Pasal 1
Cukup jelas.
Pasal 2
Ayat (1)
Yang dimaksud dengan efektif adalah penerapan yang disesuaikan dengan tujuan, kebijakan usaha, ukuran, dan kompleksitas usaha Bank.
Ayat (2)
Cukup jelas.
Pasal 3
Cukup jelas.
"""


def pojk_html() -> bytes:
    """The POJK above rendered as an HTML fragment, as DJP/OJK pages embed it."""
    paragraphs = "".join(f"<p>{line}</p>" for line in POJK_TEXT.strip().split("\n"))
    return f'<div class="field--name-body"><div>{paragraphs}</div><span></span></div>'.encode()


PMK_TEXT = """PERATURAN MENTERI KEUANGAN REPUBLIK INDONESIA
NOMOR 77 TAHUN 2026
TENTANG
PAJAK PERTAMBAHAN NILAI ATAS PEMANFAATAN JASA DIGITAL DARI LUAR DAERAH PABEAN
DENGAN RAHMAT TUHAN YANG MAHA ESA
MENTERI KEUANGAN REPUBLIK INDONESIA,
Menimbang : a. bahwa perlu mengatur pemungutan pajak pertambahan nilai atas jasa digital;
MEMUTUSKAN:
Menetapkan : PERATURAN MENTERI KEUANGAN TENTANG PAJAK PERTAMBAHAN NILAI ATAS PEMANFAATAN JASA DIGITAL.
Pasal 1
Pelaku usaha perdagangan melalui sistem elektronik luar negeri wajib memungut pajak pertambahan nilai atas penyerahan jasa digital kepada konsumen di dalam daerah pabean.
Pasal 2
(1) Pajak pertambahan nilai yang dipungut sebesar 12% (dua belas persen) dari nilai lain.
(2) Pemungut wajib menyetorkan pajak pertambahan nilai paling lambat akhir bulan berikutnya.
Pasal 3
Peraturan Menteri ini mulai berlaku pada tanggal diundangkan.
Ditetapkan di Jakarta
pada tanggal 5 Januari 2026
Diundangkan di Jakarta
pada tanggal 6 Januari 2026
"""

AMENDMENT_TEXT = """PERATURAN ANGGOTA DEWAN GUBERNUR
NOMOR 5 TAHUN 2026
TENTANG
PERUBAHAN ATAS PERATURAN ANGGOTA DEWAN GUBERNUR NOMOR 21 TAHUN 2025 TENTANG TRANSAKSI SWAP LINDUNG NILAI
DENGAN RAHMAT TUHAN YANG MAHA ESA
Menimbang : a. bahwa perlu dilakukan penyesuaian;
Pasal I
Beberapa ketentuan dalam Peraturan Anggota Dewan Gubernur Nomor 21 Tahun 2025 tentang Transaksi Swap Lindung Nilai diubah sebagai berikut:
1. Ketentuan Pasal 5 diubah sehingga berbunyi sebagai berikut:
Pasal 5
(1) Bank wajib melaporkan transaksi swap lindung nilai kepada Bank Indonesia secara harian melalui sistem pelaporan yang ditetapkan.
(2) Laporan sebagaimana dimaksud pada ayat (1) disampaikan paling lambat pukul 16.00 WIB.
2. Di antara Pasal 134 dan Pasal 135 disisipkan 1 (satu) pasal, yakni Pasal 134A sehingga berbunyi sebagai berikut:
Pasal 134A
Bank yang tidak memenuhi kewajiban sebagaimana dimaksud dalam Pasal 5 dikenai sanksi administratif berupa teguran tertulis dan kewajiban membayar.
Pasal II
Peraturan Anggota Dewan Gubernur ini mulai berlaku pada tanggal diundangkan.
Ditetapkan di Jakarta
pada tanggal 2 Februari 2026
"""

# A law and a later omnibus that restates one of its articles (the way UU HPP restates
# Pasal 17 of UU PPh), next to the same article number of another law and its own articles.
AMENDED_LAW_TEXT = """UNDANG-UNDANG REPUBLIK INDONESIA
NOMOR 90 TAHUN 2008
TENTANG
PAJAK KONTRIBUSI USAHA
DENGAN RAHMAT TUHAN YANG MAHA ESA
PRESIDEN REPUBLIK INDONESIA,
Menimbang : a. bahwa perlu mengatur pajak kontribusi usaha;
MEMUTUSKAN:
Menetapkan : UNDANG-UNDANG TENTANG PAJAK KONTRIBUSI USAHA.
BAB I
KETENTUAN UMUM
Pasal 1
Pajak kontribusi usaha adalah pajak yang dikenakan atas laba kena pajak wajib pajak badan dalam negeri dan bentuk usaha tetap.
Pasal 2
Subjek pajak kontribusi usaha adalah wajib pajak badan dalam negeri dan bentuk usaha tetap yang menjalankan usaha di Indonesia.
BAB II
TARIF PAJAK KONTRIBUSI USAHA
Pasal 3
(1) Tarif pajak kontribusi usaha yang diterapkan atas laba kena pajak bagi wajib pajak badan dalam negeri dan bentuk usaha tetap adalah sebesar 28% (dua puluh delapan persen).
(2) Tarif sebagaimana dimaksud pada ayat (1) diturunkan menjadi 25% (dua puluh lima persen) yang mulai berlaku sejak tahun pajak 2010.
(3) Wajib pajak badan dalam negeri yang berbentuk perseroan terbuka dengan saham yang diperdagangkan di bursa efek dapat memperoleh tarif 5% (lima persen) lebih rendah.
BAB III
KETENTUAN PENUTUP
Pasal 4
Undang-Undang ini mulai berlaku pada tanggal 1 Januari 2009.
Disahkan di Jakarta
pada tanggal 23 September 2008
"""

AMENDING_LAW_TEXT = """UNDANG-UNDANG REPUBLIK INDONESIA
NOMOR 5 TAHUN 2021
TENTANG
HARMONISASI PAJAK CONTOH
DENGAN RAHMAT TUHAN YANG MAHA ESA
PRESIDEN REPUBLIK INDONESIA,
Menimbang : a. bahwa perlu menyelaraskan beberapa undang-undang perpajakan;
MEMUTUSKAN:
Menetapkan : UNDANG-UNDANG TENTANG HARMONISASI PAJAK CONTOH.
BAB I
KETENTUAN UMUM
Pasal 1
Undang-Undang ini menyelaraskan pajak kontribusi usaha dan bea dokumen.
BAB II
PAJAK KONTRIBUSI USAHA
Pasal 2
Beberapa ketentuan dalam Undang-Undang Nomor 90 Tahun 2008 tentang Pajak Kontribusi Usaha diubah sebagai berikut:
1. Ketentuan Pasal 3 diubah sehingga berbunyi sebagai berikut:
Pasal 3
(1) Tarif pajak kontribusi usaha yang diterapkan atas laba kena pajak bagi wajib pajak badan dalam negeri dan bentuk usaha tetap adalah sebesar 22% (dua puluh dua persen) yang mulai berlaku pada tahun pajak 2022.
(2) Tarif sebagaimana dimaksud pada ayat (1) dapat diubah dengan Peraturan Pemerintah.
(3) Wajib pajak badan dalam negeri yang berbentuk perseroan terbuka dengan saham yang diperdagangkan di bursa efek dapat memperoleh tarif 3% (tiga persen) lebih rendah.
BAB III
BEA DOKUMEN
Pasal 3
Beberapa ketentuan dalam Undang-Undang Nomor 91 Tahun 2009 tentang Bea Dokumen diubah sebagai berikut:
1. Ketentuan Pasal 3 diubah sehingga berbunyi sebagai berikut:
Pasal 3
(1) Bea dokumen dipungut atas setiap akta notaris dan surat perjanjian dengan nominal tetap Rp10.000,00 (sepuluh ribu rupiah) per lembar.
(2) Bea dokumen terutang pada saat akta ditandatangani oleh para pihak.
BAB IV
KETENTUAN PENUTUP
Pasal 4
Undang-Undang ini mulai berlaku pada tanggal diundangkan.
Disahkan di Jakarta
pada tanggal 29 Oktober 2021
"""

KEP_TEXT = """KEPUTUSAN MENTERI KEUANGAN REPUBLIK INDONESIA
NOMOR 100/KMK.03/2026
TENTANG
PENETAPAN TARIF BUNGA
MENTERI KEUANGAN REPUBLIK INDONESIA,
Menimbang : a. bahwa perlu menetapkan tarif bunga;
MEMUTUSKAN:
Menetapkan : KEPUTUSAN MENTERI KEUANGAN TENTANG PENETAPAN TARIF BUNGA.
KESATU : Menetapkan tarif bunga sebagai dasar penghitungan sanksi administratif sebesar 0,59% per bulan untuk periode 1 Maret 2026 sampai dengan 31 Maret 2026.
KEDUA : Keputusan Menteri ini mulai berlaku pada tanggal ditetapkan dan berlaku untuk periode sebagaimana dimaksud dalam Diktum KESATU.
Ditetapkan di Jakarta
pada tanggal 27 Februari 2026
"""

# The closing clause quoted in the revocation-scope docstring of legal_metadata.
PARTIAL_REVOCATION_TEXT = (
    "Pada saat Peraturan Otoritas Jasa Keuangan ini mulai berlaku: "
    "a. Peraturan Otoritas Jasa Keuangan Nomor 5 Tahun 2020 tentang A dinyatakan tetap berlaku "
    "sepanjang tidak bertentangan dengan ketentuan dalam Peraturan Otoritas Jasa Keuangan ini; "
    "b. Peraturan Otoritas Jasa Keuangan Nomor 20 Tahun 2023 tentang B dinyatakan tidak berlaku "
    "bagi Lembaga Penjamin; dan "
    "c. Pasal 71 sampai dengan Pasal 75 Peraturan Otoritas Jasa Keuangan Nomor 11 Tahun 2025 "
    "tentang C, dicabut dan dinyatakan tidak berlaku."
)

# ---------------------------------------------------------------------------------------
# Listing pages modelled on the official sites
# ---------------------------------------------------------------------------------------

BI_LISTING_HTML = """
<html><body><div class="row">
  <div class="col-md-12 peraturan-item">
    <div class="card"><div class="card-body">
      <span class="badge badge-success">Berlaku</span>
      <i class="none" style="display:none">2</i>
      <i class="tahun" style="display:none">2026</i>
      <h5 class="card-title"><a href="/Web/DaftarPeraturan/Detail/1834">PADG Nomor 28 Tahun 2026</a></h5>
      <span class="h6">17 Agustus 2026</span>
      <p class="ringkasan">Peraturan Anggota Dewan Gubernur tentang Transaksi Swap Lindung Nilai</p>
    </div></div>
  </div>
  <div class="col-md-12 peraturan-item">
    <div class="card"><div class="card-body">
      <span class="badge badge-danger">Tidak Berlaku</span>
      <i class="none" style="display:none">1</i>
      <i class="tahun" style="display:none">2020</i>
      <h5 class="card-title"><a href="/Web/DaftarPeraturan/Detail/977">PBI Nomor 22/23/PBI/2020</a></h5>
      <span class="h6">29/12/2020</span>
      <p class="ringkasan">Sistem Pembayaran</p>
    </div></div>
  </div>
  <div class="col-md-12 peraturan-item">
    <div class="card"><div class="card-body"><h5 class="card-title">No link here</h5></div></div>
  </div>
</div></body></html>
"""

OJK_LISTING_HTML = """
<html><body><form method="post" action="./Default.aspx" id="aspnetForm">
<input type="hidden" name="__VIEWSTATE" value="abc123" />
<input type="hidden" name="__EVENTVALIDATION" value="ev456" />
<input type="submit" name="ctl00$Search" value="Cari" />
<select name="ctl00$Sektor"><option value="">Semua</option><option value="2" selected="selected">Perbankan</option></select>
<table class="table"><tbody>
<tr>
  <td>11 Tahun 2027</td>
  <td>
    <a id="ctl00_PlaceHolderMain_ctl01_ListViewArticles_ctrl0_hlTitle"
       href="/id/regulasi/Pages/POJK-11-Tahun-2027-tentang-Pelindungan-Data-Pribadi.aspx">Pelindungan Data Pribadi di Sektor Jasa Keuangan</a>
    <div class="caption">Peraturan OJK &#8226; PPDP &#8226; 2027</div>
  </td>
</tr>
<tr>
  <td>23/SEOJK.06/2025</td>
  <td>
    <a id="ctl00_PlaceHolderMain_ctl01_ListViewArticles_ctrl1_hlTitle"
       href="/id/regulasi/Pages/SEOJK-23-2025.aspx">Tata Cara Pelaporan</a>
    <div class="caption">Surat Edaran OJK &#8226;  &#8226; 2025</div>
  </td>
</tr>
</tbody></table></form></body></html>
"""

OJK_DETAIL_HTML = """
<html><body><div class="content">
<table>
<tr><td>Sektor</td><td>:</td><td>Perbankan</td></tr>
<tr><td>SubSektor</td><td>:</td><td>Bank Umum</td></tr>
<tr><td>Jenis Regulasi</td><td>:</td><td>Peraturan OJK</td></tr>
<tr><td>Nomor Regulasi</td><td>:</td><td>11 Tahun 2027</td></tr>
<tr><td>Tanggal Berlaku</td><td>:</td><td>3/4/2027</td></tr>
</table>
<a href="/id/regulasi/Documents/Pages/x/FAQ%20POJK%2011%202027.pdf">FAQ</a>
<a href="/id/regulasi/Documents/Pages/x/Lampiran%20POJK%2011%202027.pdf">Lampiran</a>
<a href="/id/regulasi/Documents/Pages/x/POJK%2011%20Tahun%202027.pdf">POJK</a>
<a href="/id/regulasi/Documents/Pages/x/POJK%2011%20Tahun%202027.pdf">duplicate</a>
<a href="https://example.com/other.pdf">outside regulasi</a>
</div></body></html>
"""

DJP_LISTING_HTML = """
<html><body><div class="view-content">
<div class="peraturan-content views-row">
  <div class="views-field views-field-field-nomor-dokumen"><span class="field-content">
    <a href="/index.php/id/peraturan/per-11pj2025">PER-11/PJ/2025</a></span></div>
  <div class="views-field views-field-title"><span class="field-content">KETENTUAN PELAPORAN DALAM RANGKA PELAKSANAAN CORETAX</span></div>
  <div class="views-field views-field-field-jenis-dokumen"><div class="field-content">Peraturan Dirjen Pajak</div></div>
  <div class="views-field views-field-field-tanggal-peraturan"><div class="field-content"><time datetime="2025-05-22T12:00:00Z">22 Mei 2025</time></div></div>
  <div class="views-field views-field-field-status-peraturan"><div class="field-content">Aktif</div></div>
</div>
<div class="peraturan-content views-row">
  <div class="views-field views-field-field-nomor-dokumen"><span class="field-content">
    <a href="/id/peraturan/pmk-168pmk0102023">168/PMK.010/2023</a></span></div>
  <div class="views-field views-field-title"><span class="field-content">PETUNJUK PELAKSANAAN PEMOTONGAN PAJAK ATAS PENGHASILAN SEHUBUNGAN DENGAN PEKERJAAN</span></div>
  <div class="views-field views-field-field-jenis-dokumen"><div class="field-content">Peraturan Menteri Keuangan</div></div>
  <div class="views-field views-field-field-tanggal-peraturan"><div class="field-content"><time datetime="2023-12-27T12:00:00Z">27 Desember 2023</time></div></div>
  <div class="views-field views-field-field-status-peraturan"><div class="field-content">Dicabut</div></div>
</div>
</div></body></html>
"""

DJP_DETAIL_HTML_BODY_ONLY = """
<html><body><div id="block-porto-content">
<div class="field--name-field-kategori-peraturan"><div class="field__item">PPh - Pasal 21</div><div class="field__item">KUP</div></div>
<div class="field--name-field-status-peraturan"><div class="field__item">Aktif</div></div>
<div class="field--name-field-lampiran-peraturan"><a href="/sites/default/files/Lampiran%20PER-11.pdf">Lampiran</a></div>
<div class="field--name-field-body-dalam-html"><p>""" + ("Pasal 1 Ketentuan umum pelaporan pajak. " * 12) + """</p></div>
</div></body></html>
"""

SIKEPO_GRID_HTML = """
<table id="gridView_DXMainTable"><tbody>
<tr id="gridView_DXDataRow0" class="dxgvDataRow">
  <td>POJK</td><td>11/POJK.03/2016</td><td>29/01/2016</td>
  <td>Kewajiban Penyediaan Modal Minimum Bank Umum</td>
  <td><a href="/SIKEPO/DatabasePeraturan/PeraturanUtuh/5b1c2d3e-aaaa-bbbb-cccc-000000000001">Unduh</a></td>
</tr>
<tr id="gridView_DXDataRow1" class="dxgvDataRow">
  <td>SEOJK</td><td>23/SEOJK.06/2025</td><td>01/12/2025</td>
  <td>Tata Cara Pelaporan</td>
  <td><a href="/SIKEPO/DatabasePeraturan/PeraturanUtuh/5b1c2d3e-aaaa-bbbb-cccc-000000000002/">Unduh</a></td>
</tr>
<tr id="gridView_DXDataRow2" class="dxgvDataRow">
  <td>PBI</td><td>too</td><td>few</td><td>cells</td>
</tr>
<tr id="gridView_DXDataRow3" class="dxgvDataRow">
  <td>PBI</td><td>1/2/PBI/2010</td><td>01/01/2010</td><td>No link</td><td>-</td>
</tr>
</tbody></table>
"""

SIKEPO_DATABASE_PAGE = """
<script>
var dxo = new MVCxClientGridView('gridView');
window['gridView'] = dxo;
dxo.stateObject = ({'keys':[],'pageIndex':0,'selection':''});
</script>
"""
