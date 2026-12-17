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

MAX_PAGES = 30

# Menambahkan format singkatan bulan khas Detikcom
MONTH = {
    "Januari": "01", "Februari": "02", "Maret": "03", "April": "04",
    "Mei": "05", "Juni": "06", "Juli": "07", "Agustus": "08",
    "September": "09", "Oktober": "10", "November": "11", "Desember": "12",
    "Jan": "01", "Feb": "02", "Mar": "03", "Apr": "04",
    "Jun": "06", "Jul": "07", "Agu": "08", "Sep": "09",
    "Okt": "10", "Nov": "11", "Des": "12"
}


def build_session(headers):
    """Membuat requests.Session dengan auto-retry untuk error koneksi & 5xx."""
    session = requests.Session()
    session.headers.update(headers)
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


def fetch_page(session, url, timeout=25, retries=2):
    """Mengambil halaman dengan retry tambahan untuk menangani timeout sementara."""
    for attempt in range(retries + 1):
        try:
            return session.get(url, timeout=timeout)
        except requests.exceptions.RequestException as e:
            if attempt < retries:
                wait_sec = (attempt + 1) * 3
                print(f"  ! Timeout/error Detik ({type(e).__name__}), coba ulang {attempt + 1}/{retries} dalam {wait_sec}d...")
                time.sleep(wait_sec)
            else:
                raise


def parse_date_detik(html_text):
    """Mengekstrak tanggal dari HTML Detik dengan antisipasi singkatan bulan."""
    pattern = r"(\d{1,2})\s+(Januari|Februari|Maret|April|Mei|Juni|Juli|Agustus|September|Oktober|November|Desember|Jan|Feb|Mar|Apr|Jun|Jul|Agu|Sep|Okt|Nov|Des)\s+(\d{4})"
    m = re.search(pattern, html_text)
    if m:
        hari, bulan, tahun = m.groups()
        return f"{tahun}-{MONTH[bulan]}-{int(hari):02d}"
    return ""


def scrape(daftar_keyword, url_existing):
    hasil = []
    visited = set()
    page = 1
    stop_scraping = False
    cutoff_date = get_cutoff_date()
    consecutive_existing_pages = 0

    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/138.0 Safari/537.36"
        ),
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    session = build_session(HEADERS)

    while not stop_scraping and page <= MAX_PAGES:
        print(f"Mengambil Detik halaman {page}...")

        # Paginasi sesuai parameter yang kamu temukan
        url_tag = f"https://www.detik.com/tag/garut/?sortby=time&page={page}"

        try:
            r = fetch_page(session, url_tag, timeout=25, retries=2)

            if r.status_code != 200:
                print(f"Berhenti: Status {r.status_code}")
                break

            soup = BeautifulSoup(r.text, "html.parser")

            all_article_links = []
            links = []

            # Detik biasanya membungkus daftar berita dalam tag <article>
            for article in soup.find_all("article"):
                a_tag = article.find("a", href=True)
                if a_tag:
                    href = a_tag["href"]
                    if "detik.com" in href:
                        all_article_links.append(href)
                        if href not in url_existing and href not in visited:
                            links.append(href)
                            visited.add(href)

            # Fallback jika struktur <article> tidak ada, cari ciri khas URL Detik (-d-123456)
            if not all_article_links:
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    if "-d-" in href and "/tag/" not in href:
                        all_article_links.append(href)
                        if href not in url_existing and href not in visited:
                            links.append(href)
                            visited.add(href)

            if not all_article_links:
                print("Tidak ada tautan berita di halaman ini. Selesai.")
                break

            if not links:
                consecutive_existing_pages += 1
                if consecutive_existing_pages >= 3:
                    print("3 halaman Detik berturut-turut sudah ada di database. Berhenti.")
                    break
                page += 1
                time.sleep(1)
                continue
            else:
                consecutive_existing_pages = 0

            artikel_lama_di_halaman_ini = 0
            artikel_ekonomi_didapat = 0

            for url in links:
                # Jeda 1 detik agar tidak diblokir server Detik
                time.sleep(1)

                downloaded = trafilatura.fetch_url(url)
                if downloaded is None:
                    try:
                        resp_art = fetch_page(session, url, timeout=20, retries=1)
                        if resp_art.status_code == 200:
                            downloaded = resp_art.text
                    except requests.exceptions.RequestException:
                        downloaded = None
                if downloaded is None:
                    continue

                tanggal_str = parse_date_detik(downloaded)

                extracted = trafilatura.extract(
                    downloaded,
                    output_format="json",
                    with_metadata=True
                )

                if extracted is None:
                    continue

                art_data = json.loads(extracted)
                text = art_data.get("text", "")

                if not tanggal_str:
                    tanggal_str = art_data.get("date", "")

                # Cek batas waktu
                if tanggal_str:
                    try:
                        date_obj = datetime.strptime(tanggal_str[:10], "%Y-%m-%d")
                        if date_obj < cutoff_date:
                            artikel_lama_di_halaman_ini += 1
                            continue
                    except ValueError:
                        pass

                # Filter Keyword Ekonomi
                kw = keyword(text, daftar_keyword)
                if not kw:
                    continue

                artikel_ekonomi_didapat += 1
                hasil.append({
                    "tanggal": tanggal_str[:10] if tanggal_str else "",
                    "url": url,
                    "judul_berita": art_data.get("title", ""),
                    "isi_berita": text,
                    "ringkasan": summarize(text),
                    "keyword_ekonomi": kw,
                    "sumber": "Detik"
                })
                print(f"  ✓ Dapat [{tanggal_str[:10] if tanggal_str else 'N/A'}]: {art_data.get('title', url)[:40]}...")

            print(f"--> Laporan Halaman {page}: Mengecek {len(links)} link baru, dapat {artikel_ekonomi_didapat} artikel ekonomi, {artikel_lama_di_halaman_ini} artikel kedaluwarsa.")

            # Berhenti jika mayoritas (3 atau lebih) artikel di halaman ini sudah lama
            if artikel_lama_di_halaman_ini >= 3:
                stop_scraping = True
                print(f"\nBatas kedaluwarsa ({cutoff_date.strftime('%Y-%m-%d')}) tercapai. Berhenti memproses Detik.")
                break

        except requests.exceptions.Timeout:
            print(f"\nKoneksi Timeout di halaman {page}! Menghentikan scraping Detik dengan aman.")
            break
        except Exception as e:
            print(f"\nGagal memproses halaman {page}: {e}")
            break

        if stop_scraping:
            break

        page += 1

        # Jeda 2 detik antar halaman
        time.sleep(2)

    return hasil