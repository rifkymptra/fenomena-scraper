import json
import re
import time
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import trafilatura
from bs4 import BeautifulSoup
from datetime import datetime

from utils import summarize, keyword, get_cutoff_date

BASE_URL = "https://radargarut.id"
MAX_PAGES = 30

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/138.0 Safari/537.36"
    ),
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}

ARTICLE_URL_PATTERN = re.compile(r"^https://radargarut\.id/(\d{4})/(\d{2})/(\d{2})/[a-zA-Z0-9\-]+/?$")


def build_session():
    session = requests.Session()
    session.headers.update(HEADERS)
    retry = Retry(
        total=3,
        connect=3,
        read=2,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def parse_date_from_url(url: str) -> str:
    """Mengekstrak tanggal YYYY-MM-DD dari pola URL Radar Garut (/YYYY/MM/DD/slug/)."""
    m = ARTICLE_URL_PATTERN.match(url)
    if m:
        tahun, bulan, hari = m.groups()
        return f"{tahun}-{bulan}-{hari}"
    return ""


def scrape(daftar_keyword, url_existing):
    hasil = []
    seen_on_pages = set()
    page = 1
    stop_scraping = False
    cutoff_date = get_cutoff_date()
    consecutive_existing_pages = 0
    session = build_session()

    while not stop_scraping and page <= MAX_PAGES:
        print(f"Mengambil Radar Garut halaman {page}...")
        url_page = f"{BASE_URL}/" if page == 1 else f"{BASE_URL}/page/{page}/"

        try:
            r = session.get(url_page, timeout=25)
            if r.status_code != 200:
                print(f"Berhenti: Halaman Radar Garut error (Status: {r.status_code}).")
                break

            soup = BeautifulSoup(r.text, "html.parser")

            # Kumpulkan tautan artikel unik pada halaman ini (abaikan duplikat widget sidebar antar halaman)
            page_links = []
            for a in soup.find_all("a", href=True):
                href = a["href"].split("#")[0].split("?")[0].strip()
                if not ARTICLE_URL_PATTERN.match(href):
                    continue
                if not href.endswith("/"):
                    href = f"{href}/"
                if href in seen_on_pages:
                    continue
                seen_on_pages.add(href)
                page_links.append(href)

            if not page_links:
                print("Tidak ada artikel baru ditemukan di halaman Radar Garut ini. Selesai.")
                break

            artikel_lama_di_halaman_ini = 0
            new_links_to_fetch = []

            for href in page_links:
                tanggal_str = parse_date_from_url(href)
                if tanggal_str:
                    try:
                        date_obj = datetime.strptime(tanggal_str, "%Y-%m-%d")
                        if date_obj < cutoff_date:
                            artikel_lama_di_halaman_ini += 1
                            continue
                    except ValueError:
                        pass

                # Cek deduplikasi dengan dan tanpa trailing slash agar konsisten
                if href in url_existing or href.rstrip("/") in url_existing:
                    continue

                new_links_to_fetch.append((href, tanggal_str))

            if artikel_lama_di_halaman_ini >= 3:
                stop_scraping = True

            if not new_links_to_fetch and not stop_scraping:
                consecutive_existing_pages += 1
                if consecutive_existing_pages >= 3:
                    print("3 halaman Radar Garut berturut-turut sudah ada di database. Berhenti.")
                    break
            elif new_links_to_fetch:
                consecutive_existing_pages = 0

            for href, tanggal_str in new_links_to_fetch:
                time.sleep(0.5)

                downloaded = trafilatura.fetch_url(href)
                if downloaded is None:
                    try:
                        resp_art = session.get(href, timeout=20)
                        if resp_art.status_code == 200:
                            downloaded = resp_art.text
                    except requests.exceptions.RequestException:
                        downloaded = None

                if downloaded is None:
                    continue

                extracted = trafilatura.extract(
                    downloaded,
                    output_format="json",
                    with_metadata=True,
                )

                if extracted is None:
                    continue

                art_data = json.loads(extracted)
                text = art_data.get("text", "")
                judul = art_data.get("title", "")

                if not tanggal_str:
                    tanggal_str = (art_data.get("date", "") or "")[:10]

                if not text:
                    continue

                kw = keyword(text, daftar_keyword)
                if not kw:
                    continue

                hasil.append(
                    {
                        "tanggal": tanggal_str[:10] if tanggal_str else "",
                        "url": href,
                        "judul_berita": judul,
                        "isi_berita": text,
                        "ringkasan": summarize(text),
                        "keyword_ekonomi": kw,
                        "sumber": "Radar Garut",
                    }
                )
                print(f"✓ Dapat [{tanggal_str}]: {judul[:50]}...")

            if stop_scraping:
                print(f"\nBatas waktu ({cutoff_date.strftime('%Y-%m-%d')}) tercapai di Radar Garut. Selesai.")
                break

        except Exception as e:
            print(f"Gagal memproses Radar Garut halaman {page}: {e}")
            break

        page += 1
        time.sleep(1)

    return hasil
