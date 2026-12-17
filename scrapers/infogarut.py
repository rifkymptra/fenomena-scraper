import json
import requests
import trafilatura
from datetime import datetime

from utils import summarize, keyword, get_cutoff_date

# Menggunakan endpoint API dari hasil inspect network
BASE_API = "https://api.infogarut.id/api/posts"
WEB_URL = "https://www.infogarut.id/posts/"
MAX_PAGES = 30

HEADERS = {
    "User-Agent": "Mozilla/5.0"
}


def scrape(daftar_keyword, url_existing):
    hasil = []
    visited = set()
    page = 1
    stop_scraping = False
    cutoff_date = get_cutoff_date()
    consecutive_existing_pages = 0

    while not stop_scraping and page <= MAX_PAGES:
        print(f"Mengambil InfoGarut halaman {page}...")

        # URL disesuaikan dengan pola dari tab Network
        url = f"{BASE_API}?page={page}&per_page=10&category=berita"

        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            if r.status_code != 200:
                print(f"API error dengan status: {r.status_code}")
                break

            data_json = r.json()

            # API umumnya membungkus list artikel di dalam key 'data'
            items = data_json.get("data", data_json)

            if not items:
                print("Sudah tidak ada artikel. Berhenti.")
                break

            new_links_on_page = 0

            for item in items:
                slug = item.get("slug", "")
                if not slug:
                    continue

                href = f"{WEB_URL}{slug}"

                # Cek batas waktu lebih awal jika API menyediakan tanggal
                api_date_raw = item.get("published_at") or item.get("created_at") or item.get("date") or ""
                if isinstance(api_date_raw, str) and len(api_date_raw) >= 10:
                    try:
                        api_date_obj = datetime.strptime(api_date_raw[:10], "%Y-%m-%d")
                        if api_date_obj < cutoff_date:
                            stop_scraping = True
                            print(f"\nBatas waktu ({cutoff_date.strftime('%Y-%m-%d')}) tercapai. Selesai.")
                            break
                    except ValueError:
                        pass

                if href in url_existing or href in visited:
                    continue
                visited.add(href)
                new_links_on_page += 1

                # Ekstrak konten menggunakan Trafilatura
                downloaded = trafilatura.fetch_url(href)
                if downloaded is None:
                    continue

                extracted = trafilatura.extract(
                    downloaded,
                    output_format="json",
                    with_metadata=True
                )

                if extracted is None:
                    continue

                art_data = json.loads(extracted)
                text = art_data.get("text", "")
                tanggal_str = art_data.get("date", "")  # Format standar: YYYY-MM-DD

                # 1. Cek Batas Waktu SEBELUM filter keyword
                if tanggal_str:
                    try:
                        date_obj = datetime.strptime(tanggal_str[:10], "%Y-%m-%d")
                        if date_obj < cutoff_date:
                            stop_scraping = True
                            print(f"\nBatas waktu ({cutoff_date.strftime('%Y-%m-%d')}) tercapai. Selesai.")
                            break
                    except ValueError:
                        pass

                # 2. Terapkan Filter Keyword
                kw = keyword(text, daftar_keyword)
                if not kw:
                    continue  # Lewati jika tidak ada keyword ekonomi

                hasil.append({
                    "tanggal": tanggal_str[:10] if tanggal_str else "",
                    "url": href,
                    "judul_berita": art_data.get("title", ""),
                    "isi_berita": text,
                    "ringkasan": summarize(text),
                    "keyword_ekonomi": kw,
                    "sumber": "InfoGarut"
                })
                print(f"✓ Dapat: {art_data.get('title', href)}")

            if not stop_scraping:
                if new_links_on_page == 0:
                    consecutive_existing_pages += 1
                    if consecutive_existing_pages >= 3:
                        print("3 halaman InfoGarut berturut-turut sudah ada di database. Berhenti.")
                        break
                else:
                    consecutive_existing_pages = 0

        except Exception as e:
            print(f"Gagal memproses halaman {page}: {e}")
            break

        page += 1

    return hasil