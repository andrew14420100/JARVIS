"""Pipeline vocale italiana di JARVIS: normalizzazione, streaming, sessione.

Solo libreria standard: deve girare identica sul PC Windows, nel browser
backend e sul server AWS 2 vCPU / 4 GB senza dipendenze pesanti.

Contiene:
- ``normalize_for_speech_it``: date, ore, numeri, valute, percentuali,
  ordinali, abbreviazioni e nomi tecnici resi pronunciabili in italiano
  (``22/12/2026`` -> "ventidue dicembre duemilaventisei", ``4,99 €`` ->
  "quattro euro e novantanove centesimi"). Nessun motore TTS italiano
  economico lo fa in modo affidabile da solo: Piper/Kokoro leggono le cifre
  come sequenze o le saltano.
- ``split_for_streaming``: frasi/clausole con pausa esplicita dopo ognuna,
  prima clausola corta per abbassare il tempo-al-primo-audio.
- ``apply_volume_pcm16`` / ``duck_pcm16``: volume/limiter anti-clipping,
  fade anti-click e abbassamento temporaneo mentre si verifica un barge-in.
- ``WakeSession``: dopo "Jarvis" la conversazione resta aperta (finestra di
  follow-up) senza ripetere la wake word; stop esplicito o timeout tornano
  in standby. Orologio iniettabile per i test.
- ``EndpointPolicy``: fine-frase VAD con silenzio base breve, esteso se la
  frase sembra sospesa (congiunzione/preposizione finale).
- ``EchoGate``: vincoli eco/rumore per accettare un'interruzione mentre
  JARVIS parla (correlazione eco, rumore di fondo, durata minima).
- ``StageLatencies``: latenze misurate per stadio (wake, trascrizione,
  primo audio, interruzione, sintesi frase) con mediana e p95. Nessun
  numero inventato: senza campioni i valori restano ``None``.
"""
from __future__ import annotations

import math
import re
import struct
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

# ---------------------------------------------------------------------------
# Numeri in lettere (italiano)
# ---------------------------------------------------------------------------

_UNITA = ["zero", "uno", "due", "tre", "quattro", "cinque", "sei", "sette",
          "otto", "nove", "dieci", "undici", "dodici", "tredici",
          "quattordici", "quindici", "sedici", "diciassette", "diciotto",
          "diciannove"]
_DECINE = ["", "", "venti", "trenta", "quaranta", "cinquanta", "sessanta",
           "settanta", "ottanta", "novanta"]


def _sotto_mille(n: int) -> str:
    if n < 20:
        return _UNITA[n]
    if n < 100:
        decina, unita = divmod(n, 10)
        base = _DECINE[decina]
        if unita == 0:
            return base
        if unita in (1, 8):  # elisione: ventuno, ventotto
            base = base[:-1]
        parola = "tré" if unita == 3 else _UNITA[unita]
        return base + parola
    centinaia, resto = divmod(n, 100)
    base = "cento" if centinaia == 1 else _UNITA[centinaia] + "cento"
    if resto == 0:
        return base
    # "centotto" / "centuno": elisione davanti a vocale
    if resto in (1, 8) or (resto >= 80 and resto % 10 == 0):
        base = base[:-1]
    return base + _sotto_mille(resto)


def numero_in_parole(n: int) -> str:
    """Intero -> parole italiane (0 .. 999.999.999.999)."""
    n = int(n)
    if n < 0:
        return "meno " + numero_in_parole(-n)
    if n < 1000:
        return _sotto_mille(n)
    if n < 1_000_000:
        migliaia, resto = divmod(n, 1000)
        base = "mille" if migliaia == 1 else _sotto_mille(migliaia) + "mila"
        return base + (_sotto_mille(resto) if resto else "")
    if n < 1_000_000_000:
        milioni, resto = divmod(n, 1_000_000)
        base = ("un milione" if milioni == 1
                else numero_in_parole(milioni) + " milioni")
        return base + (" " + numero_in_parole(resto) if resto else "")
    miliardi, resto = divmod(n, 1_000_000_000)
    base = ("un miliardo" if miliardi == 1
            else numero_in_parole(miliardi) + " miliardi")
    return base + (" " + numero_in_parole(resto) if resto else "")


