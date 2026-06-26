# Putusan Mahkamah Agung Crawler

Crawler dan pipeline lokal untuk mengambil metadata putusan dari Direktori Putusan Mahkamah Agung, dengan fokus tambahan pada putusan **Pengadilan Agama/Mahkamah Syar'iyah** yang berkaitan dengan perkara perdata Islam.

Project ini berisi:

- Scrapy crawler untuk direktori putusan.
- Pipeline metadata Pengadilan Agama yang bisa dijalankan lokal.
- Filter bidang perkara dan amar putusan.
- Output JSONL/CSV untuk review.
- Dashboard lokal untuk memantau progress dan hasil filter.
- Airflow DAG untuk orkestrasi manual.
- Integrasi ClickHouse dan MinIO untuk mode stack penuh.

## Scope Pipeline Pengadilan Agama

Konfigurasi filter ada di:

```text
config/pa_filter.json
```

Target default:

- Pengadilan Agama (`/pengadilan/pa-`)
- Mahkamah Syar'iyah (`/pengadilan/ms-`)
- Bidang: perkawinan, waris, wasiat, hibah, wakaf, zakat, infaq, shadaqah, ekonomi syariah
- Amar: tolak, tidak dapat diterima, kabul, gugur, membatalkan

Output utama:

- `result/pa_pipeline/pa_list_putusan.jsonl`
- `result/pa_pipeline/pa_informasi_putusan.jsonl`
- `result/pa_pipeline/pa_filtered_putusan.jsonl`
- `result/pa_pipeline/pa_filtered_putusan.csv`
- `result/pa_pipeline/pa_run_summary.jsonl`
- `result/pa_pipeline/pa_errors.jsonl`

## Arsitektur

```text
crawl_populate.json
        |
        v
api.pa_pipeline
        |
        +-- fetch list/detail page
        +-- parse metadata putusan
        +-- filter PA/MS + bidang + amar
        |
        +--> result/*.jsonl
        +--> result/pa_filtered_putusan.csv
        +--> ClickHouse, opsional
        |
        v
dashboard.app
```

Stack pendukung:

- **Scrapy**: crawler direktori dan detail putusan.
- **BeautifulSoup/Requests**: pipeline lokal PA.
- **Chrome/Brave CDP**: opsi fetch HTML melalui browser yang sudah melewati challenge manual.
- **ClickHouse**: penyimpanan metadata terstruktur, opsional.
- **MinIO**: penyimpanan PDF, opsional.
- **Airflow**: orkestrasi DAG manual, opsional.
- **Dashboard lokal**: review hasil, progress, config, dan error.

## Prasyarat

Minimal untuk mode lokal:

- Python 3.9+ disarankan.
- Node.js 18+ untuk mode `--cdp-endpoint`.
- Brave atau Chrome jika situs MA menampilkan Cloudflare challenge.

Opsional untuk stack penuh:

- Docker dan Docker Compose.
- ClickHouse.
- MinIO.
- Airflow.

## Instalasi Lokal

Clone repo:

```bash
git clone https://github.com/iwaaaan/putusan-ma-crawler.git
cd putusan-ma-crawler
```

Repo public aktif untuk pekerjaan ini:

```text
https://github.com/iwaaaan/putusan-ma-crawler
```

Buat virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install dependency:

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

Siapkan environment:

```bash
cp .env.example .env
```

Isi `.env` hanya jika diperlukan. Untuk quick start lokal tanpa ClickHouse/MinIO/Gemini, nilai default boleh dibiarkan.

Catatan host:

- Saat berjalan di Docker Compose, `CLICKHOUSE_HOST=clickhouse`.
- Saat menjalankan pipeline dari host macOS/Linux ke ClickHouse lokal, gunakan `CLICKHOUSE_HOST=localhost`.

## Quick Start: Pipeline PA Tanpa Database

Untuk memindahkan aplikasi ini ke komputer/server Windows, lihat:

```text
docs/windows-migration-guide.md
```

Cek source URL dari tree lokal tanpa request internet:

