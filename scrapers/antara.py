import json
import re
import requests
import trafilatura
from bs4 import BeautifulSoup
from datetime import datetime

from utils import summarize, keyword, get_cutoff_date

MAX_PAGES = 30

# Dictionary untuk mengubah teks bulan menjadi angka
MONTH = {
    "Januari": "01", "Februari": "02", "Maret": "03", "April": "04",
    "Mei": "05", "Juni": "06", "Juli": "07", "Agustus": "08",
    "September": "09", "Oktober": "10", "November": "11", "Desember": "12"
}


def parse_date_antara(html_text):
    """Mengekstrak tanggal manual dari HTML mentah Antara Jabar."""
    # Mencari pola seperti: 1 Oktober 2025
    pattern = r"(\d{1,2})\s+(Januari|Februari|Maret|April|Mei|Juni|Juli|Agustus|September|Oktober|November|Desember)\s+(\d{4})"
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
        )
    }

    while not stop_scraping and page <= MAX_PAGES:
        print(f"Mengambil Antara Jabar halaman {page}...")

        if page == 1:
            url_tag = "https://jabar.antaranews.com/tag/garut"
        else:
            url_tag = f"https://jabar.antaranews.com/tag/garut/{page}"

        try:
            r = requests.get(url_tag, headers=HEADERS, timeout=30)

            if r.status_code != 200:
                print(f"Berhenti: Halaman tidak ditemukan atau error (Status: {r.status_code}).")
                break

            soup = BeautifulSoup(r.text, "html.parser")

            all_berita_links = []
            links = []
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "/berita/" not in href:
                    continue
                if href.startswith("/"):
                    href = f"https://jabar.antaranews.com{href}"
                all_berita_links.append(href)
                if href in url_existing or href in visited:
                    continue
                links.append(href)
                visited.add(href)

            if not all_berita_links:
                print("Tidak ada tautan berita di halaman ini. Selesai.")
                break

            if not links:
                consecutive_existing_pages += 1
                if consecutive_existing_pages >= 3:
                    print("3 halaman Antara Jabar berturut-turut sudah ada di database. Berhenti.")
                    break
                page += 1
                continue
            else:
                consecutive_existing_pages = 0

            artikel_lama_di_halaman_ini = 0

            for url in links:
                downloaded = trafilatura.fetch_url(url)
                if downloaded is None:
                    continue

                # --- MENGAMBIL TANGGAL SECARA MANUAL ---
                tanggal_str = parse_date_antara(downloaded)

                extracted = trafilatura.extract(
                    downloaded,
                    output_format="json",
                    with_metadata=True
                )

                if extracted is None:
                    continue

                art_data = json.loads(extracted)
                text = art_data.get("text", "")

                # Jika Regex gagal, baru gunakan bawaan trafilatura
                if not tanggal_str:
                    tanggal_str = art_data.get("date", "")

                # --- PENGECEKAN BATAS WAKTU SEBELUM FILTER KEYWORD ---
                if tanggal_str:
                    try:
                        date_obj = datetime.strptime(tanggal_str[:10], "%Y-%m-%d")
                        if date_obj < cutoff_date:
                            artikel_lama_di_halaman_ini += 1
                            continue
                    except ValueError:
                        pass

                kw = keyword(text, daftar_keyword)
                if not kw:
                    continue

                hasil.append({
                    "tanggal": tanggal_str[:10] if tanggal_str else "",
                    "url": url,
                    "judul_berita": art_data.get("title", ""),
                    "isi_berita": text,
                    "ringkasan": summarize(text),
                    "keyword_ekonomi": kw,
                    "sumber": "Antara Jabar"
                })
                print(f"✓ Dapat [{tanggal_str}]: {art_data.get('title', url)[:50]}...")

            if artikel_lama_di_halaman_ini >= 3:
                stop_scraping = True
                print(f"\nBatas waktu ({cutoff_date.strftime('%Y-%m-%d')}) tercapai di Antara Jabar. Selesai.")

        except Exception as e:
            print(f"Gagal memproses halaman {page}: {e}")
            break

        if stop_scraping:
            break

        page += 1

    return hasil