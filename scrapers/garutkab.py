import json
import re
import time
import requests
import trafilatura
from datetime import datetime

from utils import summarize, keyword, get_cutoff_date

BASE_API = "https://api.garutkab.go.id/api/news"
WEB_URL = "https://www.garutkab.go.id/berita/"
MAX_PAGES = 30

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/138.0 Safari/537.36"
    )
}

MONTH = {
    "Januari": "01",
    "Februari": "02",
    "Maret": "03",
    "April": "04",
    "Mei": "05",
    "Juni": "06",
    "Juli": "07",
    "Agustus": "08",
    "September": "09",
    "Oktober": "10",
    "November": "11",
    "Desember": "12",
}


def parse_date(text: str) -> str:
    """
    Mengubah:
    Kamis, 20 Februari 2025
    menjadi:
    2025-02-20
    """
    if not text:
        return ""

    pattern = (
        r"(?:Senin|Selasa|Rabu|Kamis|Jumat|Sabtu|Minggu)?,?\s*"
        r"(\d{1,2})\s+"
        r"(Januari|Februari|Maret|April|Mei|Juni|Juli|Agustus|September|Oktober|November|Desember)\s+"
        r"(\d{4})"
    )

    m = re.search(pattern, text)
    if not m:
        return ""

    hari, bulan, tahun = m.groups()
    return f"{tahun}-{MONTH[bulan]}-{int(hari):02d}"


def scrape(daftar_keyword, url_existing):
    hasil = []
    visited = set()
    page = 1
    stop_scraping = False
    cutoff_date = get_cutoff_date()

    while not stop_scraping and page <= MAX_PAGES:
        print(f"Mengambil Garutkab halaman {page}...")
        url_api = f"{BASE_API}?page={page}"

        try:
            r = requests.get(url_api, headers=HEADERS, timeout=30)
            if r.status_code != 200:
                print(f"API Garutkab error dengan status: {r.status_code}")
                break

            data_json = r.json()
            items = data_json.get("data", [])

            if not items:
                print("Sudah tidak ada artikel Garutkab. Berhenti.")
                break

            for item in items:
                slug = item.get("slug", "")
                if not slug:
                    continue

                href = f"{WEB_URL}{slug}"
                tanggal_str = parse_date(item.get("created", ""))

                # Cek batas waktu lebih awal (sebelum skip url_existing agar langsung berhenti)
                if tanggal_str:
                    try:
                        date_obj = datetime.strptime(tanggal_str, "%Y-%m-%d")
                        if date_obj < cutoff_date:
                            stop_scraping = True
                            print(f"\nBatas waktu ({cutoff_date.strftime('%Y-%m-%d')}) tercapai pada artikel tgl {tanggal_str}. Selesai.")
                            break
                    except ValueError:
                        pass

                if href in url_existing or href in visited:
                    continue
                visited.add(href)

                downloaded = trafilatura.fetch_url(href)
                if downloaded is None:
                    resp_detail = requests.get(href, headers=HEADERS, timeout=30)
                    if resp_detail.status_code == 200:
                        downloaded = resp_detail.text
                    else:
                        continue

                extracted = trafilatura.extract(
                    downloaded,
                    output_format="json",
                    with_metadata=True,
                )

                if extracted is None:
                    continue

                art_data = json.loads(extracted)
                isi = art_data.get("text", "")
                judul = item.get("title") or art_data.get("title", "")

                if not tanggal_str:
                    tanggal_str = parse_date(downloaded) or art_data.get("date", "")
                    if tanggal_str:
                        try:
                            date_obj = datetime.strptime(tanggal_str[:10], "%Y-%m-%d")
                            if date_obj < cutoff_date:
                                stop_scraping = True
                                print(f"\nBatas waktu ({cutoff_date.strftime('%Y-%m-%d')}) tercapai pada artikel tgl {tanggal_str}. Selesai.")
                                break
                        except ValueError:
                            pass

                kw = keyword(isi, daftar_keyword)
                if not kw:
                    continue

                hasil.append(
                    {
                        "tanggal": tanggal_str[:10] if tanggal_str else "",
                        "url": href,
                        "judul_berita": judul,
                        "isi_berita": isi,
                        "ringkasan": summarize(isi),
                        "keyword_ekonomi": kw,
                        "sumber": "Garutkab",
                    }
                )
                print(f"✓ Dapat [{tanggal_str}]: {judul[:50]}...")

        except Exception as e:
            print(f"Gagal memproses Garutkab halaman {page}: {e}")
            break

        if stop_scraping:
            break

        page += 1
        time.sleep(1)

    return hasil