"""Memory Engine persistente: categorie, CRUD, export, ricerca contestuale locale.

Recupero: TF-IDF reale calcolato sul corpus (IDF dai documenti salvati) +
embedding hash locale 256d; se `sentence-transformers` è installato usa i suoi
embedding reali locali. Nessun servizio esterno; il backend è sempre dichiarato
(`semantic_backend`), mai travestito da modello neurale quando non lo è.

Ogni ricordo ha provenienza (source, created_by, confidence -> reliability).
Fatti strutturati (subject/predicate/value, espliciti o estratti da pattern
dichiarati) in contraddizione con un ricordo attivo non lo sovrascrivono:
nascono `contested`, esclusi dal recupero, e solo un'approvazione esplicita
(`resolve_contradiction`) li promuove a supersessione del vecchio.
"""
from __future__ import annotations
import hashlib, json, math, re, sqlite3, threading, time
from pathlib import Path
from typing import Any

CATEGORIES = ("short_term","long_term","preference","conversation","project","activity","semantic","episodic")
_TOKEN = re.compile(r"[a-zà-ÿ0-9_'-]{3,}", re.I)
_SECRET = re.compile(r"(?i)(password|api[-_ ]?key|token|secret|seed|iban|cvv)\s*[:=]\s*\S+")

def _tokens(t: str) -> list[str]: return [x.lower() for x in _TOKEN.findall(t or "")]
def _hash_vec(text: str, dim: int = 256) -> list[float]:
    v = [0.0]*dim
    for tok in _tokens(text):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        v[h % dim] += 1.0
    n = math.sqrt(sum(x*x for x in v)) or 1.0
    return [x/n for x in v]
def _cos(a: list[float], b: list[float]) -> float:
    return sum(x*y for x, y in zip(a, b)) if len(a) == len(b) else 0.0

# Peso di affidabilità per provenienza: Andrea > agenti > import > web.
SOURCE_WEIGHTS = {"user": 1.0, "andrea": 1.0, "chat": 0.95, "agent": 0.7,
                  "system": 0.8, "import": 0.6, "web": 0.5, "unknown": 0.6}
def reliability_of(source: str, confidence: float) -> float:
    base = SOURCE_WEIGHTS.get((source or "unknown").split(":")[0].lower(), 0.6)
    return round(max(0.0, min(1.0, base * max(0.0, min(1.0, float(confidence))))), 4)

_FACT_PATTERNS = [
    # "il mio colore preferito è il blu" / "la mia università è UniMarconi"
    (re.compile(r"(?i)\b(?:il mio|la mia|i miei|le mie)\s+([a-zà-ÿ ]{2,40}?)\s+(?:è|e\'|si chiama)\s+(.+)$"),
     lambda m: ("andrea", m.group(1).strip().lower(), m.group(2).strip(" ."))),
    # "preferisco le risposte brevi"
    (re.compile(r"(?i)\bpreferisco\s+(.+)$"),
     lambda m: ("andrea", "preferenza", m.group(1).strip(" ."))),
    # "JARVIS gira su AWS" -> soggetto esplicito con predicato noto
    (re.compile(r"(?i)^\s*([A-Z][\w .'-]{1,40}?)\s+(gira su|è ospitato su|si trova a|è di proprietà di)\s+(.+)$"),
     lambda m: (m.group(1).strip().lower(), m.group(2).lower(), m.group(3).strip(" ."))),
]
def extract_fact(content: str) -> tuple[str, str, str] | None:
    """Estrazione deterministica dichiarata (pattern), non comprensione LLM."""
    for rx, build in _FACT_PATTERNS:
        m = rx.search(content or "")
        if m:
            subj, pred, val = build(m)
            if subj and pred and val:
                return subj, pred, val
    return None
def _norm_value(v: str) -> str:
    return re.sub(r"\s+", " ", (v or "").strip().lower().strip(" ."))

# --- provenienza citabile (ciclo 4): da dove viene un ricordo, in italiano ---
_MONTHS_IT = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
              "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre")
_SOURCE_HUMAN = {
    "user": "me lo ha detto Lei", "andrea": "me lo ha detto Lei",
    "chat": "è emerso in una nostra conversazione",
    "agent": "lo ha registrato un agente durante un incarico",
    "system": "lo ha registrato il sistema",
    "import": "proviene da un importazione di dati",
    "web": "proviene da una fonte web",
    "unknown": "la fonte non è registrata",
}