```bash
python3 -m api.pa_pipeline --list-sources --max-sources 10 --no-clickhouse
```

Jalankan sampel kecil:

```bash
python3 -m api.pa_pipeline \
  --max-sources 1 \
  --max-pages 1 \
  --limit 3 \
  --delay 0 \
  --no-clickhouse \
  --resume
```

Jika berhasil, lihat hasil di:

```text
result/pa_pipeline/
```

## Jika Terkena Cloudflare Challenge

Saat request Python mendapat `403 Forbidden` atau `Cf-Mitigated: challenge`, jangan membuat bypass otomatis. Gunakan browser lokal, selesaikan challenge secara manual, lalu biarkan pipeline mengambil HTML melalui sesi browser tersebut.

Buka Brave dengan remote debugging:

```bash
/Applications/Brave\ Browser.app/Contents/MacOS/Brave\ Browser \
  --remote-debugging-port=9223 \
  --user-data-dir=/private/tmp/putusan-ma-brave-profile \
  --new-window https://putusan3.mahkamahagung.go.id/direktori.html
```

Selesaikan challenge di browser jika muncul. Setelah halaman MA terbuka normal, jalankan:

```bash
python3 -m api.pa_pipeline \
  --source-strategy round-robin \
  --max-sources 20 \
  --max-pages 1 \
  --limit 50 \
  --delay 1 \
  --no-clickhouse \
  --resume \
  --cdp-endpoint http://127.0.0.1:9223
```

Catatan:

- Challenge tetap diselesaikan manusia di browser.
- Pipeline tidak mengotomasi CAPTCHA/challenge.
- Gunakan `--delay` dan `--limit` yang konservatif.
- Lihat detail kebijakan teknis di `docs/ma-cloudflare-403.md`.

## Dashboard Lokal

Jalankan dashboard:

```bash
python3 -m dashboard.app --port 8010
```

Buka:

```text
http://127.0.0.1:8010
```

Halaman dashboard:

- **Overview**: metrik dataset, distribusi amar, distribusi bidang, download CSV.
- **Progress**: target source URL, court coverage, checklist pekerjaan.
- **Hasil Filter**: tabel putusan yang lolos filter dan pencarian sederhana.
- **Config**: isi `config/pa_filter.json`, estimasi source URL, kategori teratas.
- **Runs & Error**: ringkasan run dan error terbaru dari `pa_errors.jsonl`.
- **Operasi**: command operasional untuk Brave/CDP dan batch pipeline.

Dashboard membaca semua folder di:

```text
result/
```

## Batch Review Yang Disarankan

Setelah quick start berhasil, jalankan batch lintas pengadilan:

```bash
python3 -m api.pa_pipeline \
  --source-strategy round-robin \
  --max-sources 50 \
  --max-pages 1 \
  --limit 150 \
  --delay 1 \
  --no-clickhouse \
  --resume \
  --cdp-endpoint http://127.0.0.1:9223
```

Parameter penting:

- `--source-strategy round-robin`: memilih sumber lebih merata lintas pengadilan.
- `--max-sources`: jumlah source URL dari `crawl_populate.json`.
- `--max-pages`: jumlah halaman list per source.
- `--limit`: batas detail putusan yang diproses.
- `--delay`: jeda antar detail request.
- `--resume`: melewati detail yang sudah ada di output folder.
- `--output-dir`: folder output custom.
- `--no-clickhouse`: hanya tulis JSONL/CSV, tanpa database.
- `--cdp-endpoint`: gunakan browser lokal yang sudah melewati challenge.

Contoh output folder custom:

```bash
python3 -m api.pa_pipeline \
  --source-strategy round-robin \
  --max-sources 12 \
  --max-pages 1 \
  --limit 30 \
  --fetch-timeout 20 \
  --delay 1 \
  --no-clickhouse \
  --resume \
  --cdp-endpoint http://127.0.0.1:9223 \
  --output-dir result/pa_pipeline_roundrobin_test
```

## Test Download PDF Dari Hasil Filter

Setelah CSV hasil filter cocok, jalankan downloader PDF hanya untuk putusan yang sudah lolos filter:

