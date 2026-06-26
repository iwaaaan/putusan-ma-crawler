# Putusan MA PA Dashboard

Dashboard lokal untuk review pekerjaan pipeline Pengadilan Agama/Mahkamah Syar'iyah.

## Jalankan

```bash
python3 -m dashboard.app --port 8010
```

Buka:

```text
http://127.0.0.1:8010
```

## Halaman

- **Overview**: metrik dataset, status backend live, log cek ulang, distribusi amar/bidang, download CSV.
- **Progress**: cakupan source URL, court coverage, checklist kesiapan pipeline.
- **Hasil Filter**: tabel putusan yang lolos filter dan pencarian sederhana.
- **Config**: isi `config/pa_filter.json`, estimasi source URL, kategori teratas.
- **Runs & Error**: log cek ulang, ringkasan run, status download PDF, status ekstraksi PDF, dan error terbaru.
- **Operasi**: perintah untuk menjalankan Brave/CDP, batch pipeline, download PDF, dan ekstraksi PDF.

Tabel besar memakai pagination. Ukuran tampilan bisa dipilih `10`, `25`, `50`, atau `100` baris per halaman.

## Dataset

Dashboard membaca folder di:

```text
result/
```

Setiap dataset idealnya berisi:

- `pa_list_putusan.jsonl`
- `pa_informasi_putusan.jsonl`
- `pa_filtered_putusan.jsonl`
- `pa_filtered_putusan.csv`
- `pa_run_summary.jsonl`
- `pa_errors.jsonl` jika ada error
- `pa_pdf_downloads.jsonl` jika tahap PDF sudah dijalankan
- `pa_pdf_downloads.csv` jika tahap PDF sudah dijalankan
- `pa_pdf_extracts.jsonl` jika tahap ekstraksi PDF sudah dijalankan
- `pa_pdf_extracts.csv` jika tahap ekstraksi PDF sudah dijalankan

## Batch Review Yang Disarankan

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

## Test Download PDF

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

## Test Ekstraksi PDF

```bash
python3 -m api.pa_pdf_extract \
  --dataset-dir result/pa_pipeline_roundrobin_test \
  --limit 2 \
  --resume
```

Mode Gemini:

```bash
python3 -m api.pa_pdf_extract \
  --dataset-dir result/pa_pipeline_roundrobin_test \
  --limit 2 \
  --resume \
  --use-gemini
```
