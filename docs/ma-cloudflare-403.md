# MA Cloudflare 403

Saat uji lokal, `putusan3.mahkamahagung.go.id` mengembalikan:

```text
HTTP 403
Server: cloudflare
Cf-Mitigated: challenge
HTML title: Just a moment...
```

Artinya request crawler terkena Cloudflare challenge. Ini bukan error parser dan bukan sekadar kurang `User-Agent`.

## Yang Boleh Dilakukan

1. **Minta akses/whitelist resmi**
   Hubungi pengelola situs/sumber data dan minta metode akses yang disetujui untuk riset/crawling terbatas.

2. **Gunakan jaringan yang memang diizinkan**
   Jika akses browser biasa dari jaringan tertentu berhasil, jalankan uji lokal dari jaringan yang sama. Tetap gunakan rate limit rendah.

3. **Gunakan data yang sudah diunduh secara sah**
   Untuk development parser/filter, simpan HTML contoh dari browser atau sumber resmi, lalu jalankan parser lokal tanpa melakukan request massal.

4. **Gunakan sesi browser yang sudah diselesaikan manual untuk uji lokal kecil**
   Jika Anda bisa membuka halaman MA di browser dan menyelesaikan challenge sendiri, pipeline dapat mengambil HTML melalui Chrome/Brave DevTools Protocol:

   ```bash
   python -m api.pa_pipeline --max-sources 1 --max-pages 1 --limit 3 --delay 0 --no-clickhouse --cdp-endpoint http://127.0.0.1:9223
   ```

   Ini bukan bypass challenge otomatis. Challenge tetap diselesaikan oleh manusia di browser, lalu pipeline memakai sesi browser itu untuk mengambil HTML dengan scope kecil.

5. **Batasi scope dan frekuensi**
   Untuk pipeline PA, gunakan:

   ```bash
   python -m api.pa_pipeline --max-sources 1 --max-pages 1 --limit 3 --delay 2 --no-clickhouse
   ```

6. **Hormati robots/content signals**
   `robots.txt` mengizinkan `search=yes`, melarang `ai-train=no`, dan memblokir beberapa AI crawler. Jangan gunakan hasil untuk training model.

## Yang Tidak Disarankan

- Jangan membuat bypass challenge otomatis.
- Jangan memakai rotasi proxy untuk menghindari proteksi.
- Jangan memakai session/cookie pribadi tanpa otorisasi operasional yang jelas.
- Jangan download PDF massal sebelum scope/filter metadata valid.

## Rekomendasi Untuk Project Ini

Tahap development:

```text
HTML fixture/manual sample -> parser -> filter metadata -> tests
```

Tahap production/legal:

```text
authorized access -> low-rate incremental crawl -> audit log -> private storage
```

Jika akses resmi belum ada, pipeline tetap bisa dikembangkan menggunakan fixture HTML dan `crawl_populate.json`, tetapi live crawl akan berhenti ketika menerima Cloudflare challenge.