_ORDINALI = {1: "primo", 2: "secondo", 3: "terzo", 4: "quarto", 5: "quinto",
             6: "sesto", 7: "settimo", 8: "ottavo", 9: "nono", 10: "decimo",
             11: "undicesimo", 12: "dodicesimo", 13: "tredicesimo",
             14: "quattordicesimo", 15: "quindicesimo", 16: "sedicesimo",
             17: "diciassettesimo", 18: "diciottesimo", 19: "diciannovesimo",
             20: "ventesimo", 30: "trentesimo", 40: "quarantesimo",
             50: "cinquantesimo", 60: "sessantesimo", 70: "settantesimo",
             80: "ottantesimo", 90: "novantesimo", 100: "centesimo",
             1000: "millesimo"}


def ordinale_in_parole(n: int) -> str:
    if n in _ORDINALI:
        return _ORDINALI[n]
    parola = numero_in_parole(n)
    if parola.endswith("tré"):
        parola = parola[:-1] + "e"
    elif parola[-1] in "aeiouàèéìòù":
        parola = parola[:-1]
    return parola + "esimo"


_MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
         "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]

# Pronunce per nomi tecnici che una voce italiana leggerebbe male.
# Verificate nel confronto voci (docs/VOCE-ITALIANA.md): senza, "Jarvis"
# viene trascritto "Giarvis/Iarvis" dai motori espeak-based.
PRONUNCE_IT = {
    "JARVIS": "Giarvis",
    "Jarvis": "Giarvis",
    "WhatsApp": "Uotsapp",
    "iPhone": "Aifon",
    "YouTube": "Iutiub",
    "Wi-Fi": "Uaifai",
    "wifi": "uaifai",
    "email": "imeil",
    "e-mail": "imeil",
    "GitHub": "Ghitab",
    "OK": "ochei",
}

_ABBREVIAZIONI = [
    (r"\bSig\.ra\b", "Signora"), (r"\bSig\.na\b", "Signorina"),
    (r"\bSig\.", "Signor"), (r"\bDott\.ssa\b", "Dottoressa"),
    (r"\bDott\.", "Dottor"), (r"\bIng\.", "Ingegnere"),
    (r"\bAvv\.", "Avvocato"), (r"\bProf\.", "Professor"),
    (r"\bes\.", "per esempio"), (r"\becc\.", "eccetera"),
    (r"\bpag\.", "pagina"), (r"\bn\.", "numero"),
    (r"\bkm/h\b", "chilometri orari"), (r"\bkm\b", "chilometri"),
    (r"\bGB\b", "gigabyte"), (r"\bMB\b", "megabyte"),
    (r"\bTB\b", "terabyte"), (r"\bCPU\b", "ci pi iù"),
    (r"\bGPU\b", "gi pi iù"), (r"\bAI\b", "intelligenza artificiale"),
    (r"°C\b", " gradi"), (r"°\b", " gradi"),
]


def _data_in_parole(giorno: int, mese: int, anno: Optional[int]) -> str:
    if not (1 <= giorno <= 31 and 1 <= mese <= 12):
        return f"{giorno}/{mese}" + (f"/{anno}" if anno else "")
    giorno_txt = "primo" if giorno == 1 else numero_in_parole(giorno)
    testo = f"{giorno_txt} {_MESI[mese - 1]}"
    if anno:
        testo += " " + numero_in_parole(anno)
    return testo


def _ora_in_parole(ore: int, minuti: int, secondi: Optional[int] = None) -> str:
    if ore > 23 or minuti > 59:
        return f"{ore}:{minuti:02d}"
    if minuti == 0 and not secondi:
        return numero_in_parole(ore) + " in punto"
    testo = f"{numero_in_parole(ore)} e {numero_in_parole(minuti)}"
    if secondi:
        testo += f" e {numero_in_parole(secondi)} secondi"
    return testo


