# Guide Pindah Aplikasi ke Komputer/Server Windows

Dokumen ini untuk memindahkan crawler Putusan MA ke komputer lain, terutama Windows Server, agar bisa scraping, download PDF, dan membuka dashboard lokal.

## 1. Yang Perlu Disiapkan

Install di Windows:

- Git for Windows
- Python 3.10 atau 3.11
- Node.js 20 LTS atau lebih baru
- Brave Browser atau Google Chrome
- Visual Studio Build Tools jika instalasi Python package gagal compile

Opsional untuk mode production:

- Docker Desktop
- NSSM atau Windows Task Scheduler untuk jalan 24 jam

## 2. Copy Project

Repo GitHub public milik Anda:

```text
https://github.com/iwaaaan/putusan-ma-crawler
```

Pilihan A, clone dari GitHub:

```powershell
cd C:\apps
git clone https://github.com/iwaaaan/putusan-ma-crawler.git
cd C:\apps\putusan-ma-crawler
```

Repo asli `https://github.com/diosamuel/putusan-ma-crawler` hanya dipakai sebagai acuan upstream jika suatu saat ingin membandingkan perubahan.

Pilihan B, copy folder project dari komputer lama:

```text
Copy folder putusan-ma-crawler ke C:\apps\putusan-ma-crawler
```

Jika ingin membawa hasil scraping lama, copy juga folder:

```text
result\
```

Folder penting:

```text
config\pa_filter.json       filter PA/MS, bidang, amar
crawl_populate.json         daftar source URL
result\                     output dataset, CSV, log, PDF
dashboard\                  dashboard lokal
api\                        pipeline scraping dan PDF
```

## 3. Setup Python

Buka PowerShell di folder project:

```powershell
cd C:\apps\putusan-ma-crawler
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Jika `py -3.11` tidak ada, cek versi Python:

```powershell
py --list
python --version
```

## 4. Setup Environment

Buat file `.env`:

```powershell
copy .env.example .env
```

Untuk mode awal, `.env` boleh dibiarkan default.

Jika nanti memakai Gemini:

```env
GEMINI_API_KEY=isi_api_key
GEMINI_MODEL=gemini-1.5-flash-latest
```

## 5. Jalankan Dashboard

```powershell
.\.venv\Scripts\Activate.ps1
python -m dashboard.app --host 0.0.0.0 --port 8010
```

Buka dari server:

```text
http://127.0.0.1:8010
```

Buka dari komputer lain di jaringan yang sama:

```text
http://IP_SERVER_WINDOWS:8010
```

Pastikan Windows Firewall mengizinkan port `8010` jika dashboard dibuka dari komputer lain.

## 6. Buka Browser CDP untuk Cloudflare

Crawler memakai sesi browser agar bisa melewati halaman challenge MA jika muncul.

Brave:

```powershell
& "C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe" `
  --remote-debugging-port=9223 `
  --user-data-dir=C:\temp\putusan-ma-brave-profile `
  --new-window https://putusan3.mahkamahagung.go.id/direktori.html
```

Chrome:

```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" `
  --remote-debugging-port=9223 `
  --user-data-dir=C:\temp\putusan-ma-chrome-profile `
  --new-window https://putusan3.mahkamahagung.go.id/direktori.html
```

Jika muncul challenge Cloudflare, klik manual sampai halaman Direktori Putusan terbuka normal.

Cek CDP:

```powershell
curl http://127.0.0.1:9223/json/version
```

Jika keluar JSON, CDP siap dipakai.

## 7. Jalankan Scraping Metadata

Batch kecil dulu:

```powershell
python -m api.pa_pipeline `
  --source-strategy round-robin `
  --max-sources 50 `
  --max-pages 1 `
  --limit 150 `
  --fetch-timeout 20 `
  --delay 1 `
  --no-clickhouse `
  --resume `
  --cdp-endpoint http://127.0.0.1:9223 `
  --output-dir result\pa_pipeline_roundrobin_test
