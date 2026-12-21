"""Memory Engine persistente: categorie, CRUD, export, ricerca lessicale+semantica locale.

Semantica: se `sentence-transformers` è installato usa embedding reali locali;
altrimenti fallback dichiarato a vettori TF-IDF/hash locali (nessun servizio esterno).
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
            """); c.commit()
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
        return _hash_vec(text), "fallback locale TF/hash (sentence-transformers non installato)"
    def semantic_backend(self) -> str:
        _, name = self._embed("probe"); return name
    # CRUD
    def add(self, content: str, category: str = "long_term", title: str = "", tags: list[str] | None = None,
            importance: float = 0.5) -> dict:
        if category not in CATEGORIES: raise ValueError(f"Categoria non valida: {category}. Valide: {CATEGORIES}")
        clean = _SECRET.sub(r"\1=[REDACTED]", (content or "").strip())
        if not clean: raise ValueError("Contenuto vuoto.")
        vec, backend = self._embed(clean); now = time.time()
        with self._lock, self._con() as c:
            cur = c.execute("INSERT INTO memories(category,title,content,tags,importance,embedding,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                            (category, title[:200], clean, json.dumps(tags or []), float(importance), json.dumps(vec), now, now))
            c.commit(); mid = int(cur.lastrowid)
        return {"id": mid, "category": category, "title": title, "content": clean, "embedding_backend": backend}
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
    def list(self, category: str | None = None, limit: int = 100) -> list[dict]:
        q = "SELECT * FROM memories"; args: list[Any] = []
        if category: q += " WHERE category=?"; args.append(category)
        q += " ORDER BY id DESC LIMIT ?"; args.append(max(1, limit))
        with self._lock, self._con() as c: rows = c.execute(q, args).fetchall()
        return [self._row(r) for r in rows]
    @staticmethod
    def _row(r) -> dict:
        return {"id": r["id"], "category": r["category"], "title": r["title"], "content": r["content"],
                "tags": json.loads(r["tags"] or "[]"), "importance": r["importance"],
                "created_at": r["created_at"], "updated_at": r["updated_at"]}
    def search(self, query: str, limit: int = 8, category: str | None = None) -> list[dict]:
        qvec, backend = self._embed(query); qtok = set(_tokens(query))
        rows = self.list(category, limit=1000); scored = []
        with self._lock, self._con() as c:
            emb = {r["id"]: r["embedding"] for r in c.execute("SELECT id,embedding FROM memories").fetchall()}
        for m in rows:
            try: vec = json.loads(emb.get(m["id"]) or "[]")
            except Exception: vec = []
            sem = _cos(qvec, vec) if vec else 0.0
            lex = len(qtok & set(_tokens(m["content"] + " " + m["title"]))) / max(1, len(qtok))
            score = 0.65*sem + 0.35*lex + 0.05*m["importance"]
            if score > 0.03: scored.append({**m, "score": round(score,4), "semantic_backend": backend})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:max(1, limit)]
    def export(self) -> dict:
        return {"exported_at": time.time(), "memories": self.list(limit=100000), "graph": self.graph()}
    def stats(self) -> dict:
        with self._lock, self._con() as c:
            rows = c.execute("SELECT category, COUNT(*) n FROM memories GROUP BY category").fetchall()
            nodes = c.execute("SELECT COUNT(*) n FROM graph_nodes").fetchone()["n"]
            edges = c.execute("SELECT COUNT(*) n FROM graph_edges").fetchone()["n"]
        return {"by_category": {r["category"]: r["n"] for r in rows}, "graph_nodes": nodes, "graph_edges": edges,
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