def _valuta_in_parole(intero: str, centesimi: Optional[str], simbolo: str) -> str:
    nomi = {"€": ("euro", "euro"), "$": ("dollaro", "dollari"),
            "£": ("sterlina", "sterline")}
    singolare, plurale = nomi.get(simbolo, ("euro", "euro"))
    valore = int(intero.replace(".", ""))
    parola = "un" if valore == 1 else numero_in_parole(valore)
    testo = parola + " " + (singolare if valore == 1 else plurale)
    if centesimi and int(centesimi) > 0:
        c = int(centesimi.ljust(2, "0")[:2])
        testo += (f" e {numero_in_parole(c)} "
                  + ("centesimo" if c == 1 else "centesimi"))
    return testo


def normalize_for_speech_it(text: str, *, pronunce: bool = True) -> str:
    """Testo scritto -> testo pronunciabile da una voce italiana.

    Idempotente sul testo già in parole. Non cambia il significato: cambia
    solo la forma (cifre/simboli/markdown -> parole e pause).
    """
    s = str(text or "")
    # Markdown / link / codice / emoji: mai da leggere ad alta voce.
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"https?://\S+|www\.\S+", "il link", s)
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "l'indirizzo di posta", s)
    s = re.sub(r"[*_`#>|]+", " ", s)
    s = re.sub(r"[\U0001F000-\U0001FAFF☀-➿️]", " ", s)
    s = s.replace("…", ".").replace("—", ", ").replace("–", ", ")
    s = s.replace("«", "").replace("»", "").replace('"', "")
    s = s.replace("(", ", ").replace(")", ",")

    # Date ISO e italiane (prima dei numeri generici).
    s = re.sub(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b",
               lambda m: _data_in_parole(int(m.group(3)), int(m.group(2)),
                                         int(m.group(1))), s)
    s = re.sub(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b",
               lambda m: _data_in_parole(int(m.group(1)), int(m.group(2)),
                                         int(m.group(3))), s)
    s = re.sub(r"\b(\d{1,2})/(\d{1,2})\b(?!\s*%)",
               lambda m: _data_in_parole(int(m.group(1)), int(m.group(2)),
                                         None)
               if int(m.group(2)) <= 12 and int(m.group(1)) <= 31
               else m.group(0), s)
    # Date con mese in parola: "1 gennaio 2027" -> "primo gennaio ..."
    mesi = "|".join(_MESI)
    s = re.sub(rf"\b(\d{{1,2}})\s+({mesi})(?:\s+(\d{{4}}))?\b",
               lambda m: _data_in_parole(
                   int(m.group(1)), _MESI.index(m.group(2)) + 1,
                   int(m.group(3)) if m.group(3) else None),
               s, flags=re.IGNORECASE)
    # Ore HH:MM(:SS)
    s = re.sub(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b",
               lambda m: _ora_in_parole(int(m.group(1)), int(m.group(2)),
                                        int(m.group(3)) if m.group(3) else None), s)
    # Valute: 4,99 € / € 4,99 / 1.250,50 $
    s = re.sub(r"(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{1,2}))?\s*([€$£])",
               lambda m: _valuta_in_parole(m.group(1), m.group(2), m.group(3)), s)
    s = re.sub(r"([€$£])\s*(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{1,2}))?",
               lambda m: _valuta_in_parole(m.group(2), m.group(3), m.group(1)), s)
    # Percentuali e decimali con virgola
    s = re.sub(r"(\d+(?:[.,]\d+)?)\s*%",
               lambda m: normalize_for_speech_it(m.group(1), pronunce=False)
               + " per cento", s)
    s = re.sub(r"\b(\d+),(\d+)\b",
               lambda m: numero_in_parole(int(m.group(1))) + " virgola "
               + " ".join(_UNITA[int(c)] for c in m.group(2)), s)
    # Gradi prima degli ordinali: 18°C non è "diciottesimo C"
    s = re.sub(r"(\d+(?:,\d+)?)\s*°C\b", r"\1 gradi", s)
    # Ordinali 1° / 2ª / 3º
    s = re.sub(r"\b(\d+)\s*[°ºª](?![A-Za-zÀ-ù])",
               lambda m: ordinale_in_parole(int(m.group(1))), s)
    # Migliaia con punto: 1.250 / 12.500.000
    s = re.sub(r"\b\d{1,3}(?:\.\d{3})+\b",
               lambda m: numero_in_parole(int(m.group(0).replace(".", ""))), s)
    # Sequenze lunghe (telefono/codici): cifra per cifra
    s = re.sub(r"\b\d{7,}\b",
               lambda m: " ".join(_UNITA[int(c)] for c in m.group(0)), s)
    # Interi rimasti (anni inclusi: 2026 -> duemilaventisei)
    s = re.sub(r"\b\d+\b", lambda m: numero_in_parole(int(m.group(0))), s)
    # Negativi rimasti: "-5" già senza cifre -> "meno cinque" gestito sopra?
    s = re.sub(r"(?<![\w])-\s*(?=[a-zà-ù])", "meno ", s)

    for pattern, replacement in _ABBREVIAZIONI:
        s = re.sub(pattern, replacement, s)
    if pronunce:
        for nome, pronuncia in PRONUNCE_IT.items():
            s = re.sub(rf"\b{re.escape(nome)}\b", pronuncia, s)
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    s = re.sub(r"([.!?]){2,}", r"\1", s)
    s = re.sub(r",\s*,", ",", s)
    return " ".join(s.split()).strip(" ,;")


