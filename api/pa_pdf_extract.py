import argparse
import csv
import datetime as dt
import json
import logging
import os
from pathlib import Path

import fitz
from dotenv import load_dotenv

load_dotenv(".env")

ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DATASET_DIR = ROOT_DIR / "result" / "pa_pipeline"
STATUS_COLUMNS = [
    "hash_id",
    "nomor",
    "pdf_path",
    "status",
    "pages",
    "text_chars",
    "gemini_model",
    "result_path",
    "error",
    "extracted_at",
]


def read_jsonl(path):
    rows = []
    path = Path(path)
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as handle:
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


def latest_downloads(dataset_dir):
    latest = {}
    for row in read_jsonl(Path(dataset_dir) / "pa_pdf_downloads.jsonl"):
        key = row.get("hash_id") or row.get("output_path")
        if key:
            latest[key] = row
    return [row for row in latest.values() if row.get("status") == "downloaded" and row.get("output_path")]


def load_seen(dataset_dir, done_statuses):
    seen = set()
    for row in read_jsonl(Path(dataset_dir) / "pa_pdf_extracts.jsonl"):
        if row.get("status") in done_statuses and row.get("hash_id"):
            seen.add(row["hash_id"])
    return seen


def setup_gemini():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None, ""
    import google.generativeai as genai

    model_name = os.getenv("GEMINI_MODEL") or os.getenv("MODEL_NAME") or "gemini-1.5-flash-latest"
    genai.configure(api_key=api_key)
    return genai.GenerativeModel(model_name), model_name


def extract_pdf_text(path):
    with fitz.open(path) as doc:
        text = "".join(page.get_text() for page in doc)
        return text, doc.page_count


def status_row(row, status, pages=0, text_chars=0, model="", result_path="", error=""):
    return {
        "hash_id": row.get("hash_id", ""),
        "nomor": row.get("nomor", ""),
        "pdf_path": row.get("output_path", ""),
        "status": status,
        "pages": pages,
        "text_chars": text_chars,
        "gemini_model": model,
        "result_path": str(result_path) if result_path else "",
        "error": error,
        "extracted_at": dt.datetime.now().isoformat(timespec="seconds"),
    }


def run(args):
    dataset_dir = Path(args.dataset_dir)
    output_dir = dataset_dir / "extracts"
    output_dir.mkdir(parents=True, exist_ok=True)
    downloads = latest_downloads(dataset_dir)
    done_statuses = {"gemini_extracted"} if args.use_gemini else {"text_extracted", "gemini_extracted"}
    seen = load_seen(dataset_dir, done_statuses) if args.resume else set()
    model, model_name = setup_gemini() if args.use_gemini else (None, "")
    counts = {
        "input_downloaded_pdfs": len(downloads),
        "text_extracted": 0,
        "gemini_extracted": 0,
        "skipped": 0,
        "errors": 0,
    }

    for row in downloads:
        if args.limit and (counts["text_extracted"] + counts["gemini_extracted"] + counts["errors"]) >= args.limit:
            break
        hash_id = row.get("hash_id")
        if hash_id in seen:
            counts["skipped"] += 1
            continue

        try:
            pdf_path = Path(row["output_path"])
            text, pages = extract_pdf_text(pdf_path)
            if not text.strip():
                raise RuntimeError("PDF text is empty")

            text_path = output_dir / f"{hash_id}.txt"
            text_path.write_text(text, encoding="utf-8")

            if args.use_gemini:
                if not model:
                    raise RuntimeError("GEMINI_API_KEY is not configured")
                from extract.extractor import geminiExtract

                result = geminiExtract(model, text[: args.max_chars])
                if not result:
                    raise RuntimeError("Gemini extraction returned empty result")
                result["hash_id"] = hash_id
                result["nomor"] = row.get("nomor", "")
                result["pdf_path"] = row.get("output_path", "")
                result_path = output_dir / f"{hash_id}.gemini.json"
                result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                status = status_row(row, "gemini_extracted", pages, len(text), model_name, result_path)
                counts["gemini_extracted"] += 1
            else:
                status = status_row(row, "text_extracted", pages, len(text), "", text_path)
                counts["text_extracted"] += 1

            append_jsonl(dataset_dir, "pa_pdf_extracts", status)
            append_csv(dataset_dir, "pa_pdf_extracts", status, STATUS_COLUMNS)
            logging.info("Extracted %s", pdf_path)
        except Exception as exc:
            counts["errors"] += 1
            status = status_row(row, "error", error=str(exc))
            append_jsonl(dataset_dir, "pa_pdf_extracts", status)
            append_csv(dataset_dir, "pa_pdf_extracts", status, STATUS_COLUMNS)
            logging.warning("Failed extract for %s: %s", row.get("output_path"), exc)

    summary = {"finished_at": dt.datetime.now().isoformat(timespec="seconds"), **counts}
    append_jsonl(dataset_dir, "pa_pdf_extract_summary", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(description="Extract text/Gemini JSON from downloaded PA PDFs")
    parser.add_argument("--dataset-dir", default=str(DEFAULT_DATASET_DIR))
    parser.add_argument("--limit", type=int, default=2)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--use-gemini", action="store_true", help="Send extracted PDF text to Gemini")
    parser.add_argument("--max-chars", type=int, default=120000, help="Maximum text characters sent to Gemini")
    return parser


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run(build_parser().parse_args())
