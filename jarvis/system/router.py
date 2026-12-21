"""Neural Router autonomo: sceglie tra i modelli GGUF propri installati e li carica via llama.cpp.
LM Studio è solo un adattatore opzionale disattivato, mai il percorso principale."""
from __future__ import annotations
import re, time
from dataclasses import dataclass
from typing import Any, Iterator
from .inference import InferenceEngine, hardware
from .models import CATALOG, ModelManager
from .monitor import system_snapshot

PERSONA = ("Lei è JARVIS, assistente personale di Andrea. Si rivolga a lui con il «Lei» e l'appellativo «signore». "
           "Professionale, elegante, calmo, leggermente ironico quando appropriato. Non si comporti da chatbot generico, "
           "non ripeta di essere un'AI. Usi solo dati reali forniti nel contesto: se un dato non è misurato, lo dichiari. "
           "Non dichiari mai completata un'operazione non eseguita e verificata. Risponda in italiano, conciso se vocale.")

_TASK_RULES = [
    ("vision", r"(?i)(schermo|screenshot|immagine|foto|guarda|vedi|finestra)"),
    ("coding", r"(?i)(codice|bug|debug|python|javascript|typescript|repository|github|funzione|compila|test)"),
    ("planning", r"(?i)(pianifica|piano|organizza|roadmap|strategia|progetta)"),
    ("research", r"(?i)(cerca online|ricerca|investiga|confronta|fonti|notizie)"),
    ("reasoning", r"(?i)(dimostra|calcola|analizza|perché|spiega in dettaglio|architettura)"),
]
_FAMILY_HINTS = {
    "coding": ("coder","code","qwen","deepseek"), "vision": ("vision","vl","llava","moondream","qwen2-vl","qwen2.5-vl"),
    "reasoning": ("qwen","ministral","mistral","deepseek","glm"), "fast": ("ministral","llama-3.2","qwen3-4b","qwen2.5-3b","phi"),
    "conversation": ("qwen","ministral","mistral","llama"), "planning": ("qwen","ministral","glm"),
    "research": ("qwen","ministral","glm"),
}

@dataclass(slots=True)
class RouteDecision:
    task: str; complexity: int; model: str | None; reason: str; available: list[str]
    def as_dict(self): return {"task":self.task,"complexity":self.complexity,"model":self.model,
                               "reason":self.reason,"available_models":self.available}

def classify(text: str, has_image: bool = False) -> tuple[str, int]:
    if has_image: return "vision", 3
    task = "conversation"
    for name, pat in _TASK_RULES:
        if re.search(pat, text or ""): task = name; break
    words = len((text or "").split())
    complexity = 1 if words <= 12 else 2 if words <= 40 else 3 if words <= 120 else 4
    if task in ("coding","reasoning","planning"): complexity = max(complexity, 3)
    if complexity == 1 and task == "conversation": task = "fast"
    return task, complexity

def _size_b(model: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*b\b", model.lower())
    return float(m.group(1)) if m else 7.0

ROLE_PREFS = {
 "fast": ["qwen3-4b","ministral-8b","qwen3-8b","qwen25-05b-emergency"],
 "conversation": ["ministral-8b","qwen3-8b","qwen3-4b","qwen25-05b-emergency"],
 "reasoning": ["qwen3-14b","qwen3-8b","ministral-8b"],
 "coding": ["qwen25-coder-14b","qwen3-14b","qwen3-8b"],
 "planning": ["qwen3-14b","qwen3-8b","ministral-8b"],
 "research": ["qwen3-8b","qwen3-14b","ministral-8b"],
 "vision": ["qwen25-vl-7b"],
}

class NeuralRouter:
    """Coordina modelli propri e agenti entro il budget VRAM, senza saturarla."""
    def __init__(self, models: ModelManager | None = None, inference: InferenceEngine | None = None,
                 security=None, lmstudio_adapter_enabled: bool = False):
        self.models = models or ModelManager()
        self.inference = inference or InferenceEngine(self.models, security)
        self.lmstudio_adapter_enabled = lmstudio_adapter_enabled  # opzionale, disattivato
        self.manual_model: str | None = None
    def available_models(self) -> list[str]:
        return [m.id for m in self.models.installed()]
    def route(self, text: str, has_image: bool = False, models: list[str] | None = None) -> RouteDecision:
        task, complexity = classify(text, has_image)
        available = models if models is not None else self.available_models()
        if self.manual_model and self.manual_model in available and not has_image:
            return RouteDecision(task, complexity, self.manual_model,
                                 "Selezione manuale di Andrea.", available)
        if not available:
            return RouteDecision(task, complexity, None,
                "Nessun modello locale installato: scaricarlo dalla sezione Modelli. Nessuna risposta simulata.", [])
        prefs = ROLE_PREFS.get(task, ROLE_PREFS["conversation"])
        hw = hardware(); budget = self.inference.vram_budget_gb
        by_id = {m.id: m for m in CATALOG}
        candidates = [m for m in prefs if m in available] or available
        # Evita modelli che da soli superano il budget se esiste alternativa.
        fitting = [m for m in candidates if by_id[m].vram_gb_est <= budget] or candidates
        best = fitting[0]
        return RouteDecision(task, complexity, best,
            f"Compito {task}, complessità {complexity}/4, budget VRAM {budget} GB, "
            f"RAM libera {hw['ram_available_gb']} GB: {best} tra i modelli propri installati.", available)
    def chat(self, messages: list[dict], text_for_route: str = "", has_image: bool = False) -> dict:
        decision = self.route(text_for_route or (messages[-1]["content"] if messages else ""), has_image)
        if not decision.model:
            return {"ok": False, "decision": decision.as_dict(),
                    "error": "Nessun modello locale installato, signore. Apra la sezione Modelli: JARVIS scarica e verifica il modello scelto.",
                    "catalog": self.models.catalog()}
        out = self.inference.chat(decision.model,
            [{"role":"system","content":PERSONA}, *messages])
        return {**out, "decision": decision.as_dict()}
    def chat_stream(self, messages: list[dict], text_for_route: str = "") -> Iterator[dict]:
        decision = self.route(text_for_route or (messages[-1]["content"] if messages else ""))
        yield {"type": "route", "decision": decision.as_dict()}
        if not decision.model:
            yield {"type": "error", "error": "Nessun modello locale installato, signore. Sezione Modelli per scaricarlo."}; return
        yield from self.inference.chat_stream(decision.model,
            [{"role":"system","content":PERSONA}, *messages])
