"""Workspace JARVIS: sezioni reali, organigramma agenti, auto-learning.

Tabelle additive/idempotenti sullo stesso SQLite esistente: nessuna migrazione
distruttiva, dati e configurazioni precedenti preservati.
"""
from __future__ import annotations
import json, os, sqlite3, threading, time
from pathlib import Path
from typing import Any

SECTIONS = ["jarvis","voce","ufficio","organigramma","memoria","auto-learning","note",
 "progetti","attivita","automazioni","consegne","comunicazioni","calendario","contatti",
 "finanze","documenti","computer","server-cloud","integrazioni","sicurezza","impostazioni"]
SECTION_LABELS = {"jarvis":"JARVIS","voce":"Voce","ufficio":"Ufficio","organigramma":"Organigramma",
 "memoria":"Memoria","auto-learning":"Auto Learning","note":"Note","progetti":"Progetti",
 "attivita":"Attività","automazioni":"Automazioni","consegne":"Consegne","comunicazioni":"Comunicazioni",
 "calendario":"Calendario","contatti":"Contatti","finanze":"Finanze","documenti":"Documenti",
 "computer":"Computer","server-cloud":"Server cloud","integrazioni":"Integrazioni",
 "sicurezza":"Sicurezza","impostazioni":"Impostazioni"}
# kind predefinito per sezione (record reali creabili dall'utente/agenti)
SECTION_KIND = {"note":"nota","progetti":"progetto","attivita":"attivita","automazioni":"automazione",
 "consegne":"consegna","comunicazioni":"comunicazione","calendario":"evento","contatti":"contatto",
 "finanze":"movimento","documenti":"documento","ufficio":"pratica","voce":"sessione-voce"}

ORG_AGENTS = [
 ("executive-manager","Executive Manager","Coordina obiettivi, priorità e deleghe.","planning"),
 ("software-developer","Software Developer","Codice, repository, test e rilasci.","coding"),
 ("system-administrator","System Administrator","PC, processi e prestazioni reali.","system"),
 ("cloud-manager","Cloud Manager","AWS, Oracle, backup e costi cloud.","diagnostics"),
 ("communication-manager","Communication Manager","Email, messaggi e comunicazioni autorizzate.","productivity"),
 ("research-agent","Research Agent","Ricerca e confronto fonti.","research"),
 ("university-tutor","University Tutor","Studio UniMarconi, ripassi e piani.","planning"),
 ("security-manager","Security Manager","Permessi, conferme, audit e rischi.","security"),
 ("creative-director","Creative Director","Contenuti, design e comunicazione visiva.","research"),
 ("personal-assistant","Personal Assistant","Agenda, promemoria e organizzazione personale.","productivity"),
 ("finance-manager","Finance Manager","Finanze, scadenze e monitoraggio spese.","planning"),
 ("memory-manager","Memory Manager","Memoria, preferenze e Knowledge Graph.","memory"),
 ("voice-manager","Voice Manager","Voce, telefonia e conversazione parlata.","productivity"),
]
SEED_PROJECTS = ["GIMZZY Launcher","Dove Guardarlo","FlixIT","JARVIS","Università UniMarconi",
                 "Gestione PC personale","Infrastruttura cloud"]
AUTONOMY_LEVELS = ["consultazione","preparazione","esecuzione-autorizzata","esecuzione-automatica"]

