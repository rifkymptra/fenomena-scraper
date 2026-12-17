import os
import json
import time
from supabase import create_client, Client
from google import genai
from google.genai import types

# Ambil kredensial dari environment variables (set di terminal sebelum menjalankan)
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

if not SUPABASE_URL or not SUPABASE_KEY or not GEMINI_API_KEY:
    raise ValueError(
        "Kredensial tidak ditemukan! Set environment variable SUPABASE_URL, SUPABASE_KEY, dan GEMINI_API_KEY terlebih dahulu."
    )

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
ai_client = genai.Client(
    api_key=GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=90_000),
)

MODEL_CANDIDATES = ["gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]


def ambil_berita_belum_dianalisis():
    """Mengambil semua berita dengan is_analyzed = False menggunakan paginasi."""
    semua_berita = []
    page_size = 1000
    offset = 0

    while True:
        res = (
            supabase.table("fenomena_ekonomi")
            .select("id, judul_berita, isi_berita")
            .eq("is_analyzed", False)
            .range(offset, offset + page_size - 1)
            .execute()
        )
        rows = res.data or []
        semua_berita.extend(rows)
        if len(rows) < page_size:
            break
        offset += page_size

    return semua_berita


def proses_borongan(chunk_berita, teks_keyword, model_name="gemini-3.6-flash"):
    """Mengirim berita sekaligus ke AI dengan keyword dinamis."""

    daftar_teks = []
    for b in chunk_berita:
        teks_potong = (b.get("isi_berita") or "")[:1500].replace("\n", " ")
        daftar_teks.append({"id": b["id"], "teks": f"Judul: {b['judul_berita']} | Isi: {teks_potong}"})

    prompt = f"""
    Kamu adalah analis data Badan Pusat Statistik (BPS) yang melakukan pengumpulan fenomena untuk mendukung penyusunan PDRB. Analisis {len(chunk_berita)} artikel berita Garut berikut.
    Tugas untuk masing-masing artikel:
    1. Cek relevansi (Apakah artikel ini BENAR-BENAR membahas konteks dari salah satu kata kunci berikut: {teks_keyword}?). Jawab false jika ini hanya berita kriminal, kecelakaan, olahraga, hiburan, atau tidak nyambung dengan konteks ekonomi/kata kunci tersebut meskipun kebetulan ada katanya.
    2. Buat ringkasan 2 kalimat yang padat dan informatif.
    3. Tentukan sentimen (Positif, Negatif, atau Netral).

    Output WAJIB berupa JSON Array murni, contoh format:
    [
      {{"id": 123, "relevan": true, "ringkasan": "Ringkasan...", "sentimen": "Positif"}},
      {{"id": 124, "relevan": false, "ringkasan": "", "sentimen": "Netral"}}
    ]

    Daftar Artikel (JSON):
    {json.dumps(daftar_teks, ensure_ascii=False)}
    """

    try:
        config_kwargs = {"response_mime_type": "application/json"}
        if hasattr(types, "ThinkingConfig"):
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="minimal")

        response = ai_client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        result_text = (response.text or "").replace("```json", "").replace("```", "").strip()
        parsed = json.loads(result_text)
        return (parsed if isinstance(parsed, list) else []), ""
    except Exception as e:
        err_msg = str(e)
        print(f"Error AI ({model_name}): {err_msg}", flush=True)
        return [], err_msg


def main():
    print("--- MEMULAI PEMBERSIHAN DATA BACKLOG (is_analyzed = False) ---", flush=True)

    # --- AMBIL KEYWORD DARI DATABASE ---
    try:
        res_kw = supabase.table("pengaturan_keyword").select("kata_kunci").eq("is_active", True).execute()
        daftar_keyword = [item["kata_kunci"] for item in res_kw.data]
        if not daftar_keyword:
            print("Tidak ada keyword aktif di database!", flush=True)
            return
        teks_keyword = ", ".join(daftar_keyword)
        print(f"Menggunakan acuan {len(daftar_keyword)} kata kunci: {teks_keyword}", flush=True)
    except Exception as e:
        print(f"Gagal ambil keyword: {e}", flush=True)
        return

    try:
        berita_mentah = ambil_berita_belum_dianalisis()
    except Exception as e:
        print(f"Gagal mengambil backlog (pastikan kolom 'is_analyzed' sudah dibuat di Supabase): {e}", flush=True)
        return

    if not berita_mentah:
        print("Semua data sudah bersih dan teranalisis AI!", flush=True)
        return

    print(f"Ditemukan {len(berita_mentah)} berita yang belum dianalisis AI.", flush=True)

    batch_size = 15

    for i in range(0, len(berita_mentah), batch_size):
        chunk = berita_mentah[i:i + batch_size]
        print(f"\nMengirim Batch {i+1} sampai {i+len(chunk)} ke Gemini...", flush=True)

        berhasil = False

        for model_name in MODEL_CANDIDATES:
            for percobaan in range(2):
                print(f"  -> Mencoba model {model_name} (Percobaan {percobaan+1}/2)...", flush=True)
                hasil_ai, err_msg = proses_borongan(chunk, teks_keyword, model_name=model_name)

                if hasil_ai:
                    berhasil = True
                    berita_diupdate = 0
                    berita_dihapus = 0

                    for hasil in hasil_ai:
                        id_berita = hasil.get("id")
                        if not id_berita:
                            continue

                        if hasil.get("relevan") is True:
                            supabase.table("fenomena_ekonomi").update({
                                "ringkasan": hasil.get("ringkasan"),
                                "sentimen": hasil.get("sentimen", "Netral"),
                                "is_analyzed": True,
                            }).eq("id", id_berita).execute()
                            berita_diupdate += 1
                        else:
                            supabase.table("fenomena_ekonomi").delete().eq("id", id_berita).execute()
                            berita_dihapus += 1

                    print(f"Selesai [{model_name}]! Update: {berita_diupdate} | Hapus (Nyasar): {berita_dihapus}", flush=True)
                    break
                else:
                    if "503" in err_msg or "UNAVAILABLE" in err_msg or "404" in err_msg:
                        print(f"  ! {model_name} sedang sibuk/tidak tersedia, pindah model dalam 5 detik...", flush=True)
                        time.sleep(5)
                        break
                    tunggu = 20 if percobaan == 0 else 30
                    print(f"  ! Gagal dengan {model_name} (Percobaan {percobaan+1}/2). Menunggu {tunggu} detik...", flush=True)
                    time.sleep(tunggu)

            if berhasil:
                break

        if not berhasil:
            print("Semua model gagal memproses batch ini. Melewati sementara.", flush=True)

        if i + batch_size < len(berita_mentah):
            print("Istirahat 10 detik sebelum batch berikutnya...", flush=True)
            time.sleep(10)

    print("\n--- PROSES BACKLOG SELESAI ---", flush=True)


if __name__ == "__main__":
    main()