# Pengadilan Agama Local Pipeline

Pipeline ini adalah mode uji lokal untuk mengambil metadata putusan Pengadilan Agama/Mahkamah Syar'iyah saja, lalu memfilter hasil berdasarkan bidang perkara dan amar target.

## Scope

Filter konfigurasi ada di:

```text
config/pa_filter.json
```

Default target:

- Pengadilan Agama (`/pengadilan/pa-`)
- Mahkamah Syar'iyah Aceh (`/pengadilan/ms-`)
- bidang: perkawinan, waris, wasiat, hibah, wakaf, zakat, infaq, shadaqah, ekonomi syariah
- amar: tolak, tidak dapat diterima, kabul, gugur, membatalkan

## Cek Sumber Dari Tree Lokal

Tidak melakukan request internet:

```bash
python -m api.pa_pipeline --list-sources --max-sources 10 --no-clickhouse
```

## Run Kecil Tanpa ClickHouse

Menulis output JSONL ke `result/pa_pipeline/`:

```bash
python -m api.pa_pipeline --max-sources 1 --max-pages 1 --limit 3 --delay 0 --no-clickhouse --resume
```

## Run Jika Terkena Cloudflare Challenge

Jika browser lokal bisa membuka halaman MA tetapi request Python mendapat `403`, buka Chrome/Brave dengan remote debugging dan selesaikan challenge secara manual:

```bash
/Applications/Brave\ Browser.app/Contents/MacOS/Brave\ Browser \
  --remote-debugging-port=9223 \
  --user-data-dir=/private/tmp/putusan-ma-brave-profile \
  --new-window https://putusan3.mahkamahagung.go.id/direktori.html
```

Setelah halaman normal terbuka, jalankan pipeline lewat tab browser tersebut:

```bash
python -m api.pa_pipeline \
  --max-sources 1 \
  --max-pages 1 \
  --limit 3 \
  --delay 0 \
  --no-clickhouse \
  --resume \
  --cdp-endpoint http://127.0.0.1:9223
```

Mode ini tidak mengotomasi challenge. Browser hanya dipakai sebagai sesi yang sudah diotorisasi manual untuk mengambil HTML, sementara parsing/filter tetap dijalankan oleh pipeline.

Output utama:

- `result/pa_pipeline/pa_list_putusan.jsonl`: daftar putusan dari halaman list
- `result/pa_pipeline/pa_informasi_putusan.jsonl`: metadata detail semua putusan yang diproses
- `result/pa_pipeline/pa_filtered_putusan.jsonl`: hasil yang lolos filter
- `result/pa_pipeline/pa_filtered_putusan.csv`: hasil final dalam format spreadsheet
- `result/pa_pipeline/pa_run_summary.jsonl`: ringkasan setiap run

Gunakan `--resume` untuk melewati detail yang sudah pernah tersimpan di output folder yang sama.
Gunakan `--source-strategy round-robin` untuk mengambil sumber secara lebih merata lintas pengadilan:

```bash
python -m api.pa_pipeline \
  --source-strategy round-robin \
  --max-sources 20 \
  --max-pages 1 \
  --limit 50 \
  --delay 1 \
  --no-clickhouse \
  --resume \
  --cdp-endpoint http://127.0.0.1:9223
```

## Run Dengan ClickHouse

Pastikan ClickHouse hidup dan `.env` sudah benar, lalu:

```bash
python -m api.pa_pipeline --max-sources 5 --max-pages 1 --limit 50 --delay 1 --resume
```

Tabel yang dibuat:

- `pa_list_putusan`
- `pa_informasi_putusan`
- `pa_filtered_putusan`

## Airflow

DAG manual:

```text
pa_local_pipeline
```

Default DAG tidak dijadwalkan otomatis (`schedule=None`). Gunakan manual trigger dulu untuk validasi.

Environment override:

```bash
PA_PIPELINE_LIMIT=50
PA_PIPELINE_MAX_SOURCES=5
PA_PIPELINE_MAX_PAGES=1
PA_PIPELINE_DELAY=1
PA_PIPELINE_SOURCE_STRATEGY=round-robin
PUTUSAN_CDP_ENDPOINT=http://127.0.0.1:9223
```

## Test Download PDF

Setelah CSV hasil filter cocok, jalankan downloader PDF untuk subset kecil terlebih dulu:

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

Output status:

- `pa_pdf_downloads.jsonl`
- `pa_pdf_downloads.csv`
- `pa_pdf_download_summary.jsonl`

PDF tersimpan di folder `pdfs/`. Jika MA mengembalikan ZIP berisi PDF, downloader akan mengekstrak PDF pertama.

## Test Ekstraksi PDF

Setelah PDF valid, baca teks PDF dulu:

```bash
python3 -m api.pa_pdf_extract \
  --dataset-dir result/pa_pipeline_roundrobin_test \
  --limit 2 \
  --resume
```

Jika `GEMINI_API_KEY` sudah tersedia di `.env`, jalankan mode Gemini:

```bash
python3 -m api.pa_pdf_extract \
  --dataset-dir result/pa_pipeline_roundrobin_test \
  --limit 2 \
  --resume \
  --use-gemini
```

Output status:

- `pa_pdf_extracts.jsonl`
- `pa_pdf_extracts.csv`
- `pa_pdf_extract_summary.jsonl`
- `extracts/*.txt`
- `extracts/*.gemini.json` jika mode Gemini aktif

## Catatan

Tahap download PDF dan ekstraksi teks sudah bisa dites dari hasil filter. Gemini sebaiknya diaktifkan setelah file PDF tervalidasi dan API key tersedia.

Jika live request mendapat `403 Forbidden` dengan header Cloudflare, lihat:

```text
docs/ma-cloudflare-403.md
```

## Dashboard Review

Jalankan dashboard lokal:

```bash
python3 -m dashboard.app --port 8010
```

Buka:

```text
http://127.0.0.1:8010
```

Dashboard membaca folder `result/` dan menyediakan halaman:

- Overview metrik run
- Progress dan court coverage
- Hasil filter + download CSV
- Config filter
- Runs & Error
- Operasi pipeline