```bash
python3 -m api.pa_pdf_download \
  --input result/pa_pipeline_roundrobin_test/pa_filtered_putusan.jsonl \
  --output-dir result/pa_pipeline_roundrobin_test \
  --pdf-dir result/pa_pipeline_roundrobin_test/pdfs \
  --limit 2 \
  --delay 1 \
  --resume \
  --cdp-endpoint http://127.0.0.1:9223
```

Output:

- `result/pa_pipeline_roundrobin_test/pdfs/*.pdf`
- `result/pa_pipeline_roundrobin_test/pa_pdf_downloads.jsonl`
- `result/pa_pipeline_roundrobin_test/pa_pdf_downloads.csv`
- `result/pa_pipeline_roundrobin_test/pa_pdf_download_summary.jsonl`

Downloader akan membuka detail putusan, menemukan link PDF, men-download lewat sesi browser jika `--cdp-endpoint` diberikan, dan memvalidasi header file `%PDF`. Jika situs mengembalikan ZIP berisi PDF, downloader mengekstrak PDF pertama dan menyimpannya sebagai `.pdf`.

## Test Ekstraksi Isi PDF

Setelah PDF tersimpan, jalankan ekstraksi teks lokal terlebih dulu:

```bash
python3 -m api.pa_pdf_extract \
  --dataset-dir result/pa_pipeline_roundrobin_test \
  --limit 2 \
  --resume
```

Output:

- `result/pa_pipeline_roundrobin_test/extracts/*.txt`
- `result/pa_pipeline_roundrobin_test/pa_pdf_extracts.jsonl`
- `result/pa_pipeline_roundrobin_test/pa_pdf_extracts.csv`
- `result/pa_pipeline_roundrobin_test/pa_pdf_extract_summary.jsonl`

Jika `GEMINI_API_KEY` sudah diisi di `.env`, lanjutkan ekstraksi informasi terstruktur:

```bash
python3 -m api.pa_pdf_extract \
  --dataset-dir result/pa_pipeline_roundrobin_test \
  --limit 2 \
  --resume \
  --use-gemini
```

Mode tanpa `--use-gemini` hanya membaca teks dari PDF. Mode `--use-gemini` memakai teks itu untuk menghasilkan JSON terstruktur dengan model Gemini.

## Mode Dengan ClickHouse

Pastikan ClickHouse hidup dan `.env` berisi koneksi yang benar:

```env
CLICKHOUSE_HOST=localhost
CLICKHOUSE_HTTP_PORT=8123
CLICKHOUSE_USER=default
CLICKHOUSE_PASSWORD=default
```

Jalankan pipeline tanpa `--no-clickhouse`:

```bash
python3 -m api.pa_pipeline \
  --source-strategy round-robin \
  --max-sources 20 \
  --max-pages 1 \
  --limit 50 \
  --delay 1 \
  --resume
```

Tabel yang dibuat otomatis:

- `pa_list_putusan`
- `pa_informasi_putusan`
- `pa_filtered_putusan`

JSONL/CSV tetap ditulis ke `result/pa_pipeline/`.

## Docker Compose

Jalankan stack penuh:

```bash
docker compose up --build
```

Service default:

- Airflow: `http://localhost:8080`
- ClickHouse HTTP: `http://localhost:8123`
- MinIO API: `http://localhost:9090`
- MinIO Console: `http://localhost:9091`

Login default Airflow:

```text
username: admin
password: admin
```

Login default MinIO:

```text
username: minioadmin
password: minioadmin
```

Catatan keamanan: konfigurasi Docker saat ini untuk development lokal. Jangan gunakan credential default atau bucket public untuk production.

## Airflow

DAG penting:

- `pa_local_pipeline`: pipeline PA/MS metadata dan filter.
- `populate_tree`: membangun tree direktori.
- `latest_putusan`: crawler putusan terbaru.
- `bulk_crawl`: crawl massal.
- `url_to_pdf`: pipeline URL ke PDF.

`pa_local_pipeline` bersifat manual (`schedule=None`). Environment override:

