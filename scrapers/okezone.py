import json
import re
import time
import requests
import trafilatura
from bs4 import BeautifulSoup
from datetime import datetime

from utils import summarize, keyword, get_cutoff_date

# Endpoint loaddata Okezone (versi terbaru dari searchsphinx/loaddata pada OkezoneScraper)
BASE_SEARCH_URL = "https://search.okezone.com/loaddata/article/garut"
MAX_PAGES = 30

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/138.0 Safari/537.36"
    )
}

MONTH = {
    "Januari": "01", "Februari": "02", "Maret": "03", "April": "04",
    "Mei": "05", "Juni": "06", "Juli": "07", "Agustus": "08",
    "September": "09", "Oktober": "10", "November": "11", "Desember": "12",
    "January": "01", "February": "02", "March": "03", "May": "05",
    "June": "06", "July": "07", "August": "08", "October": "10", "December": "12",
    "Jan": "01", "Feb": "02", "Mar": "03", "Apr": "04",
    "Jun": "06", "Jul": "07", "Agu": "08", "Aug": "08", "Sep": "09",
    "Okt": "10", "Oct": "10", "Nov": "11", "Des": "12", "Dec": "12",
}


def parse_date_okezone(text: str, url: str = "") -> str:
    """Mengekstrak tanggal format YYYY-MM-DD dari teks tanggal Okezone atau URL /read/YYYY/MM/DD/."""
    if text:
        pattern = (
            r"(\d{1,2})\s+"
            r"(Januari|Februari|Maret|April|Mei|Juni|Juli|Agustus|September|Oktober|November|Desember|"
            r"January|February|March|May|June|July|August|October|December|"
            r"Jan|Feb|Mar|Apr|Jun|Jul|Agu|Aug|Sep|Okt|Oct|Nov|Des|Dec)\s+"
            r"(\d{4})"
        )
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            hari, bulan_raw, tahun = m.groups()
            bulan_key = bulan_raw.capitalize()
            if bulan_key in MONTH:
                return f"{tahun}-{MONTH[bulan_key]}-{int(hari):02d}"

    if url:
        m_url = re.search(r"/read/(\d{4})/(\d{2})/(\d{2})/", url)
        if m_url:
            tahun, bulan, hari = m_url.groups()
            return f"{tahun}-{bulan}-{hari}"

    return ""


def extract_body_fallback(html_text: str) -> str:
    """Fallback ekstraksi isi berita menggunakan struktur DOM Okezone (c-detail / contentx)."""
    soup = BeautifulSoup(html_text, "html.parser")
    container = soup.select_one("div.c-detail.read") or soup.select_one("div#contentx.read")
    if not container:
        return ""

    # Hapus elemen sisipan 'Baca Juga' agar tidak mengotori teks berita
    for baca_juga in container.select("#baca-juga, .baca-juga"):
        baca_juga.decompose()

    paragraphs = [p.get_text(" ", strip=True) for p in container.find_all("p")]
    return "\n".join(p for p in paragraphs if p)


def scrape(daftar_keyword, url_existing):
    hasil = []
    visited = set()
    page = 1
    stop_scraping = False
    cutoff_date = get_cutoff_date()

    while not stop_scraping and page <= MAX_PAGES:
        print(f"Mengambil Okezone halaman {page}...")
        url_page = f"{BASE_SEARCH_URL}/{page}"

        try:
            r = requests.get(url_page, headers=HEADERS, timeout=30)
            if r.status_code != 200 or not r.text.strip():
                print(f"Berhenti: Halaman Okezone kosong atau error (Status: {r.status_code}).")
                break

            soup = BeautifulSoup(r.text, "html.parser")
            cards = soup.select("div.group-brt-terkini")

            # Fallback ke selector lama OkezoneScraper (div.title a) jika struktur kartu berubah
            if not cards:
                cards = soup.select("div.title")

            if not cards:
                print("Tidak ada artikel Okezone ditemukan di halaman ini. Selesai.")
                break

            for card in cards:
                a_tag = (
                    card.select_one("a.desc-text")
                    or card.select_one("figure a[href]")
                    or card.find("a", href=True)
                )
                if not a_tag:
                    continue

                href = a_tag["href"].strip()
                if not href or "/read/" not in href:
                    continue

                judul_awal = card.get("data-title") or a_tag.get_text(" ", strip=True)
                published_raw = card.get("data-published", "")
                if not published_raw:
                    time_el = card.select_one(".time-text")
                    if time_el:
                        published_raw = time_el.get_text(" ", strip=True)

                tanggal_str = parse_date_okezone(published_raw, href)

                # Cek batas waktu lebih awal (sebelum skip url_existing agar langsung berhenti)
                if tanggal_str:
                    try:
                        date_obj = datetime.strptime(tanggal_str, "%Y-%m-%d")
                        if date_obj < cutoff_date:
                            stop_scraping = True
                            print(f"\nBatas waktu ({cutoff_date.strftime('%Y-%m-%d')}) tercapai pada artikel Okezone tgl {tanggal_str}. Selesai.")
                            break
                    except ValueError:
                        pass

                if href in url_existing or href in visited:
                    continue
                visited.add(href)

                time.sleep(1)

                downloaded = trafilatura.fetch_url(href)
                if downloaded is None:
                    resp_detail = requests.get(href, headers=HEADERS, timeout=30)
                    if resp_detail.status_code == 200:
                        downloaded = resp_detail.text
                    else:
                        continue

                text = ""
                judul = judul_awal

                extracted = trafilatura.extract(
                    downloaded,
                    output_format="json",
                    with_metadata=True,
                )

                if extracted:
                    art_data = json.loads(extracted)
                    text = art_data.get("text", "")
                    judul = judul or art_data.get("title", "")
                    if not tanggal_str:
                        tanggal_str = (art_data.get("date", "") or "")[:10]

                if not text:
                    text = extract_body_fallback(downloaded)

                if not tanggal_str:
                    tanggal_str = parse_date_okezone(downloaded, href)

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
                        "sumber": "Okezone",
                    }
                )
                print(f"✓ Dapat [{tanggal_str}]: {judul[:50]}...")

        except Exception as e:
            print(f"Gagal memproses Okezone halaman {page}: {e}")
            break

        if stop_scraping:
            break

        page += 1
        time.sleep(1)

    return hasil