# Integrazioni: stato onesto da presenza credenziali (solo nomi variabili, mai valori)
INTEGRATION_DEFS = [
 ("gmail","Gmail",["GOOGLE_OAUTH_CLIENT_ID","GOOGLE_OAUTH_REFRESH_TOKEN"]),
 ("google-calendar","Google Calendar",["GOOGLE_OAUTH_CLIENT_ID","GOOGLE_OAUTH_REFRESH_TOKEN"]),
 ("google-drive","Google Drive",["GOOGLE_OAUTH_CLIENT_ID","GOOGLE_OAUTH_REFRESH_TOKEN"]),
 ("github","GitHub",["GITHUB_TOKEN"]),
 ("whatsapp","WhatsApp (API ufficiali)",["WHATSAPP_ACCESS_TOKEN","WHATSAPP_PHONE_NUMBER_ID"]),
 ("telegram","Telegram",["TELEGRAM_BOT_TOKEN"]),
 ("discord","Discord",["DISCORD_BOT_TOKEN"]),
 ("aws","AWS",["AWS_ACCESS_KEY_ID","AWS_SECRET_ACCESS_KEY"]),
 ("oracle","Oracle Cloud",["OCI_CONFIG_FILE"]),
 ("cloudflare","Cloudflare",["CLOUDFLARE_API_TOKEN","CLOUDFLARE_ACCOUNT_ID"]),
 ("windows","Windows 11 (client locale)",[]),
 ("browser","Browser",[]),
 ("office","Microsoft Office",["MICROSOFT_OAUTH_REFRESH_TOKEN"]),
 ("pdf","PDF (locale)",[]),
 ("docker","Docker (server)",[]),
 ("ehiweb","Ehiweb VivaVox SIP",["SIP_USERNAME","SIP_PASSWORD"]),
]

