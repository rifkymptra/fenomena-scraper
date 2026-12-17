import os
import json
import time
from supabase import create_client, Client
from google import genai
from google.genai import types

from scrapers.infogarut import scrape as infogarut
from scrapers.antara import scrape as antara
from scrapers.detik import scrape as detik
from scrapers.garutkab import scrape as garutkab
from scrapers.okezone import scrape as okezone
from utils import get_cutoff_date

# --- KREDENSIAL ---
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

if not SUPABASE_URL or not SUPABASE_KEY or not GEMINI_API_KEY:
    raise ValueError("Kredensial Supabase atau Gemini tidak ditemukan!")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
ai_client = genai.Client(api_key=GEMINI_API_KEY)

# Model utama terbaru (Free Tier) + fallback jika kuota harian model utama habis
MODEL_CANDIDATES = ["gemini-3.8-flash", "gemini-3.6-flash"]


def ambil_semua_url_existing():
    """Mengambil seluruh URL dari tabel fenomena_ekonomi dengan paginasi (bebas limit 1000 baris Supabase)."""
    url_existing = set()
    page_size = 1000
    offset = 0

    while True:
        try:
            res = (
                supabase.table("fenomena_ekonomi")
                .select("url")
                .range(offset, offset + page_size - 1)
                .execute()
            )
            rows = res.data or []
            for item in rows:
                if item.get("url"):
                    url_existing.add(item["url"])
            if len(rows) < page_size:
                break
            offset += page_size
        except Exception as e:
            print(f"Gagal ambil url_existing pada offset {offset}: {e}")
            break

    return url_existing


def simpan_ke_supabase(daftar_artikel):
    """Menyimpan daftar artikel ke Supabase dan mengembalikan jumlah yang berhasil masuk."""
    berhasil = 0
    for item in daftar_artikel:
        try:
            supabase.table("fenomena_ekonomi").insert(item).execute()
            berhasil += 1
        except Exception as e:
            msg = str(e)
            if "duplicate key" not in msg.lower() and "23505" not in msg:
                print(f"  ! Gagal simpan ({item.get('url', '')[:50]}): {msg[:120]}")
    return berhasil


def analisis_batch(chunk_berita, teks_keyword, model_name="gemini-3.8-flash"):
    """Mengirim berita sekaligus ke AI menggunakan nomor urut sebagai ID sementara."""

    daftar_teks = []
    # Menggunakan enumerate untuk memberikan nomor indeks (0, 1, 2, dst)
    for i, b in enumerate(chunk_berita):
        teks_potong = b['isi_berita'][:1500].replace('\n', ' ')
        daftar_teks.append({"id": i, "teks": f"Judul: {b['judul_berita']} | Isi: {teks_potong}"})

    prompt = f"""
    Kamu adalah analis data Badan Pusat Statistik (BPS) yang melakukan pengumpulan fenomena untuk mendukung penyusunan PDRB. Analisis {len(chunk_berita)} artikel berita Garut berikut.
    Tugas untuk masing-masing artikel:
    1. Cek relevansi (Apakah artikel ini BENAR-BENAR membahas konteks dari salah satu kata kunci berikut: {teks_keyword}?). Jawab false jika ini hanya berita kriminal, kecelakaan, olahraga, hiburan, atau tidak nyambung dengan konteks ekonomi/kata kunci tersebut meskipun kebetulan ada katanya.
    2. Buat ringkasan 2 kalimat yang padat dan informatif.
    3. Tentukan sentimen (Positif, Negatif, atau Netral).

    Output WAJIB berupa JSON Array murni, contoh format:
    [
      {{"id": 0, "relevan": true, "ringkasan": "Ringkasan...", "sentimen": "Positif"}},
      {{"id": 1, "relevan": false, "ringkasan": "", "sentimen": "Netral"}}
    ]

    Daftar Artikel (JSON):
    {json.dumps(daftar_teks, ensure_ascii=False)}
    """

    try:
        response = ai_client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
            ),
        )
        result_text = (response.text or "").replace("```json", "").replace("```", "").strip()
        parsed = json.loads(result_text)
        return parsed if isinstance(parsed, list) else []
    except Exception as e:
        print(f"Error AI ({model_name}): {e}")
        return []


