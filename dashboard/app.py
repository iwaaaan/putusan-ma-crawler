import argparse
import csv
import html
import json
import mimetypes
import re
from collections import Counter
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse


ROOT_DIR = Path(__file__).resolve().parents[1]
RESULT_DIR = ROOT_DIR / "result"
CONFIG_PATH = ROOT_DIR / "config" / "pa_filter.json"
TREE_PATH = ROOT_DIR / "crawl_populate.json"


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def read_jsonl(path):
    rows = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                rows.append({"_parse_error": line[:160]})
    return rows


def parse_json_list(value):
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def result_datasets():
    if not RESULT_DIR.exists():
        return []
    datasets = []
    for item in sorted(RESULT_DIR.iterdir()):
        if not item.is_dir():
            continue
        summaries = read_jsonl(item / "pa_run_summary.jsonl")
        latest = summaries[-1] if summaries else {}
        mtime = item.stat().st_mtime
        datasets.append(
            {
                "name": item.name,
                "path": item,
                "summary": latest,
                "mtime": mtime,
                "updated": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return sorted(datasets, key=lambda row: row["mtime"], reverse=True)


def selected_dataset(query):
    datasets = result_datasets()
    requested = query.get("dataset", [""])[0]
    for dataset in datasets:
        if dataset["name"] == requested:
            return dataset, datasets
    return (datasets[0], datasets) if datasets else (None, [])


def dataset_rows(dataset):
    if not dataset:
        return {
            "list": [],
            "detail": [],
            "filtered": [],
            "summary": [],
            "errors": [],
            "pdf_downloads": [],
            "pdf_summary": [],
            "pdf_extracts": [],
            "pdf_extract_summary": [],
        }
    path = dataset["path"]
    return {
        "list": read_jsonl(path / "pa_list_putusan.jsonl"),
        "detail": read_jsonl(path / "pa_informasi_putusan.jsonl"),
        "filtered": read_jsonl(path / "pa_filtered_putusan.jsonl"),
        "summary": read_jsonl(path / "pa_run_summary.jsonl"),
        "errors": read_jsonl(path / "pa_errors.jsonl"),
        "pdf_downloads": read_jsonl(path / "pa_pdf_downloads.jsonl"),
        "pdf_summary": read_jsonl(path / "pa_pdf_download_summary.jsonl"),
        "pdf_extracts": read_jsonl(path / "pa_pdf_extracts.jsonl"),
        "pdf_extract_summary": read_jsonl(path / "pa_pdf_extract_summary.jsonl"),
    }


def court_slug_from_url(url):
    match = re.search(r"/pengadilan/([^/]+)", url or "")
    return match.group(1) if match else ""


def category_slug_from_url(url):
    match = re.search(r"/kategori/([^/.]+)", url or "")
    return match.group(1) if match else ""


def collect_tree_sources(config):
    tree = read_json(TREE_PATH, {})
    markers = tuple(config.get("court_url_markers", []))
    category_slugs = config.get("category_slugs", [])
    urls = []

    def is_target(url):
        slug = category_slug_from_url(url)
        return any(marker in url for marker in markers) and any(allowed in slug for allowed in category_slugs)

    def visit(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "upload" and isinstance(value, list):
                    urls.extend(url for url in value if is_target(url))
                elif isinstance(key, str) and is_target(key):
                    urls.append(key)
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(tree)
    return sorted(set(urls))


def metrics(rows):
    filtered = rows["filtered"]
    detail = rows["detail"]
    summaries = rows["summary"]
    useful_summaries = [
        row
        for row in summaries
        if int(row.get("list") or 0) or int(row.get("detail") or 0) or int(row.get("filtered") or 0)
    ]
    latest = useful_summaries[-1] if useful_summaries else (summaries[-1] if summaries else {})
    fields = Counter()
    amar = Counter()
    courts = Counter()
    years = Counter()
    latest_pdf_status = {}
    for row in rows["pdf_downloads"]:
        key = row.get("hash_id") or row.get("link_detail") or row.get("nomor")
        if key:
            latest_pdf_status[key] = row
    latest_extract_status = {}
    for row in rows["pdf_extracts"]:
        key = row.get("hash_id") or row.get("pdf_path") or row.get("nomor")
        if key:
            latest_extract_status[key] = row
    for row in filtered:
        courts[row.get("lembaga_peradilan", "")] += 1
        years[str(row.get("tahun", "") or "")] += 1
        for item in parse_json_list(row.get("matched_fields")):
            fields[item] += 1
        for item in parse_json_list(row.get("matched_amar")):
            amar[item] += 1
    return {
        "latest": latest,
        "list_count": len(rows["list"]),
        "detail_count": len(detail),
        "filtered_count": len(filtered),
        "error_log_count": len(rows["errors"]),
        "pdf_downloaded_count": sum(1 for row in latest_pdf_status.values() if row.get("status") == "downloaded"),
        "pdf_error_count": sum(1 for row in latest_pdf_status.values() if row.get("status") == "error"),
        "pdf_text_count": sum(1 for row in latest_extract_status.values() if row.get("status") in {"text_extracted", "gemini_extracted"}),
        "pdf_gemini_count": sum(1 for row in latest_extract_status.values() if row.get("status") == "gemini_extracted"),
        "pdf_extract_error_count": sum(1 for row in latest_extract_status.values() if row.get("status") == "error"),
        "filter_rate": round((len(filtered) / len(detail) * 100), 1) if detail else 0,
        "fields": fields,
        "amar": amar,
        "courts": courts,
        "years": years,
    }


def nav(active, dataset_name):
    pages = [
        ("overview", "Overview"),
        ("progress", "Progress"),
        ("results", "Hasil Filter"),
        ("config", "Config"),
        ("runs", "Runs & Error"),
        ("operations", "Operasi"),
    ]
    return "".join(
        f'<a class="nav-link { "active" if key == active else "" }" '
        f'href="/{key}?dataset={quote(dataset_name or "")}">'
        f'<span>{label}</span></a>'
        for key, label in pages
    )


def dataset_picker(datasets, selected):
    options = "".join(
        f'<option value="{esc(item["name"])}" {"selected" if selected and item["name"] == selected["name"] else ""}>'
        f'{esc(item["name"])} - {esc(item["updated"])}</option>'
        for item in datasets
    )
    return f"""
    <form class="dataset-picker" method="get">
      <label for="dataset">Dataset</label>
      <select name="dataset" onchange="this.form.submit()">{options}</select>
    </form>
    """


def layout(active, title, content, dataset, datasets):
    dataset_name = dataset["name"] if dataset else ""
    active_label = {
        "overview": "Overview",
        "progress": "Progress",
        "results": "Hasil Filter",
        "config": "Config",
        "runs": "Runs & Error",
        "operations": "Operasi",
    }.get(active, title)
    return f"""<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)} - Putusan MA Dashboard</title>
  <style>
    :root {{
      --bg: #f7f7f5;
      --surface: #ffffff;
      --surface-2: #f1f2ef;
      --ink: #171717;
      --muted: #70726e;
      --line: #dedfd9;
      --line-strong: #c9cbc4;
      --accent: #156f5c;
      --accent-ink: #ffffff;
      --danger: #a33b32;
      --warn: #8f6112;
      --soft: #edf6f2;
      --shadow: 0 1px 2px rgba(17, 24, 39, .04);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    a {{ color: var(--accent); }}
    .app-shell {{
      display: grid;
      grid-template-columns: 272px minmax(0, 1fr);
      min-height: 100vh;
    }}
    .sidebar {{
      background: #fcfcfb;
      border-right: 1px solid var(--line);
      padding: 18px 14px;
      position: sticky;
      top: 0;
      height: 100vh;
    }}
    .brand {{
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 4px 8px 18px;
      border-bottom: 1px solid var(--line);
      margin-bottom: 14px;
    }}
    .brand-mark {{
      display: grid;
      place-items: center;
      width: 34px;
      height: 34px;
      border-radius: 8px;
      background: var(--accent);
      color: white;
      font-weight: 800;
    }}
    .brand-title {{ font-weight: 800; line-height: 1.1; }}
    .brand-subtitle {{ color: var(--muted); font-size: 12px; margin-top: 2px; }}
    .nav-group-label {{
      color: var(--muted);
      font-size: 11px;
      font-weight: 800;
      letter-spacing: .08em;
      text-transform: uppercase;
      padding: 10px 10px 6px;
    }}
    .nav-link {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      color: #2c2d2a;
      text-decoration: none;
      padding: 9px 10px;
      border-radius: 8px;
      margin-bottom: 3px;
      font-weight: 600;
    }}
    .nav-link.active, .nav-link:hover {{
      background: #ecefed;
      color: var(--ink);
    }}
    .nav-link.active {{
      box-shadow: inset 3px 0 0 var(--accent);
    }}
    .sidebar-note {{
      margin: 18px 8px 0;
      padding: 12px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--surface-2);
      color: var(--muted);
      font-size: 12px;
    }}
    .workspace {{
      min-width: 0;
      display: flex;
      flex-direction: column;
    }}
    .topbar {{
      height: 58px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      border-bottom: 1px solid var(--line);
      background: rgba(247, 247, 245, .9);
      backdrop-filter: blur(8px);
      padding: 0 22px;
      position: sticky;
      top: 0;
      z-index: 3;
    }}
    .breadcrumbs {{
      display: flex;
      gap: 8px;
      align-items: center;
      color: var(--muted);
      font-size: 13px;
      white-space: nowrap;
    }}
    .crumb-current {{ color: var(--ink); font-weight: 700; }}
    .page {{
      padding: 18px 22px 30px;
      overflow-x: auto;
    }}
    .page-head {{
      display: flex;
      justify-content: space-between;
      gap: 14px;
      align-items: end;
      margin-bottom: 14px;
    }}
    .eyebrow {{
      color: var(--muted);
      font-size: 12px;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: .08em;
      margin-bottom: 4px;
    }}
    h1 {{ font-size: 24px; margin: 0; letter-spacing: 0; }}
    h2 {{ font-size: 20px; margin: 0; }}
    h3 {{ font-size: 15px; margin: 0 0 12px; }}
    .dataset-picker {{
      display: flex;
      gap: 8px;
      align-items: center;
      color: var(--muted);
      flex-wrap: wrap;
    }}
    .dataset-picker label {{ font-size: 12px; font-weight: 800; text-transform: uppercase; letter-spacing: .06em; }}
    select, input, button {{
      border: 1px solid var(--line-strong);
      background: white;
      border-radius: 6px;
      min-height: 34px;
      padding: 6px 9px;
      color: var(--ink);
    }}
    button {{
      background: var(--ink);
      color: white;
      font-weight: 700;
      cursor: pointer;
    }}
    .grid {{ display: grid; grid-template-columns: repeat(4, minmax(160px, 1fr)); gap: 16px; }}
    .card, .panel {{
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
      box-shadow: var(--shadow);
    }}
    .panel {{ margin-top: 16px; }}
    .two .panel {{ margin-top: 0; }}
    .metric {{ color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .06em; font-weight: 800; }}
    .value {{ font-size: 28px; font-weight: 850; margin-top: 4px; letter-spacing: 0; }}
    .muted {{ color: var(--muted); }}
    .pill {{
      display: inline-block;
      padding: 3px 8px;
      border-radius: 999px;
      background: var(--soft);
      color: var(--accent);
      font-weight: 700;
      font-size: 12px;
      margin: 0 4px 4px 0;
    }}
    .pill.warn {{ background: #fff5db; color: var(--warn); }}
    table {{
      width: 100%;
      border-collapse: collapse;
      background: white;
      border: 1px solid var(--line);
      border-radius: 8px;
      overflow: hidden;
      box-shadow: var(--shadow);
    }}
    th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }}
    th {{ background: #f2f3f0; font-size: 11px; color: #555953; text-transform: uppercase; letter-spacing: .06em; }}
    tr:last-child td {{ border-bottom: 0; }}
    .table-footer {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      margin-top: 10px;
    }}
    .pager {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }}
    .pager a, .pager span {{
      display: inline-flex;
      min-height: 30px;
      align-items: center;
      justify-content: center;
      padding: 4px 8px;
      border: 1px solid var(--line-strong);
      border-radius: 6px;
      text-decoration: none;
      color: var(--ink);
      background: white;
      font-size: 12px;
      font-weight: 700;
    }}
    .pager span {{ color: var(--muted); background: #f4f5f2; }}
    .page-size {{
      display: inline-flex;
      align-items: center;
      gap: 7px;
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
    }}
    .two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 16px; }}
    .bar {{ display: grid; grid-template-columns: 150px 1fr 34px; gap: 9px; align-items: center; margin: 8px 0; }}
    .bar-line {{ height: 8px; background: #e7e8e4; border-radius: 999px; overflow: hidden; }}
    .bar-fill {{ height: 100%; background: var(--accent); }}
    code, pre {{ background: #f0f1ee; border: 1px solid var(--line); border-radius: 6px; }}
    code {{ padding: 2px 5px; }}
    pre {{ padding: 12px; overflow: auto; }}
    .actions a {{
      display: inline-block;
      padding: 7px 10px;
      border-radius: 6px;
      text-decoration: none;
      background: var(--accent);
      color: var(--accent-ink);
      font-weight: 700;
      margin: 0 6px 8px 0;
    }}
    .stat-strip {{
      display: grid;
      grid-template-columns: repeat(2, minmax(120px, 1fr));
      gap: 12px;
      margin: 8px 0 14px;
    }}
    .stat-cell {{
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 10px;
      background: #fafaf8;
    }}
    .backend-status {{
      display: grid;
      grid-template-columns: minmax(0, 1.2fr) minmax(280px, .8fr);
      gap: 16px;
      align-items: start;
    }}
    .status-list {{
      display: grid;
      gap: 10px;
    }}
    .status-item {{
      display: grid;
      grid-template-columns: 12px 1fr;
      gap: 10px;
      align-items: start;
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fbfbfa;
    }}
    .status-dot {{
      width: 10px;
      height: 10px;
      border-radius: 999px;
      margin-top: 5px;
      background: var(--muted);
    }}
    .status-dot.ok {{ background: var(--accent); }}
    .status-dot.warn {{ background: var(--warn); }}
    .status-title {{ font-weight: 800; }}
    .activity-log {{
      display: grid;
      gap: 8px;
    }}
    .activity-item {{
      display: grid;
      grid-template-columns: 108px 96px minmax(0, 1fr);
      gap: 10px;
      align-items: start;
      padding: 9px 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fbfbfa;
    }}
    .activity-time {{
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
      overflow-wrap: anywhere;
    }}
    .activity-kind {{
      color: var(--accent);
      font-size: 12px;
      font-weight: 850;
      text-transform: uppercase;
      letter-spacing: .06em;
    }}
    .activity-message {{
      min-width: 0;
      overflow-wrap: anywhere;
    }}
    .live-heading {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 12px;
    }}
    .live-chip {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 5px 9px;
      border: 1px solid var(--line);
      border-radius: 999px;
      background: #f6fbf8;
      color: var(--accent);
      font-size: 12px;
      font-weight: 800;
      white-space: nowrap;
    }}
    .live-dot {{
      width: 9px;
      height: 9px;
      border-radius: 999px;
      background: var(--accent);
      box-shadow: 0 0 0 0 rgba(21, 111, 92, .45);
      animation: livePulse 1.4s ease-out infinite;
    }}
    .live-track {{
      position: relative;
      height: 7px;
      border-radius: 999px;
      overflow: hidden;
      background: #e3e7e2;
      margin-top: 10px;
    }}
    .live-runner {{
      position: absolute;
      width: 42px;
      height: 100%;
      border-radius: 999px;
      background: linear-gradient(90deg, transparent, var(--accent), transparent);
      animation: liveRunner 1.8s linear infinite;
    }}
    @keyframes livePulse {{
      0% {{ box-shadow: 0 0 0 0 rgba(21, 111, 92, .45); }}
      70% {{ box-shadow: 0 0 0 8px rgba(21, 111, 92, 0); }}
      100% {{ box-shadow: 0 0 0 0 rgba(21, 111, 92, 0); }}
    }}
    @keyframes liveRunner {{
      0% {{ left: -44px; }}
      100% {{ left: 100%; }}
    }}
    .command-box {{
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #f4f5f2;
      padding: 12px;
    }}
    .command-box pre {{
      margin: 8px 0 0;
      white-space: pre-wrap;
    }}
    @media (max-width: 860px) {{
      .app-shell {{ grid-template-columns: 1fr; }}
      .sidebar {{ height: auto; position: static; border-right: 0; border-bottom: 1px solid var(--line); }}
      .topbar {{ position: static; height: auto; padding: 12px 14px; display: block; }}
      .page {{ padding: 14px; }}
      .page-head {{ display: block; }}
      .grid, .two {{ grid-template-columns: 1fr; }}
      .backend-status {{ grid-template-columns: 1fr; }}
      .activity-item {{ grid-template-columns: 1fr; }}
      .bar {{ grid-template-columns: 120px 1fr 36px; }}
    }}
  </style>
</head>
<body>
  <div class="app-shell">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">MA</div>
        <div>
          <div class="brand-title">Putusan PA</div>
          <div class="brand-subtitle">Crawler Review</div>
        </div>
      </div>
      <div class="nav-group-label">Workspace</div>
      <nav>{nav(active, dataset_name)}</nav>
      <div class="sidebar-note">
        Dataset aktif: <strong>{esc(dataset_name or "-")}</strong><br>
        Review metadata dulu, baru lanjut PDF.
      </div>
    </aside>
    <section class="workspace">
      <div class="topbar">
        <div class="breadcrumbs"><span>Dashboard</span><span>/</span><span class="crumb-current">{esc(active_label)}</span></div>
        {dataset_picker(datasets, dataset) if datasets else ""}
      </div>
      <main class="page">
        <div class="page-head">
          <div>
            <div class="eyebrow">Pengadilan Agama Metadata Pipeline</div>
            <h1>{esc(title)}</h1>
            <div class="muted">Workspace: {esc(str(ROOT_DIR))}</div>
          </div>
        </div>
        {content}
      </main>
    </section>
  </div>
  {"<script>setTimeout(() => window.location.reload(), 15000);</script>" if active == "overview" else ""}
</body>
</html>"""


def metric_cards(m):
    latest = m["latest"]
    return f"""
    <div class="grid">
      <div class="card"><div class="metric">Sources</div><div class="value">{esc(latest.get("sources", 0))}</div></div>
      <div class="card"><div class="metric">List Rows</div><div class="value">{m["list_count"]}</div></div>
      <div class="card"><div class="metric">Detail Rows</div><div class="value">{m["detail_count"]}</div></div>
      <div class="card"><div class="metric">Filtered</div><div class="value">{m["filtered_count"]}</div><div class="muted">{m["filter_rate"]}% dari detail</div></div>
      <div class="card"><div class="metric">PDF Downloaded</div><div class="value">{m["pdf_downloaded_count"]}</div><div class="muted">{m["pdf_error_count"]} error</div></div>
      <div class="card"><div class="metric">PDF Text</div><div class="value">{m["pdf_text_count"]}</div><div class="muted">{m["pdf_gemini_count"]} sudah Gemini</div></div>
    </div>
    """


def bars(counter):
    if not counter:
        return '<div class="muted">Belum ada data.</div>'
    max_count = max(counter.values()) or 1
    out = []
    for key, count in counter.most_common(12):
        width = int(count / max_count * 100)
        out.append(
            f'<div class="bar"><div>{esc(key or "-")}</div><div class="bar-line">'
            f'<div class="bar-fill" style="width:{width}%"></div></div><strong>{count}</strong></div>'
        )
    return "".join(out)


def query_value(query, key, default=""):
    values = query.get(key, [default])
    return values[0] if values else default


def bounded_int(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def page_url(path, query, updates):
    params = {key: values[-1] for key, values in query.items() if values}
    params.update({key: str(value) for key, value in updates.items() if value is not None})
    return f"{path}?{urlencode(params)}"


def paginate_items(items, query, prefix, default_size=10):
    size = bounded_int(query_value(query, f"{prefix}_size", default_size), default_size, 10, 100)
    page_count = max(1, (len(items) + size - 1) // size)
    page = bounded_int(query_value(query, f"{prefix}_page", 1), 1, 1, page_count)
    start = (page - 1) * size
    return items[start : start + size], page, size, page_count, start


def pagination_controls(path, query, prefix, total, page, size, page_count, start):
    if total == 0:
        return '<div class="table-footer"><span class="muted">0 baris</span></div>'
    shown_start = start + 1
    shown_end = min(start + size, total)
    prev_link = (
        f'<a href="{esc(page_url(path, query, {f"{prefix}_page": page - 1}))}">Prev</a>'
        if page > 1
        else "<span>Prev</span>"
    )
    next_link = (
        f'<a href="{esc(page_url(path, query, {f"{prefix}_page": page + 1}))}">Next</a>'
        if page < page_count
        else "<span>Next</span>"
    )
    size_links = " ".join(
        (
            f"<span>{option}</span>"
            if option == size
            else f'<a href="{esc(page_url(path, query, {f"{prefix}_size": option, f"{prefix}_page": 1}))}">{option}</a>'
        )
        for option in (10, 25, 50, 100)
    )
    return f"""
    <div class="table-footer">
      <div class="muted">Menampilkan {shown_start}-{shown_end} dari {total} baris · Halaman {page}/{page_count}</div>
      <div class="pager">{prev_link}{next_link}</div>
      <div class="page-size"><span>Baris per halaman</span><span class="pager">{size_links}</span></div>
    </div>
    """


def paginated_table(path, query, prefix, rows, headers, row_renderer, empty_colspan, empty_text):
    visible_rows, page, size, page_count, start = paginate_items(rows, query, prefix)
    body = "".join(row_renderer(row) for row in visible_rows)
    header_html = "".join(f"<th>{esc(header)}</th>" for header in headers)
    return f"""
    <table>
      <thead><tr>{header_html}</tr></thead>
      <tbody>{body or f'<tr><td colspan="{empty_colspan}">{esc(empty_text)}</td></tr>'}</tbody>
    </table>
    {pagination_controls(path, query, prefix, len(rows), page, size, page_count, start)}
    """


def short_text(value, limit=180):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "..."


def activity_log_panel(rows, limit=14):
    events = []
    for row in rows["summary"][-12:]:
        events.append(
            {
                "time": row.get("finished_at", ""),
                "kind": "scrape",
                "message": (
                    f"Metadata selesai: {row.get('sources', 0)} source, "
                    f"{row.get('list', 0)} list, {row.get('detail', 0)} detail, "
                    f"{row.get('filtered', 0)} cocok, {row.get('errors', 0)} error."
                ),
            }
        )
    for row in rows["errors"][-18:]:
        events.append(
            {
                "time": row.get("errored_at", ""),
                "kind": "error",
                "message": (
                    f"{row.get('stage', 'stage')} gagal: {short_text(row.get('message'), 140)} "
                    f"URL: {short_text(row.get('url'), 90)}"
                ),
            }
        )
    for row in rows["pdf_summary"][-8:]:
        events.append(
            {
                "time": row.get("finished_at", ""),
                "kind": "pdf",
                "message": (
                    f"Download PDF selesai: input {row.get('input', 0)}, "
                    f"{row.get('downloaded', 0)} sukses, {row.get('skipped', 0)} skip, "
                    f"{row.get('errors', 0)} error."
                ),
            }
        )
    for row in rows["pdf_downloads"][-16:]:
        status = row.get("status", "-")
        detail = row.get("error") if status == "error" else f"{row.get('bytes', 0)} bytes"
        events.append(
            {
                "time": row.get("downloaded_at", ""),
                "kind": "pdf row",
                "message": f"{row.get('nomor', '-')} {status}: {short_text(detail, 150)}",
            }
        )
    for row in rows["pdf_extract_summary"][-8:]:
        events.append(
            {
                "time": row.get("finished_at", ""),
                "kind": "extract",
                "message": (
                    f"Ekstraksi PDF selesai: {row.get('text_extracted', 0)} teks, "
                    f"{row.get('gemini_extracted', 0)} Gemini, {row.get('skipped', 0)} skip, "
                    f"{row.get('errors', 0)} error."
                ),
            }
        )
    events = sorted([event for event in events if event["time"]], key=lambda item: item["time"], reverse=True)[:limit]
    items = "".join(
        "<div class='activity-item'>"
        f"<div class='activity-time'>{esc(event['time'])}</div>"
        f"<div class='activity-kind'>{esc(event['kind'])}</div>"
        f"<div class='activity-message'>{esc(event['message'])}</div>"
        "</div>"
        for event in events
    )
    return f"""
    <section class="panel">
      <div class="live-heading">
        <h3>Log Cek Ulang</h3>
        <span class="muted">Aktivitas terbaru dari file hasil pipeline</span>
      </div>
      <div class="activity-log">{items or '<div class="muted">Belum ada log untuk dataset ini.</div>'}</div>
    </section>
    """


def backend_status_panel(dataset, rows, m):
    latest_run = m["latest"]
    latest_pdf = rows["pdf_summary"][-1] if rows["pdf_summary"] else {}
    latest_extract = rows["pdf_extract_summary"][-1] if rows["pdf_extract_summary"] else {}
    pdf_done = m["pdf_downloaded_count"]
    pdf_errors = m["pdf_error_count"]
    text_done = m["pdf_text_count"]
    extract_errors = m["pdf_extract_error_count"]
    gemini_done = m["pdf_gemini_count"]
    filtered_count = m["filtered_count"]
    latest_errors = int(latest_run.get("errors") or 0) if latest_run else 0

    if not latest_run:
        metadata_text = "Belum ada proses ambil metadata yang tercatat untuk dataset ini."
        metadata_state = "warn"
    elif latest_errors:
        metadata_text = (
            f"Terakhir berjalan {latest_run.get('finished_at')}, "
            f"mengambil {latest_run.get('detail', 0)} detail, "
            f"tetapi ada {latest_errors} error. Buka halaman Runs & Error untuk melihat URL bermasalah."
        )
        metadata_state = "warn"
    else:
        metadata_text = (
            f"Dataset aktif sekarang berisi {m['list_count']} baris list, "
            f"{m['detail_count']} detail putusan, dan {m['filtered_count']} putusan yang cocok filter. "
            f"Summary run terakhir yang utuh selesai {latest_run.get('finished_at')}."
        )
        metadata_state = "ok"

    if not rows["pdf_downloads"]:
        pdf_text = "PDF belum mulai di-download untuk dataset ini. Ini normal kalau Anda baru selesai review CSV."
        pdf_state = "warn"
    elif pdf_errors:
        pdf_text = f"PDF sudah mulai di-download: {pdf_done} sukses, {pdf_errors} masih error/harus dicoba ulang."
        pdf_state = "warn"
    else:
        pdf_text = f"PDF download berjalan baik: {pdf_done} file berhasil disimpan."
        if latest_pdf:
            pdf_text += f" Run terakhir selesai {latest_pdf.get('finished_at')}."
        pdf_state = "ok"

    if not rows["pdf_extracts"]:
        extract_text = "Isi PDF belum dibaca. Setelah PDF berhasil di-download, jalankan ekstraksi teks untuk memastikan file bisa diproses."
        extract_state = "warn"
    elif extract_errors:
        extract_text = f"Ekstraksi PDF sudah mulai: {text_done} sukses, {extract_errors} error. Cek halaman Runs & Error."
        extract_state = "warn"
    elif text_done:
        extract_text = f"Backend berhasil membaca teks dari {text_done} PDF."
        if gemini_done:
            extract_text += f" {gemini_done} sudah diproses Gemini."
        else:
            extract_text += " Gemini belum aktif, jadi hasilnya masih teks mentah."
        if latest_extract:
            extract_text += f" Run terakhir selesai {latest_extract.get('finished_at')}."
        extract_state = "ok"
    else:
        extract_text = "Belum ada PDF yang berhasil diekstrak."
        extract_state = "warn"

    if filtered_count and pdf_done < filtered_count:
        next_text = (
            "Aplikasi siap lanjut download PDF bertahap. "
            "Mulai kecil dulu, misalnya 5 sampai 10 file, supaya mudah dicek."
        )
        command = f"""python3 -m api.pa_pdf_download \\
  --input result/{esc(dataset['name'] if dataset else 'pa_pipeline')}/pa_filtered_putusan.jsonl \\
  --output-dir result/{esc(dataset['name'] if dataset else 'pa_pipeline')} \\
  --pdf-dir result/{esc(dataset['name'] if dataset else 'pa_pipeline')}/pdfs \\
  --limit 5 \\
  --delay 1 \\
  --resume \\
  --cdp-endpoint http://127.0.0.1:9223"""
    elif pdf_done and text_done < pdf_done:
        next_text = "PDF sudah ada. Berikutnya baca isi PDF menjadi teks dulu sebelum memakai Gemini."
        command = f"""python3 -m api.pa_pdf_extract \\
  --dataset-dir result/{esc(dataset['name'] if dataset else 'pa_pipeline')} \\
  --limit 5 \\
  --resume"""
    elif pdf_done and text_done:
        next_text = "Teks PDF sudah terbaca. Jika API key Gemini sudah diisi, lanjutkan ekstraksi informasi terstruktur."
        command = f"""python3 -m api.pa_pdf_extract \\
  --dataset-dir result/{esc(dataset['name'] if dataset else 'pa_pipeline')} \\
  --limit 5 \\
  --resume \\
  --use-gemini"""
    elif filtered_count:
        next_text = "Semua putusan yang lolos filter sudah punya status PDF sukses. Berikutnya bisa lanjut ekstraksi isi PDF."
        command = f"""python3 -m api.pa_pdf_extract \\
  --dataset-dir result/{esc(dataset['name'] if dataset else 'pa_pipeline')} \\
  --limit 5 \\
  --resume"""
    else:
        next_text = "Belum ada hasil filter. Jalankan pipeline metadata dulu sebelum download PDF."
        command = "python3 -m api.pa_pipeline --max-sources 1 --max-pages 1 --limit 3 --no-clickhouse --resume"

    return f"""
    <section class="panel">
      <div class="live-heading">
        <h3>Apa yang sedang dikerjakan backend?</h3>
        <span class="live-chip"><span class="live-dot"></span> LIVE · refresh 15 detik</span>
      </div>
      <div class="live-track"><span class="live-runner"></span></div>
      <div class="backend-status">
        <div class="status-list">
          <div class="status-item">
            <span class="status-dot {metadata_state}"></span>
            <div>
              <div class="status-title">1. Ambil dan filter metadata putusan</div>
              <div class="muted">{esc(metadata_text)}</div>
            </div>
          </div>
          <div class="status-item">
            <span class="status-dot {pdf_state}"></span>
            <div>
              <div class="status-title">2. Download PDF dari hasil yang sudah cocok</div>
              <div class="muted">{esc(pdf_text)}</div>
            </div>
          </div>
          <div class="status-item">
            <span class="status-dot {extract_state}"></span>
            <div>
              <div class="status-title">3. Baca isi PDF dan siapkan ekstraksi Gemini</div>
              <div class="muted">{esc(extract_text)}</div>
            </div>
          </div>
        </div>
        <div class="command-box">
          <div class="status-title">Langkah berikutnya</div>
          <div class="muted">{esc(next_text)}</div>
          <pre>{command}</pre>
        </div>
      </div>
    </section>
    """


def overview_page(dataset, rows, datasets):
    m = metrics(rows)
    latest = m["latest"]
    csv_path = dataset["path"] / "pa_filtered_putusan.csv" if dataset else None
    csv_link = ""
    if csv_path and csv_path.exists():
        csv_link = f'<a href="/download/{quote(dataset["name"])}/pa_filtered_putusan.csv">Download CSV hasil filter</a>'
    content = f"""
    {metric_cards(m)}
    {backend_status_panel(dataset, rows, m)}
    {activity_log_panel(rows, limit=10)}
    <div class="two">
      <section class="panel">
        <h3>Distribusi Amar</h3>
        {bars(m["amar"])}
      </section>
      <section class="panel">
        <h3>Distribusi Bidang</h3>
        {bars(m["fields"])}
      </section>
    </div>
    <section class="panel">
      <h3>Status Run Terakhir</h3>
      <p>
        <span class="pill">finished_at: {esc(latest.get("finished_at", "-"))}</span>
        <span class="pill">errors: {esc(latest.get("errors", 0))}</span>
        <span class="pill">error_log: {esc(m["error_log_count"])}</span>
        <span class="pill">skipped_existing: {esc(latest.get("skipped_existing", 0))}</span>
      </p>
      <div class="actions">{csv_link}</div>
    </section>
    """
    return layout("overview", "Overview", content, dataset, datasets)


def progress_page(dataset, rows, datasets, query):
    config = read_json(CONFIG_PATH, {})
    sources = collect_tree_sources(config)
    processed_sources = {row.get("source_url") for row in rows["list"] if row.get("source_url")}
    processed = {court_slug_from_url(url) for url in processed_sources if url}
    all_courts = {court_slug_from_url(url) for url in sources}
    progress = round(len(processed) / len(all_courts) * 100, 1) if all_courts else 0
    source_progress = round(len(processed_sources) / len(sources) * 100, 1) if sources else 0
    checklist = [
        ("Filter PA config", CONFIG_PATH.exists()),
        ("CDP browser fetch", (ROOT_DIR / "api" / "cdp_fetch.mjs").exists()),
        ("Pipeline lokal", (ROOT_DIR / "api" / "pa_pipeline.py").exists()),
        ("Airflow DAG", (ROOT_DIR / "airflow" / "dags" / "pa_local_pipeline.py").exists()),
        ("CSV hasil filter", bool(dataset and (dataset["path"] / "pa_filtered_putusan.csv").exists())),
        ("Error detail log", bool(dataset and (dataset["path"] / "pa_errors.jsonl").exists())),
        ("PDF download status", bool(dataset and (dataset["path"] / "pa_pdf_downloads.jsonl").exists())),
        ("PDF text extraction", bool(dataset and (dataset["path"] / "pa_pdf_extracts.jsonl").exists())),
    ]
    def render_check(item):
        name, ok = item
        return (
            "<tr>"
            f"<td>{esc(name)}</td>"
            f'<td><span class="pill {"warn" if not ok else ""}">{"OK" if ok else "Perlu"}</span></td>'
            "</tr>"
        )
    source_items = []
    for url in sources:
        court = court_slug_from_url(url)
        category = category_slug_from_url(url)
        done = url in processed_sources
        source_items.append({"url": url, "court": court, "category": category, "done": done})
    court_items = []
    for court in sorted(all_courts):
        done = court in processed
        court_sources = [url for url in sources if court_slug_from_url(url) == court]
        first_url = court_sources[0] if court_sources else ""
        court_items.append({"court": court, "first_url": first_url, "source_count": len(court_sources), "done": done})

    def render_source(item):
        return (
            "<tr>"
            f"<td>{'✓' if item['done'] else ''}</td>"
            f"<td><a href='{esc(item['url'])}' target='_blank'>{esc(item['court'])}</a><br><span class='muted'>{esc(item['category'])}</span></td>"
            f"<td><span class='pill {'' if item['done'] else 'warn'}'>{'sudah discrape' if item['done'] else 'belum'}</span></td>"
            "</tr>"
        )

    def render_court(item):
        return (
            "<tr>"
            f"<td>{'✓' if item['done'] else ''}</td>"
            f"<td><a href='{esc(item['first_url'])}' target='_blank'>{esc(item['court'])}</a></td>"
            f"<td>{item['source_count']}</td>"
            f"<td><span class='pill {'' if item['done'] else 'warn'}'>{'sudah discrape' if item['done'] else 'belum'}</span></td>"
            "</tr>"
        )
    content = f"""
    <div class="grid">
      <div class="card"><div class="metric">Target Source URLs</div><div class="value">{len(sources)}</div><div class="muted">{len(processed_sources)} sudah, {source_progress}%</div></div>
      <div class="card"><div class="metric">Target Courts</div><div class="value">{len(all_courts)}</div></div>
      <div class="card"><div class="metric">Courts Diproses</div><div class="value">{len(processed)}</div></div>
      <div class="card"><div class="metric">Court Coverage</div><div class="value">{progress}%</div></div>
    </div>
    <div class="two">
      <section class="panel">
        <h3>Checklist Pekerjaan</h3>
        {paginated_table('/progress', query, 'checklist', checklist, ['Item', 'Status'], render_check, 2, 'Belum ada checklist.')}
      </section>
      <section class="panel">
        <h3>Court Terproses</h3>
        <p>{''.join(f'<span class="pill">{esc(court)}</span>' for court in sorted(processed)[:60]) or '<span class="muted">Belum ada.</span>'}</p>
      </section>
    </div>
    <section class="panel">
      <h3>Target Source URLs</h3>
      <p class="muted">Checklist ini menunjukkan URL sumber mana yang sudah pernah diambil oleh backend pada dataset aktif.</p>
      {paginated_table('/progress', query, 'source', source_items, ['✓', 'Source URL', 'Status'], render_source, 3, 'Belum ada target source.')}
    </section>
    <section class="panel">
      <h3>Target Courts</h3>
      <p class="muted">Kalau court sudah punya minimal satu source URL yang berhasil diambil, statusnya ditandai sudah discrape.</p>
      {paginated_table('/progress', query, 'court', court_items, ['✓', 'Court', 'Jumlah Source', 'Status'], render_court, 4, 'Belum ada target court.')}
    </section>
    """
    return layout("progress", "Progress Pekerjaan", content, dataset, datasets)


def results_page(dataset, rows, datasets, query):
    term = (query.get("q", [""])[0] or "").lower()
    filtered = rows["filtered"]
    if term:
        filtered = [row for row in filtered if term in json.dumps(row, ensure_ascii=False).lower()]

    def render_result(row):
        return (
            "<tr>"
            f"<td>{esc(row.get('nomor'))}<br><span class='muted'>{esc(row.get('tahun'))}</span></td>"
            f"<td>{esc(row.get('lembaga_peradilan'))}</td>"
            f"<td>{esc(row.get('klasifikasi'))}<br><span class='muted'>{esc(row.get('kata_kunci'))}</span></td>"
            f"<td>{esc(row.get('amar'))}<br><span class='muted'>{esc(row.get('amar_lainnya'))}</span></td>"
            f"<td>{esc(row.get('matched_fields'))}<br>{esc(row.get('matched_amar'))}</td>"
            f"<td><a href='{esc(row.get('link_detail'))}' target='_blank'>detail</a></td>"
            "</tr>"
        )

    content = f"""
    <form method="get" class="panel">
      <input type="hidden" name="dataset" value="{esc(dataset['name'] if dataset else '')}">
      <label>Cari hasil</label>
      <input name="q" value="{esc(term)}" placeholder="nomor, court, amar, bidang" style="width:min(520px,100%)">
      <button type="submit">Cari</button>
    </form>
    <p class="muted">Gunakan pagination untuk review bertahap, atau CSV untuk review penuh.</p>
    {paginated_table('/results', query, 'results', filtered, ['Nomor', 'Pengadilan', 'Bidang', 'Amar', 'Match', 'Link'], render_result, 6, 'Belum ada hasil.')}
    """
    return layout("results", "Hasil Filter", content, dataset, datasets)


def config_page(dataset, rows, datasets):
    config = read_json(CONFIG_PATH, {})
    sources = collect_tree_sources(config)
    courts = Counter(court_slug_from_url(url) for url in sources)
    categories = Counter(category_slug_from_url(url) for url in sources)
    content = f"""
    <div class="two">
      <section class="panel">
        <h3>Scope Filter</h3>
        <p><strong>Court marker</strong></p>
        <p>{''.join(f'<span class="pill">{esc(x)}</span>' for x in config.get('court_url_markers', []))}</p>
        <p><strong>Bidang</strong></p>
        <p>{''.join(f'<span class="pill">{esc(x)}</span>' for x in config.get('fields', []))}</p>
        <p><strong>Amar</strong></p>
        <p>{''.join(f'<span class="pill">{esc(x)}</span>' for x in config.get('amar', []))}</p>
      </section>
      <section class="panel">
        <h3>Estimasi Sumber Dari Tree</h3>
        <div class="stat-strip">
          <div class="stat-cell"><div class="metric">URLs</div><div class="value">{len(sources)}</div></div>
          <div class="stat-cell"><div class="metric">Courts</div><div class="value">{len(courts)}</div></div>
        </div>
        <h3>Kategori Teratas</h3>
        {bars(categories)}
      </section>
    </div>
    <section class="panel">
      <h3>File Config</h3>
      <pre>{esc(json.dumps(config, ensure_ascii=False, indent=2))}</pre>
    </section>
    """
    return layout("config", "Config Filter", content, dataset, datasets)


def runs_page(dataset, rows, datasets, query):
    run_items = list(reversed(rows["summary"]))
    error_items = list(reversed(rows["errors"]))
    pdf_items = list(reversed(rows["pdf_downloads"]))
    extract_items = list(reversed(rows["pdf_extracts"]))

    def render_run(row):
        return (
            "<tr>"
            f"<td>{esc(row.get('finished_at'))}</td>"
            f"<td>{esc(row.get('sources'))}</td>"
            f"<td>{esc(row.get('list'))}</td>"
            f"<td>{esc(row.get('detail'))}</td>"
            f"<td>{esc(row.get('filtered'))}</td>"
            f"<td>{esc(row.get('skipped_existing', 0))}</td>"
            f"<td>{esc(row.get('errors'))}</td>"
            "</tr>"
        )

    def render_error(row):
        return (
            "<tr>"
            f"<td>{esc(row.get('errored_at'))}</td>"
            f"<td>{esc(row.get('stage'))}</td>"
            f"<td>{esc(row.get('error_type'))}</td>"
            f"<td>{esc(row.get('message'))}</td>"
            f"<td><a href='{esc(row.get('url'))}' target='_blank'>url</a></td>"
            "</tr>"
        )

    def render_pdf(row):
        return (
            "<tr>"
            f"<td>{esc(row.get('downloaded_at'))}</td>"
            f"<td>{esc(row.get('nomor'))}</td>"
            f"<td><span class='pill {'' if row.get('status') == 'downloaded' else 'warn'}'>{esc(row.get('status'))}</span></td>"
            f"<td>{esc(row.get('bytes'))}</td>"
            f"<td>{esc(row.get('source_format'))}</td>"
            f"<td>{esc(row.get('error'))}</td>"
            "</tr>"
        )

    def render_extract(row):
        return (
            "<tr>"
            f"<td>{esc(row.get('extracted_at'))}</td>"
            f"<td>{esc(row.get('nomor'))}</td>"
            f"<td><span class='pill {'' if row.get('status') in {'text_extracted', 'gemini_extracted'} else 'warn'}'>{esc(row.get('status'))}</span></td>"
            f"<td>{esc(row.get('pages'))}</td>"
            f"<td>{esc(row.get('text_chars'))}</td>"
            f"<td>{esc(row.get('gemini_model') or '-')}</td>"
            f"<td>{esc(row.get('error'))}</td>"
            "</tr>"
        )

    content = f"""
    {activity_log_panel(rows, limit=18)}
    {paginated_table('/runs', query, 'run', run_items, ['Finished', 'Sources', 'List', 'Detail', 'Filtered', 'Skipped', 'Errors'], render_run, 7, 'Belum ada summary.')}
    <section class="panel">
      <h3>Status Download PDF</h3>
      {paginated_table('/runs', query, 'pdf', pdf_items, ['Waktu', 'Nomor', 'Status', 'Bytes', 'Format', 'Error'], render_pdf, 6, 'Belum ada status download PDF di dataset ini.')}
    </section>
    <section class="panel">
      <h3>Status Ekstraksi PDF</h3>
      {paginated_table('/runs', query, 'extract', extract_items, ['Waktu', 'Nomor', 'Status', 'Halaman', 'Karakter Teks', 'Model', 'Error'], render_extract, 7, 'Belum ada status ekstraksi PDF di dataset ini.')}
    </section>
    <section class="panel">
      <h3>Error Terbaru</h3>
      {paginated_table('/runs', query, 'error', error_items, ['Waktu', 'Stage', 'Tipe', 'Pesan', 'URL'], render_error, 5, 'Belum ada error log di dataset ini.')}
    </section>
    """
    return layout("runs", "Runs & Error", content, dataset, datasets)


def operations_page(dataset, rows, datasets):
    content = """
    <section class="panel">
      <h3>Run Lokal Dengan Browser Challenge Manual</h3>
      <pre>/Applications/Brave\\ Browser.app/Contents/MacOS/Brave\\ Browser \\
  --remote-debugging-port=9223 \\
  --user-data-dir=/private/tmp/putusan-ma-brave-profile \\
  --new-window https://putusan3.mahkamahagung.go.id/direktori.html</pre>
      <pre>python3 -m api.pa_pipeline \\
  --source-strategy round-robin \\
  --max-sources 50 \\
  --max-pages 1 \\
  --limit 150 \\
  --delay 1 \\
  --no-clickhouse \\
  --resume \\
  --cdp-endpoint http://127.0.0.1:9223</pre>
    </section>
    <section class="panel">
      <h3>Test Download PDF</h3>
      <pre>python3 -m api.pa_pdf_download \\
  --input result/pa_pipeline_roundrobin_test/pa_filtered_putusan.jsonl \\
  --output-dir result/pa_pipeline_roundrobin_test \\
  --pdf-dir result/pa_pipeline_roundrobin_test/pdfs \\
  --limit 5 \\
  --delay 1 \\
  --resume \\
  --cdp-endpoint http://127.0.0.1:9223</pre>
    </section>
    <section class="panel">
      <h3>Test Ekstraksi PDF</h3>
      <pre>python3 -m api.pa_pdf_extract \\
  --dataset-dir result/pa_pipeline_roundrobin_test \\
  --limit 5 \\
  --resume</pre>
      <pre>python3 -m api.pa_pdf_extract \\
  --dataset-dir result/pa_pipeline_roundrobin_test \\
  --limit 5 \\
  --resume \\
  --use-gemini</pre>
      <p class="muted">Command pertama hanya membaca teks dari PDF. Command kedua memakai Gemini dan membutuhkan GEMINI_API_KEY di .env.</p>
    </section>
    <section class="panel">
      <h3>Run Dashboard</h3>
      <pre>python3 -m dashboard.app --port 8010</pre>
    </section>
    <section class="panel">
      <h3>Urutan Operasional</h3>
      <p><span class="pill">1. Validasi CSV</span><span class="pill">2. Naikkan batch</span><span class="pill">3. Aktifkan ClickHouse</span><span class="pill">4. Airflow manual</span><span class="pill">5. PDF extraction</span></p>
    </section>
    """
    return layout("operations", "Operasi Pipeline", content, dataset, datasets)


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def send_html(self, body, status=200):
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def send_file(self, path):
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/download/"):
            parts = [unquote(part) for part in parsed.path.split("/")[2:]]
            if len(parts) != 2:
                self.send_error(404)
                return
            dataset_name, filename = parts
            self.send_file(RESULT_DIR / dataset_name / filename)
            return

        query = parse_qs(parsed.query)
        dataset, datasets = selected_dataset(query)
        rows = dataset_rows(dataset)
        routes = {
            "/": overview_page,
            "/overview": overview_page,
            "/progress": lambda d, r, ds: progress_page(d, r, ds, query),
            "/results": lambda d, r, ds: results_page(d, r, ds, query),
            "/config": config_page,
            "/runs": lambda d, r, ds: runs_page(d, r, ds, query),
            "/operations": operations_page,
        }
        view = routes.get(parsed.path)
        if not view:
            self.send_error(404)
            return
        self.send_html(view(dataset, rows, datasets))


def main():
    parser = argparse.ArgumentParser(description="Local dashboard for PA crawler review")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"Dashboard running at http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
