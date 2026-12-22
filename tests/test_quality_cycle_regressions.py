from pathlib import Path
import httpx
from jarvis.system.cloud import CloudProvider, ProviderRouter, QuotaTracker
from jarvis.system.tools import ROLE_TOOLS, ToolRegistry

ROOT=Path(__file__).resolve().parents[1]

class Fake(CloudProvider):
    def __init__(self,name,events):self.name=name;self.events=events
    def configured(self):return True
    def model_for(self,task):return name_model(self.name)
    def chat(self,messages,task):return {"ok":True,"content":"ok","provider":self.name,"model":self.model_for(task)}
    def chat_stream(self,messages,task,timeout_s=None):
        for e in self.events:
            if isinstance(e,Exception):raise e
            yield {"type":"delta","content":e,"provider":self.name,"model":self.model_for(task),"streaming":True}
def name_model(n):return n+"-model"
class Local:
    def chat_stream(self,*a,**k):raise AssertionError("locale non deve servire se cloud ok")

def router(tmp_path,providers):
    return ProviderRouter(Local(),QuotaTracker(str(tmp_path/"q.sqlite3")),providers=providers)

def test_stream_429_fallback_no_duplicate(tmp_path):
    req=httpx.Request("POST","https://example.invalid")
    err=httpx.HTTPStatusError("429",request=req,response=httpx.Response(429,request=req,headers={"Retry-After":"1"}))
    r=router(tmp_path,[Fake("groq-free",[err]),Fake("cloudflare-workers-ai",["Ciao ","signore."])])
    chunks=list(r.chat_stream([],"ciao","conversation"))
    assert "".join(c.get("content","") for c in chunks)=="Ciao signore."
    assert chunks[-1]["attempted"]==["groq-free","cloudflare-workers-ai"]
    assert r.quota.cooldown_until("groq-free") is not None

def test_stream_partial_error_no_second_provider(tmp_path):
    r=router(tmp_path,[Fake("groq-free",["Parte ",RuntimeError("boom")]),Fake("cloudflare-workers-ai",["duplicato"])])
    chunks=list(r.chat_stream([],"ciao","conversation"))
    assert "".join(c.get("content","") for c in chunks)=="Parte "
    assert chunks[-1]["partial"] is True and chunks[-1]["attempted"]==["groq-free"]

def test_core_uses_cloud_stream_and_filters_paths():
    core=(ROOT/"jarvis/system/core.py").read_text()
    assert "self.providers.chat_stream" in core
    assert "self.router.chat_stream" not in core

def test_ui_stop_and_adaptive_vad():
    ui=(ROOT/"jarvis/system/ui.html").read_text()
    for needle in ["activeSource","controllers:new Set()","c.abort()","this.activeSource.stop()",
                   "generation++","queue.length=0","requiredSilenceMs","vadNoiseFloor",
                   "__jarvisLatencySamples"]:
        assert needle in ui
    assert "},1200)}" not in ui

def test_profiles_tools_matrix(tmp_path):
    org=[k for k in ROLE_TOOLS if "-" in k]
    assert len(org)==13
    reg=ToolRegistry(str(tmp_path/"db.sqlite3"),sandbox_dir=tmp_path/"sandbox")
    assert len(reg.tools)==17
    for slug in org:
        allowed=reg.allowed_tools(slug)
        assert allowed and allowed <= set(reg.tools)
    # sensitive tools require confirmation metadata
    assert reg.tools["workspace_delete"].confirm_action
    assert reg.tools["code_run"].confirm_action