# ---------------------------------------------------------------------------
# Streaming per frasi con pause esplicite
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SpeechChunk:
    text: str
    pause_after_ms: int = 0


_PAUSE_MS = {".": 320, "!": 340, "?": 360, ";": 220, ":": 200, ",": 140}


def _pause_for(chunk: str) -> int:
    tail = chunk.rstrip()
    return _PAUSE_MS.get(tail[-1], 180) if tail else 0


def split_for_streaming(text: str, *, max_chars: int = 180,
                        first_chunk_max: int = 90) -> list[SpeechChunk]:
    """Frasi pronte da sintetizzare in sequenza, con pausa dopo ognuna.

    La prima clausola viene tenuta corta (taglio alla prima virgola se la
    frase è lunga) così il primo audio parte mentre il resto si sintetizza.
    Abbreviazioni e decimali non spezzano la frase: la normalizzazione li
    ha già resi parole, qui proteggiamo comunque i punti residui.
    """
    clean = " ".join(str(text or "").split())
    if not clean:
        return []
    protected = re.sub(r"\b(Sig|Dott|Ing|Avv|Prof|es|ecc|pag|n)\.",
                       r"\1<dot>", clean)
    sentences = [p.replace("<dot>", ".").strip()
                 for p in re.split(r"(?<=[.!?…])\s+", protected) if p.strip()]
    chunks: list[str] = []
    for index, sentence in enumerate(sentences):
        limit = first_chunk_max if index == 0 else max_chars
        rest = sentence
        while len(rest) > limit:
            window = rest[:limit]
            cut = max(window.rfind(", "), window.rfind("; "),
                      window.rfind(": "))
            if cut < 30:
                cut = window.rfind(" ")
            if cut < 20:
                break
            chunks.append(rest[:cut + 1].strip())
            rest = rest[cut + 1:].strip()
            limit = max_chars
        if rest:
            chunks.append(rest)
    return [SpeechChunk(c, _pause_for(c) if i < len(chunks) - 1 else 0)
            for i, c in enumerate(chunks)]


def silence_pcm16(ms: int, sample_rate: int) -> bytes:
    return b"\x00\x00" * max(0, int(sample_rate * ms / 1000))


# ---------------------------------------------------------------------------
# Volume / limiter / ducking su PCM16 mono (puro Python)
# ---------------------------------------------------------------------------

def _samples(pcm: bytes) -> list[int]:
    n = len(pcm) // 2
    return list(struct.unpack(f"<{n}h", pcm[:n * 2])) if n else []


def _pack(samples: Iterable[float]) -> bytes:
    out = [max(-32768, min(32767, int(round(s)))) for s in samples]
    return struct.pack(f"<{len(out)}h", *out) if out else b""


