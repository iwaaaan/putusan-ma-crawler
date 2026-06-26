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
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from api.pa_pipeline import fetch

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT_DIR / "result" / "pa_pipeline" / "pa_filtered_putusan.jsonl"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "result" / "pa_pipeline"
DEFAULT_PDF_DIR = ROOT_DIR / "result" / "pa_pipeline" / "pdfs"
STATUS_COLUMNS = [
    "hash_id",
    "nomor",
    "link_detail",
    "pdf_url",
    "status",
    "output_path",
    "bytes",
    "source_format",
    "error",
    "downloaded_at",
]


def clean_filename(value):
    value = re.sub(r"[^a-zA-Z0-9._-]+", "-", value or "").strip("-")
    return value[:160] or hashlib.sha256(os.urandom(16)).hexdigest()


def read_jsonl(path):
    rows = []
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def append_jsonl(output_dir, name, row):
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / f"{name}.jsonl").open("a", encoding="utf-8") as handle:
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


def load_seen(output_dir, statuses):
    path = Path(output_dir) / "pa_pdf_downloads.jsonl"
    if not path.exists():
        return set()
    seen = set()
    for row in read_jsonl(path):
        if row.get("status") in statuses and row.get("hash_id"):
            seen.add(row["hash_id"])
    return seen


def discover_pdf_url(session, detail_url, cdp_endpoint=""):
    html = fetch(session, detail_url, cdp_endpoint=cdp_endpoint)
    soup = BeautifulSoup(html, "html.parser")
    pdf_candidates = []
    zip_candidates = []
    other_candidates = []
    for link in soup.select("a[href]"):
        href = urljoin(detail_url, link.get("href"))
        text = link.get_text(" ", strip=True).lower()
        lower = href.lower()
        if "/zip/" in lower or lower.endswith(".zip") or "zip" in text:
            zip_candidates.append(href)
        elif ".pdf" in lower or "/pdf/" in lower or "pdf" in text:
            pdf_candidates.append(href)
        elif "download_file" in lower:
            other_candidates.append(href)
    if pdf_candidates:
        return pdf_candidates[0]
    if zip_candidates:
        return zip_candidates[0]
    return other_candidates[0] if other_candidates else ""


def download_with_requests(session, url, output_path, timeout=120):
    response = session.get(url, timeout=timeout)
    response.raise_for_status()
    output_path.write_bytes(response.content)
    return {
        "status": response.status_code,
        "contentType": response.headers.get("content-type", ""),
        "byteLength": len(response.content),
        "url": response.url,
    }


def download_with_cdp(url, output_path, cdp_endpoint, timeout=180):
    script = ROOT_DIR / "api" / "cdp_download.mjs"
    completed = subprocess.run(
        ["node", str(script), cdp_endpoint, url, str(output_path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or f"CDP download failed with code {completed.returncode}")
    return json.loads(completed.stdout)


def ensure_pdf_file(path):
    with path.open("rb") as handle:
        header = handle.read(4)
    if header == b"%PDF":
        return "pdf"
    if header != b"PK\x03\x04":
        raise RuntimeError("Downloaded file is neither PDF nor ZIP")

    with zipfile.ZipFile(path) as archive:
        pdf_names = [name for name in archive.namelist() if name.lower().endswith(".pdf")]
        if not pdf_names:
            raise RuntimeError("Downloaded ZIP does not contain a PDF")
        pdf_content = archive.read(pdf_names[0])
    path.write_bytes(pdf_content)
    with path.open("rb") as handle:
        if handle.read(4) != b"%PDF":
            raise RuntimeError("Extracted ZIP member is not a PDF")
    return "zip_pdf"


def build_session():
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": os.getenv(
                "PUTUSAN_USER_AGENT",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:137.0) Gecko/20100101 Firefox/137.0",
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": "https://putusan3.mahkamahagung.go.id/direktori.html",
        }
    )
    return session


def status_row(row, pdf_url, status, output_path="", size=0, source_format="", error=""):
    return {
        "hash_id": row.get("hash_id", ""),
        "nomor": row.get("nomor", ""),
        "link_detail": row.get("link_detail", ""),
        "pdf_url": pdf_url,
        "status": status,
        "output_path": str(output_path) if output_path else "",
        "bytes": size,
        "source_format": source_format,
        "error": error,
        "downloaded_at": dt.datetime.now().isoformat(timespec="seconds"),
    }