class Workspace:
    def __init__(self, db_path: str | Path, memory=None, security=None):
        self.path = Path(db_path); self.memory = memory; self.security = security
        self._lock = threading.RLock()
        with self._lock, self._con() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS ws_items(
              id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT NOT NULL, kind TEXT NOT NULL,
              title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'aperto',
              project TEXT NOT NULL DEFAULT '', due REAL, amount REAL, meta TEXT NOT NULL DEFAULT '{}',
              created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_ws_section ON ws_items(section, id);
            CREATE TABLE IF NOT EXISTS org_agents(
              slug TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, objectives TEXT NOT NULL DEFAULT '',
              instructions TEXT NOT NULL DEFAULT '', tools TEXT NOT NULL DEFAULT '[]',
              legacy_key TEXT NOT NULL DEFAULT 'planning', state TEXT NOT NULL DEFAULT 'ready',
              created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS agent_events(
              id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, kind TEXT NOT NULL,
              detail TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS learnings(
              id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, procedure TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'proposto',
              version INTEGER NOT NULL DEFAULT 1, previous TEXT NOT NULL DEFAULT '',
              created_at REAL NOT NULL, updated_at REAL NOT NULL);
            """); c.commit()
            self._seed(c)
    def _con(self):
        c = sqlite3.connect(self.path, timeout=8); c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA busy_timeout=8000"); return c
    def _seed(self, c):
        now = time.time()
        for slug, name, role, legacy in ORG_AGENTS:
            c.execute("INSERT OR IGNORE INTO org_agents(slug,name,role,objectives,legacy_key,created_at,updated_at)"
                      " VALUES(?,?,?,?,?,?,?)", (slug, name, role, role, legacy, now, now))
        if not c.execute("SELECT 1 FROM ws_items WHERE section='progetti' LIMIT 1").fetchone():
            for p in SEED_PROJECTS:
                c.execute("INSERT INTO ws_items(section,kind,title,body,status,project,created_at,updated_at)"
                          " VALUES('progetti','progetto',?,'Ambiente di lavoro separato con conversazioni, memoria, attività e agenti assegnati.','attivo',?,?,?)",
                          (p, p, now, now))
        c.commit()
    # --- sezioni / record generici reali ---
    def sections(self) -> list[dict]:
        with self._lock, self._con() as c:
            counts = {r["section"]: r["n"] for r in c.execute(
                "SELECT section, COUNT(*) n FROM ws_items GROUP BY section")}
            agents = c.execute("SELECT COUNT(*) n FROM org_agents").fetchone()["n"]
            learn = c.execute("SELECT COUNT(*) n FROM learnings").fetchone()["n"]
        out = []
        for s in SECTIONS:
            n = counts.get(s, 0)
            if s == "organigramma": n = agents
            if s == "auto-learning": n = learn
            out.append({"slug": s, "label": SECTION_LABELS[s], "records": n})
        return out
    @staticmethod
    def _item(r) -> dict:
        d = dict(r); d["meta"] = json.loads(d.get("meta") or "{}"); return d
    def list_items(self, section: str, limit: int = 100) -> list[dict]:
        if section not in SECTIONS: raise ValueError(f"Sezione sconosciuta: {section}")
        with self._lock, self._con() as c:
            rows = c.execute("SELECT * FROM ws_items WHERE section=? ORDER BY id DESC LIMIT ?",
                             (section, int(limit))).fetchall()
        return [self._item(r) for r in rows]
    def create_item(self, section: str, title: str, body: str = "", status: str = "aperto",
                    project: str = "", due: float | None = None, amount: float | None = None,
                    kind: str = "", meta: dict | None = None) -> dict:
        if section not in SECTIONS: raise ValueError(f"Sezione sconosciuta: {section}")
        if not (title or "").strip(): raise ValueError("Titolo vuoto.")
        now = time.time()
        with self._lock, self._con() as c:
            cur = c.execute("INSERT INTO ws_items(section,kind,title,body,status,project,due,amount,meta,created_at,updated_at)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (section, kind or SECTION_KIND.get(section, "record"), title.strip()[:300],
                             body[:20000], status[:40], project[:120], due, amount,
                             json.dumps(meta or {}), now, now)); c.commit(); iid = int(cur.lastrowid)
            r = c.execute("SELECT * FROM ws_items WHERE id=?", (iid,)).fetchone()
        return self._item(r)
    def update_item(self, iid: int, **fields) -> dict | None:
        allowed = {"title","body","status","project","due","amount","kind"}
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not sets: return self.get_item(iid)
        sets["updated_at"] = time.time()
        sql = ", ".join(f"{k}=?" for k in sets)
        with self._lock, self._con() as c:
            c.execute(f"UPDATE ws_items SET {sql} WHERE id=?", (*sets.values(), iid)); c.commit()
        return self.get_item(iid)
    def get_item(self, iid: int) -> dict | None:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM ws_items WHERE id=?", (iid,)).fetchone()
        return self._item(r) if r else None
    def delete_item(self, iid: int) -> bool:
        with self._lock, self._con() as c:
            cur = c.execute("DELETE FROM ws_items WHERE id=?", (iid,)); c.commit()
            return cur.rowcount > 0
    def search(self, query: str, limit: int = 30) -> dict:
        q = f"%{(query or '').strip()}%"
        with self._lock, self._con() as c:
            items = [self._item(r) for r in c.execute(
                "SELECT * FROM ws_items WHERE title LIKE ? OR body LIKE ? ORDER BY id DESC LIMIT ?",
                (q, q, int(limit)))]
            agents = [dict(r) for r in c.execute(
                "SELECT slug,name,role,state FROM org_agents WHERE name LIKE ? OR role LIKE ?", (q, q))]
        memories = []
        if self.memory is not None and (query or "").strip():
            try: memories = self.memory.search(query, limit=10)
            except Exception: memories = []
        return {"query": query, "items": items, "agents": agents, "memories": memories}
    def update_meta(self, iid: int, **patch) -> dict | None:
        """Merge atomico (sotto lock) del meta JSON di un record."""
        with self._lock, self._con() as c:
            r = c.execute("SELECT meta FROM ws_items WHERE id=?", (iid,)).fetchone()
            if not r: return None
            meta = json.loads(r["meta"] or "{}"); meta.update(patch)
            c.execute("UPDATE ws_items SET meta=?,updated_at=? WHERE id=?",
                      (json.dumps(meta), time.time(), iid)); c.commit()
        return self.get_item(iid)
    def items_where(self, section: str | None = None, status: str | None = None,
                    project: str | None = None, due_before: float | None = None,
                    due_after: float | None = None, limit: int = 500) -> list[dict]:
        """Query filtrata sui record (base dei flussi di sezione, sections.py)."""
        sql, args = "SELECT * FROM ws_items WHERE 1=1", []
        if section is not None:
            if section not in SECTIONS: raise ValueError(f"Sezione sconosciuta: {section}")
            sql += " AND section=?"; args.append(section)
        if status is not None: sql += " AND status=?"; args.append(status)
        if project is not None: sql += " AND project=?"; args.append(project)
        if due_before is not None: sql += " AND due IS NOT NULL AND due<=?"; args.append(due_before)
        if due_after is not None: sql += " AND due IS NOT NULL AND due>=?"; args.append(due_after)
        sql += " ORDER BY COALESCE(due, created_at), id LIMIT ?"; args.append(int(limit))
        with self._lock, self._con() as c:
            return [self._item(r) for r in c.execute(sql, args)]
    def flows(self, queue=None, notify=None, adapters=None):
        """Flussi funzionali di sezione (automazioni, finanze, documenti...).

        Import locale per evitare cicli: sections.py usa Workspace in duck-typing.
        Il coordinatore (core/api) puo' costruire SectionFlows direttamente.
        """
        from .sections import SectionFlows
        return SectionFlows(self, queue=queue, notify=notify, adapters=adapters)
    # --- organigramma ---
    def agents(self) -> list[dict]:
        with self._lock, self._con() as c:
            rows = c.execute("SELECT * FROM org_agents ORDER BY name").fetchall()
            out = []
            for r in rows:
                d = dict(r); d["tools"] = json.loads(d["tools"] or "[]")
                d["tasks"] = c.execute("SELECT COUNT(*) n FROM ws_items WHERE section='attivita'"
                                       " AND json_extract(meta,'$.agent')=?", (d["slug"],)).fetchone()["n"]
                d["errors"] = c.execute("SELECT COUNT(*) n FROM agent_events WHERE agent=? AND kind='error'",
                                        (d["slug"],)).fetchone()["n"]
                out.append(d)
        return out
    def agent(self, slug: str) -> dict | None:
        return next((a for a in self.agents() if a["slug"] == slug), None)
    def upsert_agent(self, slug: str, name: str, role: str = "", objectives: str = "",
                     instructions: str = "", tools: list | None = None,
                     legacy_key: str = "planning") -> dict:
        slug = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in slug.lower()).strip("-")
        if not slug or not name.strip(): raise ValueError("Slug/nome agente mancanti.")
        now = time.time()
        with self._lock, self._con() as c:
            c.execute("INSERT INTO org_agents(slug,name,role,objectives,instructions,tools,legacy_key,created_at,updated_at)"
                      " VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(slug) DO UPDATE SET name=excluded.name,"
                      " role=excluded.role, objectives=excluded.objectives, instructions=excluded.instructions,"
                      " tools=excluded.tools, legacy_key=excluded.legacy_key, updated_at=excluded.updated_at",
                      (slug, name.strip(), role, objectives, instructions, json.dumps(tools or []),
                       legacy_key, now, now)); c.commit()
        self.agent_event(slug, "updated", f"Agente {name} creato/aggiornato.")
        return self.agent(slug)
    def set_agent_state(self, slug: str, state: str) -> dict | None:
        if state not in ("ready","working","suspended","error"): raise ValueError(state)
        with self._lock, self._con() as c:
            cur = c.execute("UPDATE org_agents SET state=?,updated_at=? WHERE slug=?",
                            (state, time.time(), slug)); c.commit()
            if not cur.rowcount: return None
        self.agent_event(slug, "state", state)
        return self.agent(slug)
    def delete_agent(self, slug: str) -> bool:
        with self._lock, self._con() as c:
            cur = c.execute("DELETE FROM org_agents WHERE slug=?", (slug,)); c.commit()
            return cur.rowcount > 0
    def agent_event(self, slug: str, kind: str, detail: str = "", result: str = "") -> None:
        with self._lock, self._con() as c:
            c.execute("INSERT INTO agent_events(agent,kind,detail,result,created_at) VALUES(?,?,?,?,?)",
                      (slug, kind, detail[:2000], result[:4000], time.time())); c.commit()
    def agent_history(self, slug: str, limit: int = 50) -> list[dict]:
        with self._lock, self._con() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM agent_events WHERE agent=? ORDER BY id DESC LIMIT ?", (slug, int(limit)))]
    def assign_task(self, slug: str, goal: str, project: str = "") -> dict:
        a = self.agent(slug)
        if not a: raise ValueError(f"Agente sconosciuto: {slug}")
        if a["state"] == "suspended": raise ValueError(f"Agente {a['name']} sospeso.")
        item = self.create_item("attivita", goal[:300], status="assegnata", project=project,
                                meta={"agent": slug, "agent_name": a["name"]})
        self.agent_event(slug, "task-assigned", goal)
        return {"agent": a, "task": item}
    # --- auto learning ---
    def learnings(self) -> list[dict]:
        with self._lock, self._con() as c:
            return [dict(r) for r in c.execute("SELECT * FROM learnings ORDER BY id DESC")]
    def add_learning(self, title: str, procedure: str, source: str = "") -> dict:
        if not title.strip() or not procedure.strip(): raise ValueError("Titolo/procedura vuoti.")
        now = time.time()
        with self._lock, self._con() as c:
            cur = c.execute("INSERT INTO learnings(title,procedure,source,created_at,updated_at) VALUES(?,?,?,?,?)",
                            (title.strip()[:300], procedure[:20000], source[:300], now, now))
            c.commit(); lid = int(cur.lastrowid)
            return dict(c.execute("SELECT * FROM learnings WHERE id=?", (lid,)).fetchone())
    def learning_action(self, lid: int, action: str, procedure: str = "") -> dict | None:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM learnings WHERE id=?", (lid,)).fetchone()
            if not r: return None
            d = dict(r); now = time.time()
            if action == "approve":
                c.execute("UPDATE learnings SET status='approvato',updated_at=? WHERE id=?", (now, lid))
            elif action == "reject":
                c.execute("UPDATE learnings SET status='rifiutato',updated_at=? WHERE id=?", (now, lid))
            elif action == "revise" and procedure.strip():
                c.execute("UPDATE learnings SET previous=procedure,procedure=?,version=version+1,"
                          "status='proposto',updated_at=? WHERE id=?", (procedure[:20000], now, lid))
            elif action == "revert" and d["previous"]:
                c.execute("UPDATE learnings SET procedure=previous,previous='',version=version+1,"
                          "status='proposto',updated_at=? WHERE id=?", (now, lid))
            else: raise ValueError(f"Azione non valida: {action}")
            c.commit()
            return dict(c.execute("SELECT * FROM learnings WHERE id=?", (lid,)).fetchone())
    # --- autonomia / integrazioni ---
    def autonomy(self) -> str:
        if self.memory is None: return "preparazione"
        return str(self.memory.get_setting("autonomy.level", "preparazione"))
    def set_autonomy(self, level: str) -> str:
        if level not in AUTONOMY_LEVELS: raise ValueError(level)
        if self.memory is not None: self.memory.set_setting("autonomy.level", level)
        if self.security is not None: self.security.audit("autonomy", level)
        return level
    def integrations(self) -> list[dict]:
        out = []
        for slug, name, envs in INTEGRATION_DEFS:
            present = [e for e in envs if os.environ.get(e)]
            if not envs: state = "disponibile"
            elif len(present) == len(envs): state = "configurata"
            elif present: state = "parziale"
            else: state = "BLOCCATA DA CREDENZIALI"
            out.append({"slug": slug, "name": name, "state": state,
                        "required_env": envs, "present_env": present,
                        "missing_env": [e for e in envs if e not in present],
                        "note": "Presenza credenziali, non probe: per lo stato "
                                "verificato usare integrations_adapters.AdapterRegistry."})
        return out
    def overview(self) -> dict:
        with self._lock, self._con() as c:
            open_tasks = c.execute("SELECT COUNT(*) n FROM ws_items WHERE section='attivita'"
                                   " AND status NOT IN ('completata','chiusa')").fetchone()["n"]
            upcoming = [self._item(r) for r in c.execute(
                "SELECT * FROM ws_items WHERE due IS NOT NULL AND due>=? ORDER BY due LIMIT 10",
                (time.time(),))]
        overdue = sum(1 for i in self.items_where(section="attivita", due_before=time.time())
                      if i["status"] not in ("completata", "chiusa"))
        return {"sections": self.sections(), "agents": self.agents(),
                "open_tasks": open_tasks, "overdue_tasks": overdue, "upcoming": upcoming,
                "autonomy": self.autonomy(), "integrations": self.integrations(),
                "learnings_pending": sum(1 for l in self.learnings() if l["status"] == "proposto")}