def apply_volume_pcm16(pcm: bytes, *, target_rms: float = 0.16,
                       peak_ceiling: float = 0.92, max_gain: float = 4.0,
                       fade_ms: float = 6.0, sample_rate: int = 22050) -> bytes:
    """Normalizza il volume TTS a un RMS costante con limiter sul picco.

    Motori diversi escono a livelli diversi (Piper basso, Edge alto): senza
    questo, cambiare motore = cambiare volume percepito. Fade breve ai bordi
    contro i click tra una frase e l'altra.
    """
    samples = _samples(pcm)
    if not samples:
        return pcm
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0
    if rms < 1e-4:
        return pcm
    gain = min(max_gain, target_rms / rms)
    peak = max(abs(s) for s in samples) / 32768.0
    if peak * gain > peak_ceiling:
        gain = peak_ceiling / peak
    fade = max(1, int(sample_rate * fade_ms / 1000))
    out = []
    for i, s in enumerate(samples):
        envelope = 1.0
        if i < fade:
            envelope = i / fade
        elif i >= len(samples) - fade:
            envelope = max(0.0, (len(samples) - 1 - i) / fade)
        out.append(s * gain * envelope)
    return _pack(out)


def duck_pcm16(pcm: bytes, *, duck_db: float = -12.0) -> bytes:
    """Abbassa JARVIS mentre si verifica se chi interrompe è l'utente."""
    factor = 10 ** (duck_db / 20.0)
    return _pack(s * factor for s in _samples(pcm))


# ---------------------------------------------------------------------------
# Sessione wake continua: "Jarvis" una volta, poi conversazione aperta
# ---------------------------------------------------------------------------

@dataclass
class WakeSession:
    """Standby -> attiva con la wake word -> follow-up senza ripeterla.

    Regole (richiesta Andrea: "Jarvis" continuo senza ripetere):
    - in standby serve la wake word (o il pulsante);
    - dopo ogni risposta la sessione resta aperta ``followup_seconds``
      (default 12 s): l'utente parla senza ridire "Jarvis";
    - parlare, o JARVIS che risponde, rinnova la finestra;
    - stop esplicito ("Jarvis stop", "vai in standby") chiude subito;
    - scaduta la finestra si torna in standby in silenzio.
    """
    followup_seconds: float = 12.0
    clock: Callable[[], float] = time.monotonic
    state: str = field(default="standby", init=False)
    _deadline: float = field(default=0.0, init=False)
    _speaking: bool = field(default=False, init=False)
    wake_count: int = field(default=0, init=False)
    followup_turns: int = field(default=0, init=False)

    def _now(self, now: Optional[float]) -> float:
        return self.clock() if now is None else float(now)

    def needs_wake_word(self, now: Optional[float] = None) -> bool:
        self.tick(now)
        return self.state == "standby"

    def on_wake(self, now: Optional[float] = None) -> bool:
        """True se è una nuova attivazione (non un'eco in sessione aperta)."""
        now = self._now(now)
        if self.state != "standby":
            self._deadline = now + self.followup_seconds
            return False
        self.state = "active"
        self.wake_count += 1
        self._deadline = now + self.followup_seconds
        return True

    def on_user_turn(self, now: Optional[float] = None) -> bool:
        """Turno utente accettato. In standby senza wake: rifiutato."""
        now = self._now(now)
        self.tick(now)
        if self.state == "standby":
            return False
        if self.state == "followup":
            self.followup_turns += 1
        self.state = "active"
        self._deadline = now + self.followup_seconds
        return True

    def on_reply_start(self, now: Optional[float] = None) -> None:
        self._speaking = True
        self.state = "active"

    def on_reply_end(self, now: Optional[float] = None) -> None:
        now = self._now(now)
        self._speaking = False
        self.state = "followup"
        self._deadline = now + self.followup_seconds

    def on_stop(self) -> None:
        self.state = "standby"
        self._speaking = False
        self._deadline = 0.0

    @property
    def speaking(self) -> bool:
        return self._speaking

    def tick(self, now: Optional[float] = None) -> str:
        now = self._now(now)
        if (self.state in ("active", "followup") and not self._speaking
                and self._deadline and now >= self._deadline):
            self.state = "standby"
            self._deadline = 0.0
        return self.state

    def status(self, now: Optional[float] = None) -> dict:
        state = self.tick(now)
        remaining = (max(0.0, self._deadline - self._now(now))
                     if state != "standby" else 0.0)
        return {"state": state, "needs_wake_word": state == "standby",
                "followup_remaining_s": round(remaining, 1),
                "wake_count": self.wake_count,
                "followup_turns": self.followup_turns}