def human_date(ts: float | None) -> str:
    """Data in italiano («3 dicembre 2026»), vuota se assente/non valida."""
    if not ts:
        return ""
    try:
        import datetime as _dt
        d = _dt.datetime.fromtimestamp(float(ts), tz=_dt.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return ""
    return f"{d.day} {_MONTHS_IT[d.month - 1]} {d.year}"

def provenance_label(memory: dict) -> str:
    """Citazione naturale e verificabile di un ricordo.

    Es. «me lo ha detto Lei il 3 dicembre 2026 (memoria #12, affidabilità
    1.0)». Mai inventa la fonte: sconosciuta resta dichiarata tale.
    """
    source = str(memory.get("source") or "unknown").split(":")[0].lower()
    who = _SOURCE_HUMAN.get(source, f"fonte registrata: {source}")
    created_by = str(memory.get("created_by") or "").strip()
    if source == "agent" and created_by:
        who = f"lo ha registrato l'agente {created_by.replace('-', ' ')}"
    when = human_date(memory.get("created_at"))
    label = who + (f" il {when}" if when else "")
    bits = [f"fonte: {source}"]
    if memory.get("id") is not None:
        bits.append(f"memoria #{memory['id']}")
    if memory.get("category"):
        bits.append(f"categoria {memory['category']}")
    if memory.get("reliability") is not None:
        bits.append(f"affidabilità {memory['reliability']}")
    if memory.get("status") not in (None, "", "active"):
        bits.append(f"stato {memory['status']}")
    return label + (f" ({', '.join(bits)})" if bits else "")

class MemoryEngine:
    def __init__(self, db_path: str | Path = "data/jarvis_system.sqlite3"):
        self.path = Path(db_path); self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock(); self._embedder = None; self._embedder_checked = False
        with self._lock, self._con() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS memories(
              id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
              content TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '[]', importance REAL NOT NULL DEFAULT 0.5,
              embedding TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_mem_cat ON memories(category, id);
            CREATE TABLE IF NOT EXISTS graph_nodes(
              id TEXT PRIMARY KEY, label TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}');
            CREATE TABLE IF NOT EXISTS graph_edges(
              id INTEGER PRIMARY KEY AUTOINCREMENT, src TEXT NOT NULL, dst TEXT NOT NULL,
              relation TEXT NOT NULL, weight REAL NOT NULL DEFAULT 1.0, UNIQUE(src,dst,relation));
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS routines(
              id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, schedule TEXT NOT NULL,
              action TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_run REAL);
            CREATE TABLE IF NOT EXISTS memory_contradictions(
              id INTEGER PRIMARY KEY AUTOINCREMENT, existing_id INTEGER NOT NULL,
              new_id INTEGER NOT NULL, subject TEXT NOT NULL, predicate TEXT NOT NULL,
              old_value TEXT NOT NULL, new_value TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending', created_at REAL NOT NULL,
              resolved_at REAL, resolution TEXT NOT NULL DEFAULT '');
            """)
            # Colonne additive (provenienza/stato/fatto): DB esistenti preservati.
            cols = {r[1] for r in c.execute("PRAGMA table_info(memories)")}
            for col, ddl in [("source", "TEXT NOT NULL DEFAULT 'unknown'"),
                             ("confidence", "REAL NOT NULL DEFAULT 0.8"),
                             ("created_by", "TEXT NOT NULL DEFAULT ''"),
                             ("status", "TEXT NOT NULL DEFAULT 'active'"),
                             ("superseded_by", "INTEGER"),
                             ("subject", "TEXT NOT NULL DEFAULT ''"),
                             ("predicate", "TEXT NOT NULL DEFAULT ''"),
                             ("value", "TEXT NOT NULL DEFAULT ''")]:
                if col not in cols:
                    c.execute(f"ALTER TABLE memories ADD COLUMN {col} {ddl}")
            c.commit()
    def _con(self):
        c = sqlite3.connect(self.path, timeout=8); c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA busy_timeout=8000"); return c
    # embedding opzionale reale
    def _embed(self, text: str) -> tuple[list[float], str]:
        if not self._embedder_checked:
            self._embedder_checked = True
            try:
                from sentence_transformers import SentenceTransformer  # type: ignore
                self._embedder = SentenceTransformer("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
            except Exception: self._embedder = None
        if self._embedder is not None:
            try: return [float(x) for x in self._embedder.encode(text)], "sentence-transformers locale"
            except Exception: pass
        return _hash_vec(text), "TF-IDF locale sul corpus + embedding hash 256d (sentence-transformers non installato)"
    def semantic_backend(self) -> str:
        _, name = self._embed("probe"); return name
    # CRUD
    def add(self, content: str, category: str = "long_term", title: str = "", tags: list[str] | None = None,
            importance: float = 0.5, source: str = "unknown", confidence: float = 0.8,
            created_by: str = "", subject: str = "", predicate: str = "", value: str = "") -> dict:
        """Salva con provenienza; un fatto in contraddizione nasce `contested`.

        La supersessione del ricordo attivo richiede approvazione esplicita
        (resolve_contradiction): nessuna sovrascrittura silenziosa.
        """
        if category not in CATEGORIES: raise ValueError(f"Categoria non valida: {category}. Valide: {CATEGORIES}")
        clean = _SECRET.sub(r"\1=[REDACTED]", (content or "").strip())
        if not clean: raise ValueError("Contenuto vuoto.")
        if not (subject and predicate and value):
            fact = extract_fact(clean)
            if fact: subject, predicate, value = fact
        vec, backend = self._embed(clean); now = time.time()
        contradiction = None; status = "active"
        with self._lock, self._con() as c:
            conflict = None
            if subject and predicate and value:
                conflict = c.execute(
                    "SELECT * FROM memories WHERE subject=? AND predicate=? AND status='active'"
                    " ORDER BY id DESC LIMIT 1",
                    (subject.lower(), predicate.lower())).fetchone()
                if conflict is not None and _norm_value(conflict["value"]) == _norm_value(value):
                    conflict = None
            if conflict is not None:
                status = "contested"
            cur = c.execute(
                "INSERT INTO memories(category,title,content,tags,importance,embedding,created_at,updated_at,"
                "source,confidence,created_by,status,subject,predicate,value)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (category, title[:200], clean, json.dumps(tags or []), float(importance),
                 json.dumps(vec), now, now, source or "unknown",
                 max(0.0, min(1.0, float(confidence))), created_by, status,
                 subject.lower(), predicate.lower(), value))
            mid = int(cur.lastrowid)
            if conflict is not None:
                cur2 = c.execute(
                    "INSERT INTO memory_contradictions(existing_id,new_id,subject,predicate,"
                    "old_value,new_value,created_at) VALUES(?,?,?,?,?,?,?)",
                    (conflict["id"], mid, subject.lower(), predicate.lower(),
                     conflict["value"], value, now))
                contradiction = {"id": int(cur2.lastrowid), "existing_id": conflict["id"],
                                 "new_id": mid, "subject": subject.lower(),
                                 "predicate": predicate.lower(),
                                 "old_value": conflict["value"], "new_value": value,
                                 "status": "pending",
                                 "note": "Supersessione in attesa di approvazione di Andrea."}
            c.commit()
        out = self.get(mid) or {"id": mid}
        out["embedding_backend"] = backend
        if contradiction: out["contradiction"] = contradiction
        return out

    def get(self, mid: int) -> dict | None:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        return self._row(r) if r else None
    def update(self, mid: int, content: str | None = None, title: str | None = None, category: str | None = None) -> dict | None:
        cur = self.get(mid)
        if not cur: return None
        content = content if content is not None else cur["content"]
        title = title if title is not None else cur["title"]
        category = category or cur["category"]
        if category not in CATEGORIES: raise ValueError(category)
        vec, _ = self._embed(content)
        with self._lock, self._con() as c:
            c.execute("UPDATE memories SET content=?,title=?,category=?,embedding=?,updated_at=? WHERE id=?",
                      (_SECRET.sub(r"\1=[REDACTED]", content), title, category, json.dumps(vec), time.time(), mid)); c.commit()
        return self.get(mid)
    def delete(self, mid: int) -> bool:
        with self._lock, self._con() as c:
            cur = c.execute("DELETE FROM memories WHERE id=?", (mid,)); c.commit(); return cur.rowcount > 0
    def list(self, category: str | None = None, limit: int = 100,
             status: str | None = None) -> list[dict]:
        q = "SELECT * FROM memories WHERE 1=1"; args: list[Any] = []
        if category: q += " AND category=?"; args.append(category)
        if status: q += " AND status=?"; args.append(status)
        q += " ORDER BY id DESC LIMIT ?"; args.append(max(1, limit))
        with self._lock, self._con() as c: rows = c.execute(q, args).fetchall()
        return [self._row(r) for r in rows]
    @staticmethod
    def _row(r) -> dict:
        keys = r.keys()
        source = r["source"] if "source" in keys else "unknown"
        confidence = r["confidence"] if "confidence" in keys else 0.8
        return {"id": r["id"], "category": r["category"], "title": r["title"], "content": r["content"],
                "tags": json.loads(r["tags"] or "[]"), "importance": r["importance"],
                "created_at": r["created_at"], "updated_at": r["updated_at"],
                "source": source, "confidence": confidence,
                "created_by": r["created_by"] if "created_by" in keys else "",
                "reliability": reliability_of(source, confidence),
                "status": r["status"] if "status" in keys else "active",
                "superseded_by": r["superseded_by"] if "superseded_by" in keys else None,
                "subject": r["subject"] if "subject" in keys else "",
                "predicate": r["predicate"] if "predicate" in keys else "",
                "value": r["value"] if "value" in keys else "",
                "citation": provenance_label({
                    "id": r["id"], "category": r["category"], "source": source,
                    "created_by": r["created_by"] if "created_by" in keys else "",
                    "created_at": r["created_at"],
                    "reliability": reliability_of(source, confidence),
                    "status": r["status"] if "status" in keys else "active"})}
    def search(self, query: str, limit: int = 8, category: str | None = None) -> list[dict]:
        """Recupero contestuale: TF-IDF sul corpus + embedding locale + affidabilità.

        Solo ricordi `active`: contestati/superseduti non inquinano il contesto.
        """
        qvec, backend = self._embed(query); qtokens = _tokens(query); qtok = set(qtokens)
        rows = self.list(category, limit=1000, status="active")
        with self._lock, self._con() as c:
            emb = {r["id"]: r["embedding"] for r in c.execute(
                "SELECT id,embedding FROM memories WHERE status='active'").fetchall()}
        docs = {m["id"]: _tokens(m["content"] + " " + m["title"]) for m in rows}
        n_docs = max(1, len(docs))
        df: dict[str, int] = {}
        for toks in docs.values():
            for tok in set(toks): df[tok] = df.get(tok, 0) + 1
        def idf(tok: str) -> float: return math.log((n_docs + 1) / (df.get(tok, 0) + 1)) + 1.0
        def tfidf_vec(toks: list[str]) -> dict[str, float]:
            if not toks: return {}
            counts: dict[str, int] = {}
            for tok in toks: counts[tok] = counts.get(tok, 0) + 1
            vec = {tok: (cnt / len(toks)) * idf(tok) for tok, cnt in counts.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            return {tok: v / norm for tok, v in vec.items()}
        q_tfidf = tfidf_vec(qtokens)
        scored = []
        for m in rows:
            try: vec = json.loads(emb.get(m["id"]) or "[]")
            except Exception: vec = []
            sem = _cos(qvec, vec) if vec else 0.0
            d_tfidf = tfidf_vec(docs[m["id"]])
            tfidf = sum(q_tfidf.get(tok, 0.0) * w for tok, w in d_tfidf.items())
            lex = len(qtok & set(docs[m["id"]])) / max(1, len(qtok))
            score = (0.45 * tfidf + 0.30 * sem + 0.15 * lex
                     + 0.05 * m["importance"] + 0.05 * m["reliability"])
            if score > 0.03:
                scored.append({**m, "score": round(score, 4),
                               "tfidf": round(tfidf, 4),
                               "semantic_backend": backend,
                               "retrieval": "TF-IDF locale sul corpus + embedding locale"})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:max(1, limit)]
    # --- contraddizioni / supersessione approvata ---
    def contradictions(self, status: str | None = "pending") -> list[dict]:
        q = "SELECT * FROM memory_contradictions"; args: list[Any] = []
        if status: q += " WHERE status=?"; args.append(status)
        q += " ORDER BY id DESC"
        with self._lock, self._con() as c:
            return [dict(r) for r in c.execute(q, args).fetchall()]
    def resolve_contradiction(self, contradiction_id: int, approve: bool,
                              resolved_by: str = "andrea") -> dict | None:
        """Approva: il nuovo fatto supersede il vecchio. Rifiuta: resta il vecchio."""
        now = time.time()
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM memory_contradictions WHERE id=?",
                          (contradiction_id,)).fetchone()
            if not r or r["status"] != "pending": return None
            if approve:
                c.execute("UPDATE memories SET status='superseded',superseded_by=?,updated_at=?"
                          " WHERE id=?", (r["new_id"], now, r["existing_id"]))
                c.execute("UPDATE memories SET status='active',updated_at=? WHERE id=?",
                          (now, r["new_id"]))
                resolution = f"supersessione approvata da {resolved_by}"
            else:
                c.execute("UPDATE memories SET status='rejected',updated_at=? WHERE id=?",
                          (now, r["new_id"]))
                resolution = f"supersessione rifiutata da {resolved_by}: resta il ricordo attivo"
            c.execute("UPDATE memory_contradictions SET status=?,resolved_at=?,resolution=?"
                      " WHERE id=?",
                      ("approved" if approve else "rejected", now, resolution, contradiction_id))
            c.commit()
            out = dict(c.execute("SELECT * FROM memory_contradictions WHERE id=?",
                                 (contradiction_id,)).fetchone())
        out["active_memory"] = self.get(r["new_id"] if approve else r["existing_id"])
        return out
    # --- Knowledge Graph usato nel recupero ---
    def graph_context(self, query: str, limit: int = 6) -> dict:
        """Nodi pertinenti alla query + vicini (1 salto): il KG entra nel contesto."""
        qtok = set(_tokens(query))
        g = self.graph()
        def relevant(node: dict) -> bool:
            hay = set(_tokens(node["label"] + " " + node["id"].replace("-", " ")))
            return bool(qtok & hay)
        seeds = [n for n in g["nodes"] if relevant(n)][:limit]
        seed_ids = {n["id"] for n in seeds}
        edges = [e for e in g["edges"] if e["src"] in seed_ids or e["dst"] in seed_ids]
        neighbor_ids = {e["src"] for e in edges} | {e["dst"] for e in edges}
        nodes = [n for n in g["nodes"] if n["id"] in seed_ids | neighbor_ids]
        label = {n["id"]: n["label"] for n in g["nodes"]}
        lines = [f"{label.get(e['src'], e['src'])} —{e['relation']}→ "
                 f"{label.get(e['dst'], e['dst'])}" for e in edges]
        return {"nodes": nodes, "edges": edges, "lines": lines}
    def contextual_recall(self, query: str, limit: int = 5) -> dict:
        """Memorie attive pertinenti + contesto KG, pronti per chat/agenti."""
        return {"query": query, "memories": self.search(query, limit=limit),
                "graph": self.graph_context(query),
                "contradictions_pending": len(self.contradictions("pending")),
                "semantic_backend": self.semantic_backend()}

    # --- trasparenza memoria (ciclo 4) ---
    def explain_memory(self, memory_id: int) -> dict | None:
        """«Come lo sai?»: contenuto + provenienza citabile + contraddizioni."""
        mem = self.get(memory_id)
        if not mem:
            return None
        pending = [c for c in self.contradictions("pending")
                   if memory_id in (c["existing_id"], c["new_id"])]
        return {
            "memory": mem,
            "citation": mem["citation"],
            "explanation": (f"«{mem['content'][:300]}» — {mem['citation']}."),
            "contradictions_pending": pending,
            "note": ("Provenienza dai metadati registrati al salvataggio; "
                     "se la fonte è «unknown» viene dichiarata, mai inventata."),
        }

    def recall_with_provenance(self, query: str, limit: int = 5) -> dict:
        """Recupero con citazione pronta da dire ad Andrea per ogni ricordo.

        Filtra i punteggi di sola importanza/affidabilità senza pertinenza
        reale (TF-IDF ~0): un ricordo non pertinente non è un ricordo.
        Con embedding semantici reali il filtro lessicale non si applica.
        """
        hits = [h for h in self.search(query, limit=limit)
                if h.get("tfidf", 0) > 0.01
                or str(h.get("semantic_backend", "")).startswith(
                    "sentence-transformers locale")]
        return {"query": query, "found": bool(hits),
                "memories": hits,
                "spoken": [f"{h['content'][:200]} ({h['citation']})" for h in hits],
                "honest_empty": (None if hits else
                                 "Non risulta nulla in memoria su questo: "
                                 "non invento un ricordo.")}

    def profile_context(self, query: str = "", limit: int = 6) -> dict:
        """Progetti + abitudini/preferenze noti, con provenienza citabile.

        Progetti dal Knowledge Graph (nodi kind=project e relazioni di
        Andrea), abitudini dalle memorie preference/long_term attive più
        affidabili (o pertinenti alla query). Solo dati reali registrati.
        """
        graph = self.graph()
        label = {n["id"]: n["label"] for n in graph["nodes"]}
        projects = []
        for node in graph["nodes"]:
            if node["kind"] != "project":
                continue
            rels = [f"{label.get(e['src'], e['src'])} —{e['relation']}→ "
                    f"{label.get(e['dst'], e['dst'])}"
                    for e in graph["edges"]
                    if node["id"] in (e["src"], e["dst"])]
            projects.append({"id": node["id"], "label": node["label"],
                             "relations": rels})
        if query.strip():
            habits = [h for h in self.search(query, limit=limit * 2)
                      if h["category"] in ("preference", "long_term", "project")][:limit]
        else:
            habits = []
        if not habits:
            pool = (self.list("preference", limit=50, status="active")
                    + self.list("long_term", limit=50, status="active"))
            pool.sort(key=lambda m: (m["reliability"], m["importance"],
                                     m["created_at"]), reverse=True)
            habits = pool[:limit]
        lines = [f"Progetto noto: {p['label']}" for p in projects]
        lines += [f"Abitudine/preferenza: {h['content'][:200]} ({h['citation']})"
                  for h in habits]
        return {"projects": projects, "habits": habits, "lines": lines,
                "note": "Solo progetti/abitudini registrati, con provenienza; "
                        "assenza dichiarata, mai colmata a intuito."}

    def contradiction_brief(self, contradiction_id: int) -> dict | None:
        """Contraddizione motivata: entrambe le versioni con provenienza.

        JARVIS può dissentire con il motivo (affidabilità/recenza), ma la
        decisione resta di Andrea: qui nessuna supersessione automatica.
        """
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM memory_contradictions WHERE id=?",
                          (contradiction_id,)).fetchone()
        if not r:
            return None
        c = dict(r)
        old, new = self.get(c["existing_id"]), self.get(c["new_id"])
        if not old or not new:
            return None
        reasons = []
        if new["reliability"] != old["reliability"]:
            better = "nuova" if new["reliability"] > old["reliability"] else "vecchia"
            reasons.append(f"la versione {better} ha affidabilità maggiore "
                           f"({max(new['reliability'], old['reliability'])} contro "
                           f"{min(new['reliability'], old['reliability'])})")
        if new["created_at"] > old["created_at"]:
            reasons.append("la nuova versione è più recente "
                           f"({human_date(new['created_at'])} contro "
                           f"{human_date(old['created_at'])})")
        spoken = (
            f"Mi permetto di segnalare una contraddizione su "
            f"«{c['subject']} / {c['predicate']}»: risulta «{c['old_value']}» "
            f"({old['citation']}), ma è arrivata anche la versione "
            f"«{c['new_value']}» ({new['citation']})."
            + (f" Il motivo per cui propendo per una delle due: "
               f"{'; '.join(reasons)}." if reasons else "")
            + " La decisione è sua: finché non approva, resta attiva la "
              "versione precedente.")
        return {"contradiction": c, "existing": old, "new": new,
                "reasons": reasons, "spoken": spoken,
                "decision": "di Andrea (resolve_contradiction), mai automatica"}

    def export(self) -> dict:
        return {"exported_at": time.time(), "memories": self.list(limit=100000), "graph": self.graph()}
    def stats(self) -> dict:
        with self._lock, self._con() as c:
            rows = c.execute("SELECT category, COUNT(*) n FROM memories GROUP BY category").fetchall()
            nodes = c.execute("SELECT COUNT(*) n FROM graph_nodes").fetchone()["n"]
            edges = c.execute("SELECT COUNT(*) n FROM graph_edges").fetchone()["n"]
        with self._lock, self._con() as c:
            by_status = {r["status"]: r["n"] for r in c.execute(
                "SELECT status, COUNT(*) n FROM memories GROUP BY status")}
            pending = c.execute("SELECT COUNT(*) n FROM memory_contradictions"
                                " WHERE status='pending'").fetchone()["n"]
        return {"by_category": {r["category"]: r["n"] for r in rows},
                "by_status": by_status, "contradictions_pending": pending,
                "graph_nodes": nodes, "graph_edges": edges,
                "semantic_backend": self.semantic_backend(), "db_path": str(self.path)}
    # settings / routines
    def set_setting(self, key: str, value: Any) -> None:
        with self._lock, self._con() as c:
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, json.dumps(value))); c.commit()
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock, self._con() as c:
            r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default
    def all_settings(self) -> dict:
        with self._lock, self._con() as c:
            return {r["key"]: json.loads(r["value"]) for r in c.execute("SELECT * FROM settings").fetchall()}
    # Knowledge Graph
    def upsert_node(self, node_id: str, label: str, kind: str, data: dict | None = None) -> dict:
        with self._lock, self._con() as c:
            c.execute("INSERT INTO graph_nodes(id,label,kind,data) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET label=excluded.label,kind=excluded.kind,data=excluded.data",
                      (node_id, label, kind, json.dumps(data or {}))); c.commit()
        return {"id": node_id, "label": label, "kind": kind, "data": data or {}}
    def add_edge(self, src: str, dst: str, relation: str, weight: float = 1.0) -> dict:
        with self._lock, self._con() as c:
            for nid in (src, dst):
                if not c.execute("SELECT 1 FROM graph_nodes WHERE id=?", (nid,)).fetchone():
                    raise ValueError(f"Nodo inesistente: {nid}")
            c.execute("INSERT OR IGNORE INTO graph_edges(src,dst,relation,weight) VALUES(?,?,?,?)", (src,dst,relation,weight)); c.commit()
        return {"src": src, "dst": dst, "relation": relation, "weight": weight}
    def graph(self) -> dict:
        with self._lock, self._con() as c:
            nodes = [{"id":r["id"],"label":r["label"],"kind":r["kind"],"data":json.loads(r["data"] or "{}")}
                     for r in c.execute("SELECT * FROM graph_nodes ORDER BY kind,label").fetchall()]
            edges = [{"src":r["src"],"dst":r["dst"],"relation":r["relation"],"weight":r["weight"]}
                     for r in c.execute("SELECT * FROM graph_edges").fetchall()]
        return {"nodes": nodes, "edges": edges, "counts": {"nodes": len(nodes), "edges": len(edges)}}
    def seed_real_projects(self) -> dict:
        """Nodi reali dichiarati da Andrea nella specifica; idempotente."""
        seed = [("andrea","Andrea","person"),("jarvis","JARVIS","project"),("flixit","FlixIT / doveguardarlo.eu","project"),
                ("gimzzy","GIMZZY Launcher","project"),("bracelli","Centro Sportivo Bracelli Club","project"),
                ("llamacpp","llama.cpp (inferenza autonoma)","system"),("pc","PC Windows 11 (Ryzen 7 9800X3D, RTX 5070 Ti)","system")]
        for nid,label,kind in seed: self.upsert_node(nid,label,kind)
        for src,dst,rel in [("andrea","jarvis","crea"),("andrea","flixit","crea"),("andrea","gimzzy","crea"),
                            ("andrea","bracelli","progetto"),("jarvis","llamacpp","inferenza locale autonoma"),
                            ("jarvis","pc","gira su"),("jarvis","flixit","integra"),("jarvis","gimzzy","integra")]:
            self.add_edge(src,dst,rel)
        return self.graph()