def main():
    cutoff = get_cutoff_date()
    print(f"--- MEMULAI PROSES SCRAPING HARIAN (Batas tanggal: >= {cutoff.strftime('%Y-%m-%d')}) ---")

    # 1. AMBIL KEYWORD & JADIKAN STRING
    try:
        res_kw = supabase.table('pengaturan_keyword').select('kata_kunci').eq('is_active', True).execute()
        daftar_keyword = [item['kata_kunci'] for item in res_kw.data]
        if not daftar_keyword:
            print("Tidak ada keyword aktif di database!")
            return
        teks_keyword = ", ".join(daftar_keyword)
        print(f"Menggunakan acuan {len(daftar_keyword)} kata kunci: {teks_keyword}")
    except Exception as e:
        print(f"Gagal ambil keyword: {e}")
        return

    # 2. AMBIL SEMUA URL EXISTING UNTUK DEDUPLIKASI (DENGAN PAGINASI)
    url_existing = ambil_semua_url_existing()
    print(f"Total URL existing di database: {len(url_existing)}")

    # 3. PROSES SCRAPING
    berita = []
    print("\nMenjalankan scraper...")
    berita.extend(infogarut(daftar_keyword, url_existing))
    berita.extend(antara(daftar_keyword, url_existing))
    berita.extend(detik(daftar_keyword, url_existing))
    berita.extend(garutkab(daftar_keyword, url_existing))
    berita.extend(okezone(daftar_keyword, url_existing))

    if not berita:
        print("Tidak ada berita baru yang relevan hari ini.")
        return

    # Deduplikasi internal & filter ulang terhadap url_existing
    berita_unik_dict = {
        item['url']: item for item in berita if item['url'] not in url_existing
    }
    berita_mentah = list(berita_unik_dict.values())

    if not berita_mentah:
        print("Semua berita hasil scrape sudah ada di database.")
        return

    # 4. FASE KECERDASAN BUATAN (AI BATCHING) + SIMPAN PER BATCH
    print(f"\nMemproses {len(berita_mentah)} berita baru dengan AI...")
    batch_size = 15
    total_berita_masuk = 0

    for i in range(0, len(berita_mentah), batch_size):
        chunk = berita_mentah[i:i + batch_size]
        print(f"\nMengirim Batch {i+1} sampai {i+len(chunk)} ke Gemini...")

        berhasil = False
        batch_siap_simpan = []

        for model_name in MODEL_CANDIDATES:
            for percobaan in range(2):
                hasil_ai = analisis_batch(chunk, teks_keyword, model_name=model_name)

                if hasil_ai:
                    berhasil = True
                    for hasil in hasil_ai:
                        idx = hasil.get('id')
                        if isinstance(idx, int) and 0 <= idx < len(chunk):
                            if hasil.get('relevan') is True:
                                artikel = chunk[idx]
                                artikel['ringkasan'] = hasil.get('ringkasan', artikel.get('ringkasan', ''))
                                artikel['sentimen'] = hasil.get('sentimen', 'Netral')
                                batch_siap_simpan.append(artikel)
                                print(f"  ✓ Lolos [{model_name}] | Sentimen {artikel['sentimen']}: {artikel['judul_berita'][:40]}...")
                            else:
                                print("  x Dibuang (Konteks tidak relevan)")
                    break
                else:
                    tunggu = 30 if percobaan == 0 else 45
                    print(f"Gagal dengan {model_name} (Percobaan {percobaan+1}/2). Menunggu {tunggu} detik...")
                    time.sleep(tunggu)

            if berhasil:
                break

        if not berhasil:
            print("Semua model gagal memproses batch ini. Menyimpan sisa berita secara mentah (sentimen Netral)...")
            for artikel in chunk:
                artikel['sentimen'] = 'Netral'
                batch_siap_simpan.append(artikel)

        # 5. SIMPAN LANGSUNG PER BATCH KE DATABASE (INCREMENTAL SAVE)
        if batch_siap_simpan:
            masuk = simpan_ke_supabase(batch_siap_simpan)
            total_berita_masuk += masuk
            print(f"--> Tersimpan {masuk}/{len(batch_siap_simpan)} berita dari batch ini ke Supabase.")

        # Pendinginan ringan antar batch agar aman dari limit RPM Free Tier
        if i + batch_size < len(berita_mentah):
            print("Istirahat 15 detik sebelum batch berikutnya...")
            time.sleep(15)

    print(f"\nSelesai! Total berhasil disimpan: {total_berita_masuk} berita siap diekspor untuk penyusunan PDRB!")


if __name__ == "__main__":
    main()