```bash
PA_PIPELINE_LIMIT=50
PA_PIPELINE_MAX_SOURCES=5
PA_PIPELINE_MAX_PAGES=1
PA_PIPELINE_DELAY=1
PA_PIPELINE_SOURCE_STRATEGY=round-robin
PA_PIPELINE_RESUME=1
PUTUSAN_PROJECT_DIR=/app
PUTUSAN_CDP_ENDPOINT=http://127.0.0.1:9223
```

## Scrapy Manual

Masuk ke folder crawler:

```bash
cd crawler
```

Jalankan spider:

```bash
scrapy crawl crawl_populate
scrapy crawl scrape_list_putusan
scrapy crawl scrape_page
scrapy crawl recent
```

Mode Scrapy dipakai untuk crawler umum. Untuk scope Pengadilan Agama yang sudah difilter, gunakan `api.pa_pipeline`.

## Ekstraksi PDF dan Gemini

File terkait:

- `api/pa_pdf_download.py`
- `api/pa_pdf_extract.py`
- `extract/main.py`
- `extract/url_process.py`
- `extract/extractor.py`

Environment terkait:

```env
GEMINI_API_KEY=
GEMINI_MODEL=gemini-1.5-flash-latest
PDF_DOWNLOAD_FOLDER=downloaded_pdfs
OUTPUT_FILENAME_JSON=extract_result.json
```

Tahap PDF/Gemini sebaiknya dijalankan setelah metadata filter tervalidasi, agar tidak men-download PDF yang tidak masuk scope.

## Struktur Folder

```text
api/
  pa_pipeline.py          # pipeline PA/MS lokal
  cdp_fetch.mjs           # helper fetch via browser CDP
  crawl-scrape-all.py     # runner Scrapy sequential
  generate-tree.py        # helper tree

airflow/dags/
  pa_local_pipeline.py    # DAG PA/MS manual
  bulk_crawl.py
  latest_putusan.py
  populate_tree.py
  url_to_pdf.py

config/
  pa_filter.json          # scope bidang dan amar

crawler/
  demo/spiders/           # Scrapy spiders
  demo/utils/etl/db.py    # ClickHouse helpers

dashboard/
  app.py                  # dashboard lokal
  README.md

docs/
  pa-local-pipeline.md
  ma-cloudflare-403.md

extract/
  main.py
  extractor.py
  url_process.py

result/
  pa_pipeline*/           # output lokal, tidak dikomit
```

## Troubleshooting

### `403 Forbidden` atau `Cf-Mitigated: challenge`

Gunakan mode Brave/Chrome CDP dan selesaikan challenge manual. Jangan memakai proxy rotation atau bypass otomatis.

### `HTTP 522`

Biasanya upstream MA/Cloudflare timeout. Kurangi batch, naikkan `--delay`, lalu jalankan ulang dengan `--resume`.

### Dashboard tidak bisa start karena port dipakai

Gunakan port lain:

```bash
python3 -m dashboard.app --port 8011
```

### ClickHouse tidak tersedia

Untuk development parser/filter, gunakan:

```bash
--no-clickhouse
```

### Warning `urllib3` dan LibreSSL di macOS

Warning ini umum pada Python bawaan macOS. Jika mengganggu, gunakan Python dari Homebrew atau pyenv di virtual environment baru.

## Development Workflow

1. Update `config/pa_filter.json` jika scope bidang/amar berubah.
2. Jalankan batch kecil dengan `--no-clickhouse`.
3. Review `pa_filtered_putusan.csv` di dashboard.
4. Naikkan batch secara bertahap.
5. Aktifkan ClickHouse setelah hasil metadata stabil.
6. Jalankan PDF/Gemini hanya untuk hasil yang sudah lolos filter.
7. Gunakan Airflow untuk orkestrasi setelah command lokal sudah tervalidasi.

## Catatan Etika dan Akses

Project ini harus dijalankan dengan scope dan rate yang wajar. Hormati proteksi situs, robots/content signals, dan aturan penggunaan data. Untuk crawling besar atau production, gunakan akses yang diizinkan oleh pemilik sumber data.