def run(args):
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    pdf_dir = Path(args.pdf_dir)
    pdf_dir.mkdir(parents=True, exist_ok=True)
    session = build_session()
    rows = read_jsonl(input_path)
    skip_statuses = {status.strip() for status in args.skip_seen_statuses.split(",") if status.strip()}
    seen = load_seen(output_dir, skip_statuses) if args.resume else set()
    counts = {"input": len(rows), "downloaded": 0, "skipped": 0, "errors": 0}
    attempted = 0

    for row in rows:
        if args.limit and attempted >= args.limit:
            break
        hash_id = row.get("hash_id") or hashlib.sha256((row.get("link_detail") or "").encode()).hexdigest()
        if hash_id in seen:
            counts["skipped"] += 1
            continue
        attempted += 1
        output_path = None
        try:
            pdf_url = row.get("pdf") or ""
            if not pdf_url:
                pdf_url = discover_pdf_url(session, row["link_detail"], cdp_endpoint=args.cdp_endpoint)
            if not pdf_url:
                raise RuntimeError("PDF URL not found on detail page")

            filename = clean_filename(f"{row.get('nomor') or hash_id}.pdf")
            output_path = pdf_dir / filename
            if args.cdp_endpoint:
                result = download_with_cdp(pdf_url, output_path, args.cdp_endpoint)
                size = int(result.get("byteLength") or output_path.stat().st_size)
            else:
                result = download_with_requests(session, pdf_url, output_path)
                size = int(result.get("byteLength") or output_path.stat().st_size)

            if size < args.min_bytes:
                raise RuntimeError(f"Downloaded file too small: {size} bytes")
            source_format = ensure_pdf_file(output_path)
            size = output_path.stat().st_size

            status = status_row(
                row,
                pdf_url,
                "downloaded",
                output_path=output_path,
                size=size,
                source_format=source_format,
            )
            append_jsonl(output_dir, "pa_pdf_downloads", status)
            append_csv(output_dir, "pa_pdf_downloads", status, STATUS_COLUMNS)
            counts["downloaded"] += 1
            seen.add(hash_id)
            logging.info("Downloaded %s -> %s", pdf_url, output_path)
        except Exception as exc:
            if output_path and output_path.exists():
                output_path.unlink()
            counts["errors"] += 1
            pdf_url = row.get("pdf") or ""
            status = status_row(row, pdf_url, "error", error=str(exc))
            append_jsonl(output_dir, "pa_pdf_downloads", status)
            append_csv(output_dir, "pa_pdf_downloads", status, STATUS_COLUMNS)
            logging.warning("Failed PDF for %s: %s", row.get("link_detail"), exc)
        if args.delay:
            time.sleep(args.delay)

    summary = {"finished_at": dt.datetime.now().isoformat(timespec="seconds"), **counts}
    append_jsonl(output_dir, "pa_pdf_download_summary", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(description="Download PDFs for filtered PA decisions")
    parser.add_argument("--input", default=str(DEFAULT_INPUT), help="Path to pa_filtered_putusan.jsonl")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="Dataset output directory")
    parser.add_argument("--pdf-dir", default=str(DEFAULT_PDF_DIR), help="Directory to store PDFs")
    parser.add_argument("--limit", type=int, default=3, help="Maximum PDFs to download")
    parser.add_argument("--delay", type=float, default=1.0, help="Delay between downloads")
    parser.add_argument("--resume", action="store_true", help="Skip rows already downloaded")
    parser.add_argument(
        "--skip-seen-statuses",
        default="downloaded",
        help="Comma-separated statuses to skip when --resume is enabled. Use downloaded,error to move past known failures.",
    )
    parser.add_argument("--min-bytes", type=int, default=1024, help="Minimum valid PDF size")
    parser.add_argument(
        "--cdp-endpoint",
        default=os.getenv("PUTUSAN_CDP_ENDPOINT", ""),
        help="Chrome/Brave DevTools endpoint for authorized browser downloads",
    )
    return parser


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run(build_parser().parse_args())