# ---------------------------------------------------------------------------
# Fine frase VAD + vincoli eco/rumore per l'interruzione
# ---------------------------------------------------------------------------

_SOSPESI = {"e", "ma", "perché", "che", "di", "a", "da", "in", "con", "su",
            "per", "tra", "fra", "il", "lo", "la", "un", "una", "non", "se",
            "quando", "come", "poi", "allora", "quindi", "però"}


@dataclass(frozen=True)
class EndpointPolicy:
    """Quando un turno è finito: silenzio breve, più lungo se frase sospesa.

    0,42 s è il compromesso misurato per l'italiano conversazionale: sotto
    taglia le pause di pensiero, sopra si sente l'attesa. Se l'ultima parola
    trascritta (parziale) è una congiunzione/preposizione, si aspetta di più.
    """
    silence_seconds: float = 0.42
    suspended_silence_seconds: float = 0.95
    min_speech_seconds: float = 0.25
    max_utterance_seconds: float = 45.0

    def required_silence(self, partial_text: str = "") -> float:
        words = re.findall(r"[a-zà-ù']+", (partial_text or "").lower())
        if words and words[-1].strip("'") in _SOSPESI:
            return self.suspended_silence_seconds
        return self.silence_seconds

    def is_endpoint(self, *, silence: float, speech: float,
                    partial_text: str = "") -> bool:
        if speech >= self.max_utterance_seconds:
            return True
        if speech < self.min_speech_seconds:
            return False
        return silence >= self.required_silence(partial_text)


@dataclass(frozen=True)
class EchoGate:
    """Accetta un barge-in solo se non è l'eco delle casse di JARVIS.

    Vincoli: correlazione col riferimento TTS sotto soglia, livello sopra il
    rumore di fondo stimato, durata minima (niente colpi di tosse/porte).
    Mentre la verifica è in corso il chiamante abbassa il volume con
    ``duck_pcm16`` invece di tagliare subito (niente falsi stop).
    """
    max_echo_correlation: float = 0.82
    min_rms_over_noise: float = 2.5
    min_speech_seconds: float = 0.30

    def decide(self, *, mic_rms: float, noise_floor: float,
               echo_correlation: float, speech_seconds: float,
               jarvis_speaking: bool) -> str:
        """-> 'accept' | 'duck' (verifica in corso) | 'reject'."""
        if speech_seconds < self.min_speech_seconds:
            return "duck" if jarvis_speaking else "reject"
        if jarvis_speaking and echo_correlation >= self.max_echo_correlation:
            return "reject"
        if mic_rms < max(0.0009, noise_floor * self.min_rms_over_noise):
            return "reject"
        return "accept"


# ---------------------------------------------------------------------------
# Latenze per stadio: mediana / p95 da campioni veri
# ---------------------------------------------------------------------------

STAGES = ("wake", "trascrizione", "primo_audio", "interruzione",
          "sintesi_frase")


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


class StageLatencies:
    """Latenze voce separate per stadio, con mediana e p95.

    ``wake`` = fine parola "Jarvis" -> sessione attiva; ``trascrizione`` =
    fine frase VAD -> testo STT; ``primo_audio`` = testo pronto -> primo
    campione TTS; ``interruzione`` = inizio voce utente -> audio fermato.
    """

    def __init__(self, max_samples: int = 200) -> None:
        self.max_samples = max_samples
        self._samples: dict[str, list[float]] = {s: [] for s in STAGES}

    def record(self, stage: str, ms: float) -> None:
        if stage not in self._samples:
            self._samples[stage] = []
        bucket = self._samples[stage]
        bucket.append(float(ms))
        del bucket[:-self.max_samples]

    def summary(self) -> dict:
        out: dict[str, dict] = {}
        for stage, values in self._samples.items():
            if not values:
                out[stage] = {"samples": 0, "last_ms": None,
                              "median_ms": None, "p95_ms": None}
                continue
            out[stage] = {
                "samples": len(values),
                "last_ms": round(values[-1]),
                "median_ms": round(_percentile(values, 50)),
                "p95_ms": round(_percentile(values, 95)),
            }
        return out
