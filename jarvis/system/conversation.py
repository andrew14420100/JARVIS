"""Motore conversazionale persistente di JARVIS.

Thread, messaggi, riassunti incrementali, attività collegate, cache risposte e
budget giornaliero vivono nello stesso SQLite del Memory Engine, così il filo
della conversazione sopravvive a riavvii, cambio dispositivo e giorni diversi.

Economia di contesto (quote gratuite cloud): al provider NON viene mai inviato
tutto lo storico, ma persona + riassunto del thread + ultimi messaggi entro un
budget di token stimati (stima dichiarata: caratteri/4) + recupero mirato dalla
memoria (solo sopra soglia, duplicati della conversazione corrente esclusi).

Onestà: senza un callable `summarizer` fornito dal chiamante il riassunto è
estrattivo locale (frasi selezionate con parole chiave) e viene dichiarato come
tale in `summary_kind` e nel testo stesso; non viene mai spacciato per LLM.
La cache usa un'euristica dichiarata (domande fattuali brevi, senza riferimenti
temporali/personali) e il degrado a budget esaurito risponde in locale senza
perdere il thread.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

CACHE_HEURISTIC = (
    "Cache solo per domande brevi (<=160 caratteri, <=25 parole), in forma "
    "interrogativa, senza riferimenti temporali (oggi/domani/adesso...), "
    "personali (mio/ricordi/abbiamo...) o comandi: euristica dichiarata, "
    "non una classificazione semantica."
)
TOKEN_ESTIMATE_NOTE = "Token stimati localmente come caratteri/4: non sono i token reali del provider."

# Riferimenti che rendono una risposta dipendente dal momento o da Andrea:
# mai servire dalla cache.
_NO_CACHE = re.compile(
    r"(?i)\b(oggi|domani|ieri|adesso|ora|stasera|stamattina|stanotte|"
    r"mio|mia|miei|mie|ricordi|ricordati|abbiamo|nostro|nostra|"
    r"scadenza|progetto|computer|pc|sistema|stato|meteo|notizie|prezzo|"
    r"quanto costa|che ore|che giorno|ricorda|fai|apri|crea|scrivi|manda)\b"
)
_QUESTION_START = re.compile(
    r"(?i)^(che cos|cos'|cosa|chi|come|dove|quando|perché|perche|quale|quali|"
    r"quanto|quanta|quanti|quante|what|who|where|when|why|how|which)\b"
)
# Parole che segnalano decisioni/fatti da conservare nel riassunto estrattivo.
_KEYWORDS = re.compile(
    r"(?i)\b(deciso|decisione|ricordo|ricorda|progetto|scadenza|deadline|"
    r"importante|preferisco|preferenza|voglio|devo|dobbiamo|fatto|completato|"
    r"errore|bug|problema|obiettivo|budget|prezzo|appuntamento|domani|entro)\b"
)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")
_SECRET = re.compile(r"(?i)(password|api[-_ ]?key|token|secret|seed|iban|cvv)\s*[:=]\s*\S+")


def estimate_tokens(text: str) -> int:
    """Stima dichiarata dei token: caratteri/4 (mai presentata come misura reale)."""
    text = text or ""
    return math.ceil(len(text) / 4) if text else 0


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" ?!.")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


class ConversationEngine:
    """Persistenza e costruzione economica del contesto conversazionale."""

    def __init__(
        self,
        db_path: str | Path = "data/jarvis_system.sqlite3",
        memory: Any | None = None,
        *,
        context_token_budget: int | None = None,
        max_context_messages: int = 12,
        summary_threshold: int | None = None,
        summary_keep_recent: int = 8,
        cache_ttl_seconds: int | None = None,
        daily_request_budget: int | None = None,
        daily_token_budget: int | None = None,
        memory_score_threshold: float = 0.10,
        memory_limit: int = 3,
        summarizer: Callable[[str, list[dict]], str] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.memory = memory
        self.context_token_budget = context_token_budget or _env_int("JARVIS_CONV_CONTEXT_TOKENS", 3000)
        self.max_context_messages = max(1, max_context_messages)
        self.summary_threshold = summary_threshold or _env_int("JARVIS_CONV_SUMMARY_THRESHOLD", 24)
        self.summary_keep_recent = max(0, summary_keep_recent)
        self.cache_ttl_seconds = (
            cache_ttl_seconds if cache_ttl_seconds is not None
            else _env_int("JARVIS_CONV_CACHE_TTL_SECONDS", 86400)
        )
        # Budget giornaliero conversazione (stime locali, non quote provider).
        # None esplicito = nessun limite; 0 = già esaurito.
        self.daily_request_budget = (
            daily_request_budget if daily_request_budget is not None
            else _env_int("JARVIS_CONV_DAILY_REQUESTS", 300)
        )
        self.daily_token_budget = (
            daily_token_budget if daily_token_budget is not None
            else _env_int("JARVIS_CONV_DAILY_TOKENS", 200_000)
        )
        self.memory_score_threshold = memory_score_threshold
        self.memory_limit = max(0, memory_limit)
        self.summarizer = summarizer
        self._clock = clock
        self._lock = threading.RLock()
        with self._lock, self._con() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS conv_threads(
                  id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
                  project TEXT, summary TEXT NOT NULL DEFAULT '',
                  summary_kind TEXT NOT NULL DEFAULT '',
                  summarized_up_to INTEGER NOT NULL DEFAULT 0,
                  created_at REAL NOT NULL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS conv_messages(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  thread_id TEXT NOT NULL REFERENCES conv_threads(id),
                  role TEXT NOT NULL, content TEXT NOT NULL, ts REAL NOT NULL,
                  provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                  tokens_est INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS idx_conv_msg_thread
                  ON conv_messages(thread_id, id);
                CREATE TABLE IF NOT EXISTS conv_activities(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'aperta',
                  project TEXT, thread_id TEXT, due_at REAL,
                  created_at REAL NOT NULL, updated_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_conv_act_thread
                  ON conv_activities(thread_id, status);
                CREATE TABLE IF NOT EXISTS conv_cache(
                  hash TEXT PRIMARY KEY, question_norm TEXT NOT NULL,
                  thread_id TEXT, project TEXT, answer TEXT NOT NULL,
                  provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                  created_at REAL NOT NULL, expires_at REAL NOT NULL,
                  hits INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS conv_daily_usage(
                  day TEXT PRIMARY KEY, requests INTEGER NOT NULL DEFAULT 0,
                  tokens_est INTEGER NOT NULL DEFAULT 0,
                  cached_hits INTEGER NOT NULL DEFAULT 0,
                  degraded INTEGER NOT NULL DEFAULT 0);
                """
            )
            c.commit()

    def _con(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=8)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=8000")
        return c

    # ---------------------------------------------------------------- thread
    @staticmethod
    def _thread_row(r: sqlite3.Row) -> dict:
        return {
            "id": r["id"], "title": r["title"], "project": r["project"],
            "summary": r["summary"], "summary_kind": r["summary_kind"],
            "summarized_up_to": r["summarized_up_to"],
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        }

    @staticmethod
    def _msg_row(r: sqlite3.Row) -> dict:
        return {
            "id": r["id"], "thread_id": r["thread_id"], "role": r["role"],
            "content": r["content"], "ts": r["ts"], "provider": r["provider"],
            "model": r["model"], "tokens_est": r["tokens_est"],
        }

    def create_thread(self, title: str = "", project: str | None = None,
                      thread_id: str | None = None) -> dict:
        now = self._clock()
        tid = thread_id or uuid.uuid4().hex
        with self._lock, self._con() as c:
            c.execute(
                "INSERT OR IGNORE INTO conv_threads(id,title,project,created_at,updated_at)"
                " VALUES(?,?,?,?,?)",
                (tid, (title or "")[:200], project or None, now, now),
            )
            c.commit()
        return self.get_thread(tid)  # type: ignore[return-value]

    def ensure_thread(self, thread_id: str | None = None, title_hint: str = "",
                      project: str | None = None) -> dict:
        """Riprende il thread se esiste (anche da altro dispositivo), altrimenti lo crea.

        Un `thread_id` fornito dal client e sconosciuto viene adottato: così la
        ripresa tra dispositivi non richiede un giro di creazione separato.
        """
        if thread_id:
            existing = self.get_thread(thread_id)
            if existing:
                if project and existing.get("project") != project:
                    with self._lock, self._con() as c:
                        c.execute("UPDATE conv_threads SET project=?,updated_at=? WHERE id=?",
                                  (project, self._clock(), thread_id))
                        c.commit()
                    existing = self.get_thread(thread_id)
                return existing  # type: ignore[return-value]
            return self.create_thread(title_hint[:80], project, thread_id=thread_id)
        return self.create_thread(title_hint[:80], project)

    def get_thread(self, thread_id: str, include_messages: bool = False,
                   message_limit: int = 200) -> dict | None:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM conv_threads WHERE id=?", (thread_id,)).fetchone()
            if not r:
                return None
            out = self._thread_row(r)
            out["message_count"] = c.execute(
                "SELECT COUNT(*) n FROM conv_messages WHERE thread_id=?", (thread_id,)
            ).fetchone()["n"]
            if include_messages:
                rows = c.execute(
                    "SELECT * FROM conv_messages WHERE thread_id=? ORDER BY id DESC LIMIT ?",
                    (thread_id, max(1, message_limit)),
                ).fetchall()
                out["messages"] = [self._msg_row(x) for x in reversed(rows)]
        return out

    def list_threads(self, limit: int = 50) -> list[dict]:
        with self._lock, self._con() as c:
            rows = c.execute(
                "SELECT t.*, (SELECT COUNT(*) FROM conv_messages m WHERE m.thread_id=t.id)"
                " AS message_count FROM conv_threads t ORDER BY t.updated_at DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        out = []
        for r in rows:
            d = self._thread_row(r)
            d["message_count"] = r["message_count"]
            out.append(d)
        return out

    def add_message(self, thread_id: str, role: str, content: str,
                    provider: str = "", model: str = "") -> dict:
        content = _SECRET.sub(r"\1=[REDACTED]", (content or "").strip())
        now = self._clock()
        with self._lock, self._con() as c:
            if not c.execute("SELECT 1 FROM conv_threads WHERE id=?", (thread_id,)).fetchone():
                c.execute(
                    "INSERT INTO conv_threads(id,title,created_at,updated_at) VALUES(?,?,?,?)",
                    (thread_id, content[:80] if role == "user" else "", now, now),
                )
            cur = c.execute(
                "INSERT INTO conv_messages(thread_id,role,content,ts,provider,model,tokens_est)"
                " VALUES(?,?,?,?,?,?,?)",
                (thread_id, role, content, now, provider or "", model or "",
                 estimate_tokens(content)),
            )
            # Titolo dal primo messaggio utente se ancora vuoto.
            c.execute(
                "UPDATE conv_threads SET updated_at=?,"
                " title=CASE WHEN title='' AND ?='user' THEN ? ELSE title END WHERE id=?",
                (now, role, content[:80], thread_id),
            )
            c.commit()
            row = c.execute("SELECT * FROM conv_messages WHERE id=?", (cur.lastrowid,)).fetchone()
        return self._msg_row(row)

    def messages(self, thread_id: str, after_id: int = 0) -> list[dict]:
        with self._lock, self._con() as c:
            rows = c.execute(
                "SELECT * FROM conv_messages WHERE thread_id=? AND id>? ORDER BY id",
                (thread_id, after_id),
            ).fetchall()
        return [self._msg_row(r) for r in rows]

    def seed_history(self, thread_id: str, history: list[dict] | None) -> int:
        """Importa la history legacy del client solo in un thread vuoto.

        Se il thread ha già messaggi persistiti, la history del client viene
        ignorata: la fonte di verità è il DB, niente duplicati a ogni ripresa.
        """
        if not history:
            return 0
        thread = self.get_thread(thread_id)
        if not thread or thread["message_count"] > 0:
            return 0
        imported = 0
        for item in history:
            role = str(item.get("role", "user"))
            content = str(item.get("content", "")).strip()
            if role in ("user", "assistant") and content:
                self.add_message(thread_id, role, content, provider="history-client")
                imported += 1
        return imported

    # ------------------------------------------------------------- attività
    @staticmethod
    def _parse_due(value: Any) -> float | None:
        if value is None or value == "":
            return None
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None

    @staticmethod
    def _activity_row(r: sqlite3.Row) -> dict:
        due = r["due_at"]
        return {
            "id": r["id"], "title": r["title"], "status": r["status"],
            "project": r["project"], "thread_id": r["thread_id"],
            "due_at": due, "scadenza": due,
            "scadenza_iso": (
                datetime.fromtimestamp(due, tz=timezone.utc).isoformat() if due else None
            ),
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        }

    def create_activity(self, title: str, status: str = "aperta",
                        project: str | None = None, thread_id: str | None = None,
                        scadenza: Any = None, due_at: Any = None) -> dict:
        title = (title or "").strip()
        if not title:
            raise ValueError("Titolo attività vuoto.")
        now = self._clock()
        due = self._parse_due(due_at if due_at is not None else scadenza)
        with self._lock, self._con() as c:
            cur = c.execute(
                "INSERT INTO conv_activities(title,status,project,thread_id,due_at,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (title[:300], status or "aperta", project or None, thread_id or None,
                 due, now, now),
            )
            c.commit()
            row = c.execute("SELECT * FROM conv_activities WHERE id=?",
                            (cur.lastrowid,)).fetchone()
        return self._activity_row(row)

    def list_activities(self, status: str | None = None, project: str | None = None,
                        thread_id: str | None = None, limit: int = 100) -> list[dict]:
        q, args = "SELECT * FROM conv_activities WHERE 1=1", []
        for col, val in (("status", status), ("project", project), ("thread_id", thread_id)):
            if val:
                q += f" AND {col}=?"
                args.append(val)
        q += " ORDER BY (due_at IS NULL), due_at, id DESC LIMIT ?"
        args.append(max(1, limit))
        with self._lock, self._con() as c:
            rows = c.execute(q, args).fetchall()
        return [self._activity_row(r) for r in rows]

    # ------------------------------------------------------------ riassunto
    def _extractive_summary(self, batch: list[dict], char_cap: int = 1500) -> str:
        """Riassunto estrattivo locale onesto: frasi reali selezionate, nessuna invenzione."""
        picked: list[tuple[int, str]] = []
        for idx, msg in enumerate(batch):
            sentences = [s.strip() for s in _SENTENCE.findall(msg["content"]) if len(s.strip()) > 12]
            for sent in sentences:
                score = len(_KEYWORDS.findall(sent)) * 2
                if msg["role"] == "user":
                    score += 1
                if score > 0:
                    picked.append((idx, f"{'Andrea' if msg['role'] == 'user' else 'JARVIS'}: {sent}"))
            if not sentences and msg["content"].strip():
                picked.append((idx, f"{'Andrea' if msg['role'] == 'user' else 'JARVIS'}: "
                                    f"{msg['content'].strip()[:200]}"))
        if not picked:  # nessuna frase con keyword: prime frasi, dichiarate estrattive
            for idx, msg in enumerate(batch[:4]):
                first = msg["content"].strip().split("\n")[0][:200]
                if first:
                    picked.append((idx, f"{'Andrea' if msg['role'] == 'user' else 'JARVIS'}: {first}"))
        out, total = [], 0
        for _, line in picked:
            if total + len(line) > char_cap:
                break
            out.append(f"- {line}")
            total += len(line)
        return "\n".join(out)

    def maybe_summarize(self, thread_id: str, force: bool = False) -> dict | None:
        """Comprime i messaggi vecchi non riassunti oltre soglia, in modo incrementale.

        Lascia sempre gli ultimi `summary_keep_recent` messaggi fuori dal
        riassunto, così il contesto recente resta verbatim. Restituisce None
        se non c'era nulla da comprimere.
        """
        thread = self.get_thread(thread_id)
        if not thread:
            return None
        pending = self.messages(thread_id, after_id=thread["summarized_up_to"])
        if not pending or (len(pending) <= self.summary_threshold and not force):
            return None
        keep = min(self.summary_keep_recent, max(0, len(pending) - 1)) if force else self.summary_keep_recent
        batch = pending[: len(pending) - keep] if keep else pending
        if not batch:
            return None
        previous = thread["summary"] or ""
        kind = "estrattivo-locale"
        addition = ""
        if self.summarizer is not None:
            try:
                addition = (self.summarizer(previous, batch) or "").strip()
                if addition:
                    kind = "llm"
            except Exception:
                addition = ""  # fallback estrattivo dichiarato sotto
        if not addition:
            addition = self._extractive_summary(batch)
            kind = "estrattivo-locale"
            if not previous:
                addition = ("[Riassunto estrattivo locale — frasi selezionate, "
                            "non generato da un LLM]\n" + addition)
        summary = (previous + "\n" + addition).strip() if previous and kind == "estrattivo-locale" else addition
        # Tetto al riassunto: si conservano testa (decisioni vecchie) e coda (recenti).
        if len(summary) > 6000:
            summary = summary[:2500] + "\n[…riassunto troncato…]\n" + summary[-3200:]
        summarized_up_to = batch[-1]["id"]
        with self._lock, self._con() as c:
            c.execute(
                "UPDATE conv_threads SET summary=?,summary_kind=?,summarized_up_to=?,updated_at=?"
                " WHERE id=?",
                (summary, kind, summarized_up_to, self._clock(), thread_id),
            )
            c.commit()
        return {"thread_id": thread_id, "summary": summary, "summary_kind": kind,
                "summarized_up_to": summarized_up_to, "messages_compressed": len(batch)}

    # ---------------------------------------------------------------- cache
    @staticmethod
    def is_cacheable(text: str) -> tuple[bool, str]:
        t = (text or "").strip()
        if not t or len(t) > 160 or len(t.split()) > 25:
            return False, "domanda troppo lunga per la cache"
        if not (t.endswith("?") or _QUESTION_START.search(t)):
            return False, "non è una domanda fattuale breve"
        if _NO_CACHE.search(t):
            return False, "riferimento temporale/personale/comando: mai in cache"
        return True, "domanda fattuale breve senza riferimenti temporali/personali"

    def _cache_key(self, text: str, thread_id: str | None, project: str | None) -> str:
        # Ambito: progetto se collegato (riuso tra thread dello stesso progetto),
        # altrimenti il singolo thread.
        scope = f"project:{project}" if project else f"thread:{thread_id or ''}"
        return hashlib.sha256(f"{_normalize(text)}\x00{scope}".encode()).hexdigest()

    def cache_get(self, text: str, thread_id: str | None = None,
                  project: str | None = None) -> dict | None:
        ok, _ = self.is_cacheable(text)
        if not ok or self.cache_ttl_seconds <= 0:
            return None
        key = self._cache_key(text, thread_id, project)
        now = self._clock()
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM conv_cache WHERE hash=?", (key,)).fetchone()
            if not r:
                return None
            if r["expires_at"] <= now:
                c.execute("DELETE FROM conv_cache WHERE hash=?", (key,))
                c.commit()
                return None
            c.execute("UPDATE conv_cache SET hits=hits+1 WHERE hash=?", (key,))
            c.commit()
        return {"content": r["answer"], "provider": r["provider"], "model": r["model"],
                "cached": True, "cache_hits": r["hits"] + 1, "expires_at": r["expires_at"]}

    def cache_put(self, text: str, answer: str, thread_id: str | None = None,
                  project: str | None = None, provider: str = "", model: str = "") -> bool:
        ok, _ = self.is_cacheable(text)
        if not ok or not (answer or "").strip() or self.cache_ttl_seconds <= 0:
            return False
        now = self._clock()
        with self._lock, self._con() as c:
            c.execute(
                "INSERT INTO conv_cache(hash,question_norm,thread_id,project,answer,provider,model,"
                "created_at,expires_at,hits) VALUES(?,?,?,?,?,?,?,?,?,0)"
                " ON CONFLICT(hash) DO UPDATE SET answer=excluded.answer,"
                " provider=excluded.provider, model=excluded.model,"
                " created_at=excluded.created_at, expires_at=excluded.expires_at",
                (self._cache_key(text, thread_id, project), _normalize(text),
                 thread_id, project, answer, provider or "", model or "",
                 now, now + self.cache_ttl_seconds),
            )
            c.commit()
        return True

    # --------------------------------------------------------------- budget
    def _day(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self._clock()))

    def _usage_row(self) -> dict:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM conv_daily_usage WHERE day=?", (self._day(),)).fetchone()
        if not r:
            return {"day": self._day(), "requests": 0, "tokens_est": 0,
                    "cached_hits": 0, "degraded": 0}
        return dict(r)

    def budget_status(self) -> dict:
        u = self._usage_row()

        def pct(used: int, budget: int | None) -> float | None:
            if budget is None:
                return None
            if budget <= 0:
                return 100.0
            return round(100.0 * used / budget, 1)

        rp = pct(u["requests"], self.daily_request_budget)
        tp = pct(u["tokens_est"], self.daily_token_budget)
        worst = max([p for p in (rp, tp) if p is not None], default=0.0)
        exhausted = worst >= 100.0
        warning = "100%" if exhausted else ("80%" if worst >= 80.0 else None)
        return {
            "day": u["day"], "requests": u["requests"], "tokens_est": u["tokens_est"],
            "cached_hits": u["cached_hits"], "degraded": u["degraded"],
            "daily_request_budget": self.daily_request_budget,
            "daily_token_budget": self.daily_token_budget,
            "request_pct": rp, "token_pct": tp, "pct": worst,
            "warning": warning, "exhausted": exhausted,
            "note": TOKEN_ESTIMATE_NOTE + " Reset a mezzanotte UTC.",
        }

    def record_usage(self, tokens_est: int = 0, *, cached: bool = False,
                     degraded: bool = False) -> dict:
        """Registra una chiamata provider (o un hit cache / risposta degradata).

        Hit cache e risposte degradate non consumano budget provider.
        """
        with self._lock, self._con() as c:
            c.execute(
                "INSERT INTO conv_daily_usage(day,requests,tokens_est,cached_hits,degraded)"
                " VALUES(?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET"
                " requests=requests+excluded.requests,"
                " tokens_est=tokens_est+excluded.tokens_est,"
                " cached_hits=cached_hits+excluded.cached_hits,"
                " degraded=degraded+excluded.degraded",
                (self._day(), 0 if (cached or degraded) else 1,
                 0 if (cached or degraded) else max(0, int(tokens_est)),
                 1 if cached else 0, 1 if degraded else 0),
            )
            c.commit()
        return self.budget_status()

    # -------------------------------------------------------------- contesto
    def _relevant_memories(self, text: str, project: str | None,
                           recent_contents: list[str]) -> list[dict]:
        if self.memory is None or self.memory_limit <= 0:
            return []
        found: dict[Any, dict] = {}
        queries: list[tuple[str, str | None]] = [(text, None)]
        if project:
            queries += [(project, "project"), (text, "preference")]
        recent_norm = [_normalize(c) for c in recent_contents if len(c.strip()) > 20]
        current_norm = _normalize(text)
        for query, category in queries:
            try:
                hits = self.memory.search(query, limit=self.memory_limit * 2, category=category)
            except Exception:
                continue
            for hit in hits:
                if hit.get("score", 0) < self.memory_score_threshold:
                    continue
                content_norm = _normalize(hit.get("content", ""))
                # Escludi duplicati della conversazione corrente (memorie
                # "conversation" che contengono già questi messaggi).
                if current_norm and len(current_norm) > 20 and current_norm in content_norm:
                    continue
                if any(rn in content_norm or content_norm in rn for rn in recent_norm if rn):
                    continue
                found.setdefault(hit.get("id", content_norm), hit)
        ranked = sorted(found.values(), key=lambda h: h.get("score", 0), reverse=True)
        return ranked[: self.memory_limit]


    def _approved_learnings(self, text: str, limit: int = 3) -> list[dict]:
        """Auto-learning approvati pertinenti, letti dalla tabella workspace.

        È il consumo reale delle correzioni approvate in chat: entrano nel
        contesto del modello, non restano CRUD decorativo.
        """
        try:
            with self._lock, self._con() as c:
                if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                                 " AND name='learnings'").fetchone():
                    return []
                rows = [dict(r) for r in c.execute(
                    "SELECT id,title,procedure,version FROM learnings"
                    " WHERE status='approvato' ORDER BY id DESC LIMIT 50")]
        except Exception:
            return []
        qtok = {t for t in _normalize(text).split() if len(t) >= 3}
        def score(row):
            hay = set(_normalize(row["title"] + " " + row["procedure"]).split())
            return len(qtok & hay)
        rows.sort(key=score, reverse=True)
        return [r for r in rows if score(r) > 0][:limit]

    def _graph_lines(self, text: str) -> list[str]:
        if self.memory is None or not hasattr(self.memory, "graph_context"):
            return []
        try:
            return self.memory.graph_context(text)["lines"][:5]
        except Exception:
            return []

    def build_context(self, thread_id: str, text: str, persona: str | None = None,
                      project: str | None = None) -> tuple[list[dict], dict]:
        """Contesto economico: persona + riassunto + memorie mirate + ultimi messaggi.

        Mai tutto lo storico: i messaggi recenti entrano dal più nuovo finché
        il budget di token stimati lo consente (il messaggio corrente entra
        sempre, eventualmente troncato e dichiarato).
        """
        thread = self.get_thread(thread_id) or {}
        project = project or thread.get("project")
        all_messages = self.messages(thread_id)
        recent_pool = all_messages[-max(self.max_context_messages * 3, self.max_context_messages):]

        memories = self._relevant_memories(
            text, project, [m["content"] for m in recent_pool[-6:]]
        )
        activities = [
            a for a in self.list_activities(thread_id=thread_id, limit=10)
            if a["status"] not in ("completata", "chiusa", "done")
        ]
        if project and not activities:
            activities = [
                a for a in self.list_activities(project=project, limit=10)
                if a["status"] not in ("completata", "chiusa", "done")
            ][:5]

        system_parts: list[str] = []
        if persona:
            system_parts.append(persona)
        if project:
            system_parts.append(f"Progetto collegato a questa conversazione: {project}.")
        summary = (thread.get("summary") or "").strip()
        summary_used = bool(summary)
        if summary_used:
            kind = thread.get("summary_kind") or "estrattivo-locale"
            system_parts.append(
                f"Riassunto della conversazione precedente ({kind}; "
                f"messaggi fino a id {thread.get('summarized_up_to')}):\n{summary[:4800]}"
            )
        if memories:
            system_parts.append(
                "Ricordi reali pertinenti (dalla memoria di Andrea, con provenienza):\n"
                + "\n".join(
                    f"- {m['content'][:300]}"
                    + (f" [fonte: {m.get('source')}, affidabilità {m.get('reliability')}]"
                       if m.get("source") else "")
                    for m in memories)
            )
        graph_lines = self._graph_lines(text)
        if graph_lines:
            system_parts.append(
                "Knowledge Graph (relazioni reali tra progetti/persone):\n"
                + "\n".join(f"- {line}" for line in graph_lines))
        learnings = self._approved_learnings(text)
        if learnings:
            system_parts.append(
                "Procedure apprese da correzioni di Andrea (approvate, da seguire):\n"
                + "\n".join(f"- [{l['title']}] {l['procedure'][:400]}"
                             for l in learnings))
        if activities:
            lines = []
            for a in activities[:5]:
                due = f" (scadenza {a['scadenza_iso']})" if a.get("scadenza_iso") else ""
                lines.append(f"- [{a['status']}] {a['title']}{due}")
            system_parts.append("Attività aperte collegate:\n" + "\n".join(lines))

        budget = self.context_token_budget
        system_text = "\n\n".join(system_parts)
        # Se il blocco di sistema da solo sfora, tronca riassunto/memorie, non la persona.
        truncated = False
        if estimate_tokens(system_text) > budget and len(system_parts) > 1:
            head = system_parts[0]
            rest_budget_chars = max(0, (budget - estimate_tokens(head)) * 4)
            rest = "\n\n".join(system_parts[1:])[:rest_budget_chars]
            system_text = head + ("\n\n" + rest if rest else "")
            truncated = True

        remaining = budget - estimate_tokens(system_text)
        chosen: list[dict] = []
        for msg in reversed(recent_pool):
            if len(chosen) >= self.max_context_messages:
                break
            cost = estimate_tokens(msg["content"]) + 4  # overhead ruolo
            if chosen and cost > remaining:
                continue  # salta i messaggi enormi vecchi, tieni quelli che entrano
            if not chosen and cost > remaining:
                # Il messaggio corrente entra sempre, troncato e dichiarato.
                cap = max(200, remaining * 4)
                chosen.append({"role": msg["role"],
                               "content": msg["content"][:cap] + "\n[…messaggio troncato per budget contesto…]"})
                remaining = 0
                truncated = True
                break
            chosen.append({"role": msg["role"], "content": msg["content"]})
            remaining -= cost
        chosen.reverse()

        messages: list[dict] = []
        if system_text:
            messages.append({"role": "system", "content": system_text})
        messages.extend(chosen)
        stats = {
            "messages_used": len(chosen),
            "messages_in_thread": len(all_messages),
            "summary_used": summary_used,
            "summary_kind": thread.get("summary_kind") or None,
            "memories_used": len(memories),
            "learnings_used": len(learnings),
            "graph_lines_used": len(graph_lines),
            "activities_used": len(activities[:5]),
            "tokens_est": sum(estimate_tokens(m["content"]) for m in messages),
            "context_token_budget": budget,
            "truncated": truncated,
            "note": TOKEN_ESTIMATE_NOTE,
        }
        return messages, stats

    # --------------------------------------------------------------- degrado
    def degraded_reply(self, thread_id: str, text: str, reason: str = "budget") -> str:
        """Risposta locale onesta quando il provider non è utilizzabile.

        Usa solo dati reali locali (riassunto, memorie, attività) e dichiara
        che il filo è salvato e la conversazione riprende da qui.
        """
        thread = self.get_thread(thread_id) or {}
        parts: list[str] = []
        if reason == "budget":
            parts.append(
                "Signore, il budget giornaliero di conversazione è esaurito: "
                "per ora rispondo solo con i dati locali, senza chiamare i provider."
            )
        else:
            parts.append(
                "Signore, nessun provider è raggiungibile in questo momento: "
                "rispondo con i dati locali a mia disposizione."
            )
        summary = (thread.get("summary") or "").strip()
        if summary:
            parts.append("Dove eravamo rimasti in questa conversazione:\n" + summary[:1500])
        memories = self._relevant_memories(text, thread.get("project"), [])
        if memories:
            parts.append("Dalla sua memoria, pertinente alla richiesta:\n"
                         + "\n".join(f"- {m['content'][:300]}" for m in memories))
        activities = [
            a for a in self.list_activities(thread_id=thread_id, limit=5)
            if a["status"] not in ("completata", "chiusa", "done")
        ]
        if activities:
            parts.append("Attività aperte collegate: "
                         + "; ".join(a["title"] for a in activities))
        if not summary and not memories and not activities:
            parts.append("Non ho ancora dati locali pertinenti a questa richiesta.")
        parts.append(
            "Il filo è salvato in questo thread: appena il budget si rinnova "
            "(mezzanotte UTC) o un provider torna disponibile, riprendiamo "
            "esattamente da qui, senza perdere il contesto."
        )
        return "\n\n".join(parts)

    # ---------------------------------------------------------------- stato
    def status(self) -> dict:
        now = self._clock()
        with self._lock, self._con() as c:
            threads = c.execute("SELECT COUNT(*) n FROM conv_threads").fetchone()["n"]
            msgs = c.execute("SELECT COUNT(*) n FROM conv_messages").fetchone()["n"]
            open_act = c.execute(
                "SELECT COUNT(*) n FROM conv_activities WHERE status NOT IN ('completata','chiusa','done')"
            ).fetchone()["n"]
            cache = c.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(hits),0) h FROM conv_cache WHERE expires_at>?",
                (now,),
            ).fetchone()
        return {
            "threads": threads, "messages": msgs, "open_activities": open_act,
            "budget": self.budget_status(),
            "cache": {
                "entries": cache["n"], "hits": cache["h"],
                "ttl_seconds": self.cache_ttl_seconds, "heuristic": CACHE_HEURISTIC,
            },
            "config": {
                "context_token_budget": self.context_token_budget,
                "max_context_messages": self.max_context_messages,
                "summary_threshold": self.summary_threshold,
                "summary_keep_recent": self.summary_keep_recent,
                "summary_backend": "callable fornito dal chiamante" if self.summarizer
                                   else "estrattivo locale (dichiarato, non LLM)",
                "memory_score_threshold": self.memory_score_threshold,
                "memory_limit": self.memory_limit,
            },
            "note": TOKEN_ESTIMATE_NOTE,
        }
