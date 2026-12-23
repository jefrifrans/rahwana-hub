"""Pembersihan teks nama jurnal & penerbit (dipakai import, admin, clean_names.py).

- Karakter format tak terlihat (kategori Unicode Cf: U+200B–U+200D, U+2060, U+FEFF,
  soft hyphen, dll.) dibuang di mana pun.
- Spasi dinormalisasi: NBSP/tab/newline jadi spasi, spasi ganda jadi satu, trim.
- Tanda kutip/petik di tepi dibuang HANYA bila jelas lepas:
  * dipisah spasi dari teks ("' Nama", "Nama '"), atau
  * kutip ganda (" “ ”) yang tidak punya pasangan di dalam teks.
  Petik tunggal yang menempel ke huruf (mis. 'Arabiyya, Al-Iqro', An-Nisa`) adalah
  transliterasi 'ain/hamzah, bagian dari nama → dipertahankan, masuk daftar tinjau.
"""
import unicodedata

QUOTES = "'\"‘’“”`"
DOUBLE_QUOTES = "\"“”"
# Pasangan penutup untuk kutip pembuka, dan sebaliknya.
_CLOSE = {'"': '"', "“": "”", "”": "”", "‘": "’", "’": "’", "'": "'", "`": "`"}
_OPEN = {'"': '"', "”": "“", "“": "“", "’": "‘", "‘": "‘", "'": "'", "`": "`"}


def _strip_loose_quotes(s: str) -> str:
    if all(ch in QUOTES or ch.isspace() for ch in s):
        return ""  # isinya cuma tanda kutip
    changed = True
    while changed and s:
        changed = False
        q, rest = s[0], s[1:]
        # Lepas = dipisah spasi dari teks, atau kutip ganda tanpa pasangan.
        if q in QUOTES and (rest[0].isspace() or (q in DOUBLE_QUOTES and _CLOSE[q] not in rest)):
            s, changed = rest.strip(), True
            continue
        q, rest = s[-1], s[:-1]
        if q in QUOTES and (rest[-1].isspace() or (q in DOUBLE_QUOTES and _OPEN[q] not in rest)):
            s, changed = rest.strip(), True
    return s


def clean_title(value: str | None) -> str | None:
    """Bersihkan nama jurnal/penerbit. Hasil kosong → None."""
    if value is None:
        return None
    s = "".join(ch for ch in value if unicodedata.category(ch) != "Cf")
    s = " ".join(s.split())  # str.split() memecah semua whitespace Unicode, termasuk NBSP
    s = _strip_loose_quotes(s)
    return s or None


def review_reason(value: str | None) -> str | None:
    """Alasan teks (sudah dibersihkan) perlu ditinjau manusia, atau None."""
    s = clean_title(value)
    if not s:
        return None
    if s[0] in QUOTES or s[-1] in QUOTES:
        return "petik/kutip di tepi dipertahankan (transliterasi atau berpasangan)"
    return None


DISABLED_PREFIX = "--disable--"


def is_disabled_name(value: str | None) -> bool:
    """Nama jurnal bertanda nonaktif dari sumber data ("--disable--Nama", huruf bebas)."""
    if not value:
        return False
    s = "".join(ch for ch in value if unicodedata.category(ch) != "Cf").strip()
    return s.lower().startswith(DISABLED_PREFIX)
