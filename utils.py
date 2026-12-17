import os
import re
from datetime import datetime, timedelta


def get_cutoff_date(default_days: int = 14) -> datetime:
    """Mengembalikan batas tanggal paling lama yang di-scrape (default 14 hari terakhir)."""
    try:
        days = int(os.environ.get("SCRAPE_LOOKBACK_DAYS", default_days))
    except ValueError:
        days = default_days
    cutoff = datetime.now() - timedelta(days=days)
    return cutoff.replace(hour=0, minute=0, second=0, microsecond=0)


def summarize(text, n=3):
    text = text.replace("\n", " ")
    kalimat = re.split(r'(?<=[.!?]) +', text)
    return " ".join(kalimat[:n])


def keyword(text, daftar_keyword):
    text = text.lower()
    hasil = []
    for k in daftar_keyword:
        k_clean = k.strip().lower()
        if not k_clean:
            continue
        if re.search(rf'\b{re.escape(k_clean)}\b', text):
            hasil.append(k)
    return ", ".join(sorted(set(hasil)))