```

Output utama:

```text
result\pa_pipeline_roundrobin_test\pa_list_putusan.jsonl
result\pa_pipeline_roundrobin_test\pa_informasi_putusan.jsonl
result\pa_pipeline_roundrobin_test\pa_filtered_putusan.jsonl
result\pa_pipeline_roundrobin_test\pa_filtered_putusan.csv
result\pa_pipeline_roundrobin_test\pa_errors.jsonl
```

## 8. Download PDF

Jalankan setelah hasil filter bertambah:

```powershell
python -m api.pa_pdf_download `
  --input result\pa_pipeline_roundrobin_test\pa_filtered_putusan.jsonl `
  --output-dir result\pa_pipeline_roundrobin_test `
  --pdf-dir result\pa_pipeline_roundrobin_test\pdfs `
  --limit 100 `
  --delay 1 `
  --resume `
  --skip-seen-statuses downloaded,error `
  --cdp-endpoint http://127.0.0.1:9223
```

Catatan:

- `downloaded` berarti PDF berhasil.
- `error` berarti gagal, termasuk halaman yang tidak punya PDF.
- `--skip-seen-statuses downloaded,error` membuat batch berikutnya melewati PDF sukses dan error lama.

PDF tersimpan di:

```text
result\pa_pipeline_roundrobin_test\pdfs\
```

## 9. Ekstraksi Teks PDF

Tanpa Gemini:

```powershell
python -m api.pa_pdf_extract `
  --dataset-dir result\pa_pipeline_roundrobin_test `
  --limit 100 `
  --resume
```

Dengan Gemini:

```powershell
python -m api.pa_pdf_extract `
  --dataset-dir result\pa_pipeline_roundrobin_test `
  --limit 100 `
  --resume `
  --use-gemini
```

## 10. Cara Jalan 24 Jam di Windows

Rekomendasi awal: pakai Windows Task Scheduler untuk menjalankan batch berulang.

Buat file:

```text
C:\apps\putusan-ma-crawler\run_pipeline_once.ps1
```

Isi:

```powershell
Set-Location C:\apps\putusan-ma-crawler
.\.venv\Scripts\Activate.ps1

python -m api.pa_pipeline `
  --source-strategy round-robin `
  --max-sources 100 `
  --max-pages 1 `
  --limit 300 `
  --fetch-timeout 20 `
  --delay 1 `
  --no-clickhouse `
  --resume `
  --cdp-endpoint http://127.0.0.1:9223 `
  --output-dir result\pa_pipeline_roundrobin_test

python -m api.pa_pdf_download `
  --input result\pa_pipeline_roundrobin_test\pa_filtered_putusan.jsonl `
  --output-dir result\pa_pipeline_roundrobin_test `
  --pdf-dir result\pa_pipeline_roundrobin_test\pdfs `
  --limit 300 `
  --delay 1 `
  --resume `
  --skip-seen-statuses downloaded,error `
  --cdp-endpoint http://127.0.0.1:9223
```

Di Task Scheduler:

```text
Action: Start a program
Program: powershell.exe
Arguments: -ExecutionPolicy Bypass -File C:\apps\putusan-ma-crawler\run_pipeline_once.ps1
Start in: C:\apps\putusan-ma-crawler
Trigger: repeat every 30 minutes atau 1 hour
```

Jangan lupa:

- Brave/Chrome CDP harus tetap hidup.
- Windows sleep harus dimatikan.
- Disk harus cukup untuk PDF.
- Dashboard bisa dibiarkan hidup di port `8010`.

## 11. Estimasi 24 Jam

Berdasarkan test lokal:

```text
58 filtered
29 PDF sukses
29 PDF error/tidak ada PDF
```

Estimasi awal di Windows Server:

```text
500-1.500 PDF/hari   jika banyak timeout/Cloudflare
1.500-3.000 PDF/hari kondisi normal
3.000-6.000 PDF/hari jika koneksi dan sesi browser stabil
```

Angka paling aman untuk target awal:

```text
2.000 PDF per 24 jam
```

## 12. Troubleshooting

CDP mati:

```powershell
curl http://127.0.0.1:9223/json/version
```

Jika gagal, buka ulang Brave/Chrome dengan `--remote-debugging-port=9223`.

Dashboard tidak bisa dibuka dari komputer lain:

- Jalankan dashboard dengan `--host 0.0.0.0`.
- Buka port `8010` di Windows Firewall.

Scraping banyak timeout:

- Gunakan `--fetch-timeout 20`.
- Pakai batch kecil: `--max-sources 50` atau `100`.
- Jalankan ulang dengan `--resume`.

PDF banyak error:

- Normal jika detail putusan tidak punya link PDF.
- Gunakan `--skip-seen-statuses downloaded,error` agar error lama tidak dicoba terus.
