import argparse
import csv
import datetime as dt
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT_DIR / "config" / "pa_filter.json"
DEFAULT_TREE = ROOT_DIR / "crawl_populate.json"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "result" / "pa_pipeline"
BASE_URL = "https://putusan3.mahkamahagung.go.id"
FILTERED_CSV_COLUMNS = [
    "hash_id",
    "nomor",
    "title",
    "tahun",
    "tanggal_register",
    "lembaga_peradilan",
    "jenis_lembaga_peradilan",
    "klasifikasi",
    "kata_kunci",
    "amar",
    "amar_lainnya",
    "catatan_amar",
    "matched_fields",
    "matched_amar",
    "link_detail",
    "pdf",
    "scraped_at",
]


class CloudflareChallengeError(RuntimeError):
    pass


def normalize_text(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def normalize_for_match(value):
    value = normalize_text(value).lower()
    return re.sub(r"[^a-z0-9]+", " ", value)


def clean_hash_text(text):
    cleaned = re.sub(r"[^a-zA-Z0-9]", "", text or "").lower()
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def category_slug_from_url(url):
    match = re.search(r"/kategori/([^/.]+)", url)
    return match.group(1) if match else ""


def court_slug_from_url(url):
    match = re.search(r"/pengadilan/([^/]+)", url)
    return match.group(1) if match else ""


def format_page_url(url, page):
    return url.replace(".html", f"/page/{page}.html")


def parse_date_ddmmyyyy(text):
    match = re.search(r"\b\d{2}-\d{2}-\d{4}\b", text or "")
    if not match:
        return ""
    parsed = dt.datetime.strptime(match.group(), "%d-%m-%Y")
    return parsed.strftime("%Y-%m-%d")


def load_config(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def interleave_by_court(urls):
    grouped = {}
    for url in urls:
        grouped.setdefault(court_slug_from_url(url), []).append(url)
    interleaved = []
    while grouped:
        for court in sorted(list(grouped)):
            interleaved.append(grouped[court].pop(0))
            if not grouped[court]:
                del grouped[court]
    return interleaved


def load_tree_urls(tree_path, config, max_sources=None, source_strategy="sorted"):
    with open(tree_path, encoding="utf-8") as handle:
        tree = json.load(handle)

    markers = tuple(config["court_url_markers"])
    category_slugs = config["category_slugs"]
    urls = []
    fallback_urls = []

    def is_target_url(url):
        slug = category_slug_from_url(url)
        return any(part in url for part in markers) and any(allowed in slug for allowed in category_slugs)

    def visit(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "upload" and isinstance(value, list):
                    for upload_url in value:
                        if is_target_url(upload_url):
                            urls.append(upload_url)
                else:
                    if isinstance(key, str) and is_target_url(key):
                        fallback_urls.append(key)
                    visit(value)

    visit(tree)
    deduped = sorted(set(urls or fallback_urls))
    if source_strategy == "round-robin":
        deduped = interleave_by_court(deduped)
    return deduped[:max_sources] if max_sources else deduped


def load_cookie_header(args):
    cookie_header = args.cookie_header or os.getenv("PUTUSAN_COOKIE_HEADER", "")
    if cookie_header:
        return cookie_header.strip()
    if not args.cookie_file:
        return ""
    path = Path(args.cookie_file).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"Cookie file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def fetch_via_cdp(url, cdp_endpoint, timeout=45):
    script = ROOT_DIR / "api" / "cdp_fetch.mjs"
    completed = subprocess.run(
        ["node", str(script), cdp_endpoint, url],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or f"CDP fetch failed with code {completed.returncode}")
    return completed.stdout


class PAStore:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.client = None

    def connect(self):
        if not self.enabled:
            return None
        if self.client:
            return self.client
        try:
            import clickhouse_connect

            self.client = clickhouse_connect.get_client(
                host=os.getenv("CLICKHOUSE_HOST", "localhost"),
                username=os.getenv("CLICKHOUSE_USER", "default"),
                password=os.getenv("CLICKHOUSE_PASSWORD", "default"),
                port=os.getenv("CLICKHOUSE_HTTP_PORT", "8123"),
            )
            return self.client
        except Exception as exc:
            logging.warning("ClickHouse unavailable; continuing with JSONL only: %s", exc)
            self.enabled = False
            return None

    def init_tables(self):
        client = self.connect()
        if not client:
            return
        statements = [
            """
            CREATE TABLE IF NOT EXISTS pa_list_putusan (
                hash_id String,
                nomor String,
                link_detail String,
                upload Date,
                source_url String,
                page UInt32,
                scraped_at DateTime
            ) ENGINE = ReplacingMergeTree(scraped_at)
            ORDER BY hash_id
            """,
            """
            CREATE TABLE IF NOT EXISTS pa_informasi_putusan (
                hash_id String,
                nomor String,
                link_detail String,
                title String,
                tingkat_proses String,
                klasifikasi String,
                kata_kunci String,
                tahun String,
                tanggal_register String,
                lembaga_peradilan String,
                jenis_lembaga_peradilan String,
                amar String,
                amar_lainnya String,
                catatan_amar String,
                pdf String,
                zip String,
                scraped_at DateTime
            ) ENGINE = ReplacingMergeTree(scraped_at)
            ORDER BY hash_id
            """,
            """
            CREATE TABLE IF NOT EXISTS pa_filtered_putusan (
                hash_id String,
                nomor String,
                link_detail String,
                title String,
                klasifikasi String,
                kata_kunci String,
                lembaga_peradilan String,
                jenis_lembaga_peradilan String,
                amar String,
                amar_lainnya String,
                catatan_amar String,
                matched_fields String,
                matched_amar String,
                pdf String,
                scraped_at DateTime
            ) ENGINE = ReplacingMergeTree(scraped_at)
            ORDER BY hash_id
            """,
        ]
        for statement in statements:
            client.command(statement)

    def insert(self, table, row, columns):
        client = self.connect()
        if not client:
            return False
        client.insert(table, [[row.get(column, "") for column in columns]], column_names=columns)
        return True


def append_jsonl(output_dir, name, row):
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{name}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def append_csv(output_dir, name, row, columns):
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{name}.csv"
    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        if write_header:
            writer.writeheader()
        writer.writerow({column: row.get(column, "") for column in columns})


def record_error(output_dir, stage, url, exc, **context):
    append_jsonl(
        output_dir,
        "pa_errors",
        {
            "errored_at": dt.datetime.now().isoformat(timespec="seconds"),
            "stage": stage,
            "url": url,
            "error_type": type(exc).__name__,
            "message": str(exc),
            **context,
        },
    )


def load_seen_hashes(output_dir, name):
    path = Path(output_dir) / f"{name}.jsonl"
    if not path.exists():
        return set()
    seen = set()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            hash_id = row.get("hash_id")
            if hash_id:
                seen.add(hash_id)
    return seen


def fetch(session, url, timeout=45, cdp_endpoint=""):
    if cdp_endpoint:
        return fetch_via_cdp(url, cdp_endpoint, timeout=timeout)
    response = session.get(url, timeout=timeout)
    if response.status_code == 403 and (
        response.headers.get("Cf-Mitigated") == "challenge"
        or "Just a moment" in response.text[:500]
        or "challenges.cloudflare.com" in response.text[:2000]
    ):
        raise CloudflareChallengeError(
            "Cloudflare challenge returned for this request. Use authorized access/whitelisting "
            "or run from a network/session permitted by the site owner; do not automate challenge bypass."
        )
    response.raise_for_status()
    return response.text


def parse_list_page(html, page_url, source_url, current_page):
    soup = BeautifulSoup(html, "html.parser")
    posts = soup.select("#tabs-1 #popular-post-list-sidebar .spost")
    rows = []
    for post in posts:
        link = post.select_one("strong a")
        if not link:
            continue
        title_text = normalize_text(link.get_text(" "))
        href = link.get("href")
        nomor = ""
        if "Nomor" in title_text:
            nomor = normalize_text(title_text.split("Nomor", 1)[1])
        upload = ""
        small_text = " ".join(normalize_text(node.get_text(" ")) for node in post.select(".small"))
        if "Upload" in small_text:
            upload = parse_date_ddmmyyyy(small_text)
        rows.append(
            {
                "hash_id": clean_hash_text(nomor or href or title_text),
                "nomor": nomor,
                "link_detail": urljoin(page_url, href),
                "upload": upload or "1970-01-01",
                "source_url": source_url,
                "page": current_page,
                "scraped_at": dt.datetime.now().replace(microsecond=0),
            }
        )
    return rows


def parse_last_page(html):
    soup = BeautifulSoup(html, "html.parser")
    links = soup.select(".pagination.justify-content-center a[href]")
    if not links:
        return 1
    page_numbers = []
    for link in links:
        href = link.get("href", "")
        match = re.search(r"/page/(\d+)\.html", href)
        if match:
            page_numbers.append(int(match.group(1)))
    return max(page_numbers) if page_numbers else 1


def parse_detail_page(html, url):
    soup = BeautifulSoup(html, "html.parser")
    title = normalize_text(soup.select_one("h2 strong").get_text(" ")) if soup.select_one("h2 strong") else ""
    data = {
        "link_detail": url,
        "title": title,
        "scraped_at": dt.datetime.now().replace(microsecond=0),
    }
    for row in soup.select("table tr"):
        cells = row.select("td")
        if len(cells) != 2:
            continue
        key = normalize_text(cells[0].get_text(" ")).replace(":", "").replace(" ", "_").lower()
        value = normalize_text(cells[1].get_text(" "))
        if key:
            data[key] = value

    files = soup.select("#collapseThree a[href]")
    for link in files:
        href = urljoin(url, link.get("href"))
        lower = href.lower()
        if lower.endswith(".pdf") or ".pdf" in lower:
            data["pdf"] = href
        elif lower.endswith(".zip") or ".zip" in lower:
            data["zip"] = href

    nomor = data.get("nomor") or ""
    data["hash_id"] = clean_hash_text(nomor or url)
    data["nomor"] = nomor
    return data


def match_filter(detail, config):
    haystack_fields = normalize_for_match(
        " ".join(
            [
                detail.get("klasifikasi", ""),
                detail.get("kata_kunci", ""),
                detail.get("title", ""),
                detail.get("jenis_lembaga_peradilan", ""),
                detail.get("lembaga_peradilan", ""),
            ]
        )
    )
    haystack_amar = normalize_for_match(
        " ".join(
            [
                detail.get("amar", ""),
                detail.get("amar_lainnya", ""),
                detail.get("catatan_amar", ""),
            ]
        )
    )
    court_text = normalize_for_match(
        " ".join([detail.get("lembaga_peradilan", ""), detail.get("jenis_lembaga_peradilan", "")])
    )

    field_matches = [field for field in config["fields"] if normalize_for_match(field) in haystack_fields]
    amar_matches = [amar for amar in config["amar"] if normalize_for_match(amar) in haystack_amar]
    court_type = normalize_text(detail.get("jenis_lembaga_peradilan", "")).lower()
    link_detail = detail.get("link_detail", "")
    is_pa = (
        court_type == "pa"
        or "pengadilan agama" in court_text
        or "peradilan agama" in court_text
        or "mahkamah syar iyah" in court_text
        or "/pa-" in link_detail
        or "/ms-" in link_detail
    )

    return is_pa and bool(field_matches) and bool(amar_matches), field_matches, amar_matches


def run(args):
    config = load_config(args.config)
    output_dir = Path(args.output_dir)
    store = PAStore(enabled=not args.no_clickhouse)
    store.init_tables()

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": os.getenv(
                "PUTUSAN_USER_AGENT",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:137.0) Gecko/20100101 Firefox/137.0",
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Referer": "https://putusan3.mahkamahagung.go.id/direktori.html",
            "Connection": "keep-alive",
        }
    )
    cookie_header = load_cookie_header(args)
    if cookie_header:
        session.headers["Cookie"] = cookie_header

    source_urls = load_tree_urls(
        args.tree,
        config,
        max_sources=args.max_sources,
        source_strategy=args.source_strategy,
    )
    if args.source_url:
        source_urls = [args.source_url]
    if args.list_sources:
        print(json.dumps(source_urls, ensure_ascii=False, indent=2))
        return
    logging.info("Loaded %s PA source URLs", len(source_urls))

    counts = {
        "sources": len(source_urls),
        "list": 0,
        "detail": 0,
        "filtered": 0,
        "skipped_existing": 0,
        "errors": 0,
    }
    seen_details = load_seen_hashes(output_dir, "pa_informasi_putusan") if args.resume else set()
    seen_filtered = load_seen_hashes(output_dir, "pa_filtered_putusan") if args.resume else set()

    list_columns = ["hash_id", "nomor", "link_detail", "upload", "source_url", "page", "scraped_at"]
    detail_columns = [
        "hash_id",
        "nomor",
        "link_detail",
        "title",
        "tingkat_proses",
        "klasifikasi",
        "kata_kunci",
        "tahun",
        "tanggal_register",
        "lembaga_peradilan",
        "jenis_lembaga_peradilan",
        "amar",
        "amar_lainnya",
        "catatan_amar",
        "pdf",
        "zip",
        "scraped_at",
    ]
    filtered_columns = [
        "hash_id",
        "nomor",
        "link_detail",
        "title",
        "klasifikasi",
        "kata_kunci",
        "lembaga_peradilan",
        "jenis_lembaga_peradilan",
        "amar",
        "amar_lainnya",
        "catatan_amar",
        "matched_fields",
        "matched_amar",
        "pdf",
        "scraped_at",
    ]

    for source_url in source_urls:
        if args.limit and counts["detail"] >= args.limit:
            break
        try:
            first_page_url = format_page_url(source_url, 1)
            html = fetch(session, first_page_url, timeout=args.fetch_timeout, cdp_endpoint=args.cdp_endpoint)
            last_page = min(parse_last_page(html), args.max_pages)
            page_html = {1: html}
        except Exception as exc:
            counts["errors"] += 1
            record_error(output_dir, "source", source_url, exc, page=1)
            logging.warning("Failed source %s: %s", source_url, exc)
            continue

        for page in range(1, last_page + 1):
            if args.limit and counts["detail"] >= args.limit:
                break
            try:
                html = page_html.get(page) or fetch(
                    session,
                    format_page_url(source_url, page),
                    timeout=args.fetch_timeout,
                    cdp_endpoint=args.cdp_endpoint,
                )
                list_rows = parse_list_page(html, format_page_url(source_url, page), source_url, page)
            except Exception as exc:
                counts["errors"] += 1
                record_error(output_dir, "list", source_url, exc, page=page)
                logging.warning("Failed list page %s page %s: %s", source_url, page, exc)
                continue

            for row in list_rows:
                if args.limit and counts["detail"] >= args.limit:
                    break
                counts["list"] += 1
                append_jsonl(output_dir, "pa_list_putusan", row)
                if not args.dry_run:
                    store.insert("pa_list_putusan", row, list_columns)

                detail_url = row["link_detail"]
                detail_hash = row.get("hash_id")
                if detail_hash in seen_details:
                    counts["skipped_existing"] += 1
                    continue
                seen_details.add(detail_hash)
                try:
                    detail = parse_detail_page(
                        fetch(session, detail_url, timeout=args.fetch_timeout, cdp_endpoint=args.cdp_endpoint),
                        detail_url,
                    )
                    counts["detail"] += 1
                    append_jsonl(output_dir, "pa_informasi_putusan", detail)
                    if not args.dry_run:
                        store.insert("pa_informasi_putusan", detail, detail_columns)

                    passed, matched_fields, matched_amar = match_filter(detail, config)
                    if passed:
                        filtered = dict(detail)
                        filtered["matched_fields"] = json.dumps(matched_fields, ensure_ascii=False)
                        filtered["matched_amar"] = json.dumps(matched_amar, ensure_ascii=False)
                        if filtered["hash_id"] not in seen_filtered:
                            append_jsonl(output_dir, "pa_filtered_putusan", filtered)
                            append_csv(output_dir, "pa_filtered_putusan", filtered, FILTERED_CSV_COLUMNS)
                            seen_filtered.add(filtered["hash_id"])
                            if not args.dry_run:
                                store.insert("pa_filtered_putusan", filtered, filtered_columns)
                            counts["filtered"] += 1
                except Exception as exc:
                    counts["errors"] += 1
                    record_error(
                        output_dir,
                        "detail",
                        detail_url,
                        exc,
                        source_url=source_url,
                        page=page,
                        hash_id=detail_hash,
                    )
                    logging.warning("Failed detail %s: %s", detail_url, exc)
                if args.delay:
                    time.sleep(args.delay)

    summary = {"finished_at": dt.datetime.now().isoformat(timespec="seconds"), **counts}
    append_jsonl(output_dir, "pa_run_summary", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(description="Local Pengadilan Agama metadata pipeline")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--tree", default=str(DEFAULT_TREE))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--source-url", default="", help="Run a single upload URL for focused testing")
    parser.add_argument(
        "--source-strategy",
        choices=["sorted", "round-robin"],
        default="sorted",
        help="How to select source URLs from the local tree",
    )
    parser.add_argument("--limit", type=int, default=50, help="Maximum detail pages to scrape")
    parser.add_argument("--max-sources", type=int, default=5, help="Maximum source upload URLs from tree")
    parser.add_argument("--max-pages", type=int, default=1, help="Maximum pages per source URL")
    parser.add_argument("--delay", type=float, default=1.0, help="Delay between detail requests")
    parser.add_argument("--fetch-timeout", type=int, default=45, help="Seconds to wait for each MA/CDP fetch")
    parser.add_argument("--dry-run", action="store_true", help="Do not write to ClickHouse")
    parser.add_argument("--no-clickhouse", action="store_true", help="Only write JSONL output")
    parser.add_argument("--resume", action="store_true", help="Skip detail rows already present in output JSONL")
    parser.add_argument("--cookie-header", default="", help="Cookie header for an authorized browser session")
    parser.add_argument("--cookie-file", default="", help="Path to a file containing an authorized Cookie header")
    parser.add_argument(
        "--cdp-endpoint",
        default=os.getenv("PUTUSAN_CDP_ENDPOINT", ""),
        help="Chrome/Brave DevTools endpoint for fetching through an authorized browser session",
    )
    parser.add_argument("--list-sources", action="store_true", help="Print selected source URLs and exit")
    return parser


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run(build_parser().parse_args())
