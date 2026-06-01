from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .review import ReviewStore


class DecisionInput(BaseModel):
    decision: str
    note: str = ""


def create_app(runs_dir: Path) -> FastAPI:
    store = ReviewStore(runs_dir)
    app = FastAPI(title="Anki Star Review", version="0.1.0")

    @app.get("/", response_class=HTMLResponse)
    async def home() -> str:
        return REVIEW_HTML

    @app.get("/api/runs")
    async def list_runs() -> list[dict[str, object]]:
        return store.list_runs()

    @app.get("/api/runs/{run_id}/cards")
    async def cards(run_id: str) -> list[dict[str, object]]:
        try:
            return store.cards(run_id)
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="Run not found") from error

    @app.post("/api/runs/{run_id}/cards/{card_id}/decision")
    async def decision(run_id: str, card_id: str, payload: DecisionInput) -> dict[str, str]:
        try:
            return store.decide(run_id, card_id, payload.decision, payload.note)
        except (FileNotFoundError, KeyError) as error:
            raise HTTPException(status_code=404, detail="Run or card not found") from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    return app


REVIEW_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>Anki Star Review</title>
<style>
body{background:#0b1120;color:#e2e8f0;font:15px system-ui;margin:0}
header{padding:20px 28px;background:#111827;display:flex;gap:20px;align-items:center}
select,button,textarea{background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:7px;padding:8px}
main{max-width:1080px;margin:auto;padding:24px}.card{background:#111827;border:1px solid #1e293b;
padding:18px;margin:14px 0;border-radius:10px}.front{font-size:20px;font-weight:600}.core{border-left:3px solid #38bdf8;
padding:10px;margin:12px 0;background:#172033}.source{white-space:pre-wrap;background:#0f172a;color:#94a3b8;
padding:10px;margin-top:10px}.tag{color:#7dd3fc}.tier_a{color:#4ade80}.tier_b{color:#facc15}
.tier_c,.tier_d{color:#f87171}button{margin-right:8px;cursor:pointer}
</style></head><body><header><strong>Anki Star 审核台</strong><select id="runs"></select>
<span id="summary"></span></header><main id="cards"></main>
<script>
const runs=document.querySelector('#runs'), cards=document.querySelector('#cards'), summary=document.querySelector('#summary');
async function init(){const data=await fetch('/api/runs').then(r=>r.json()); data.forEach(x=>{
let o=document.createElement('option');o.value=x.run_id;o.textContent=x.run_id+' / '+x.source_file;runs.append(o)});
if(data.length){runs.value=data[0].run_id; load()} else {cards.textContent='尚无运行结果。'}}
async function load(){const data=await fetch(`/api/runs/${runs.value}/cards`).then(r=>r.json());
summary.textContent=`${data.length} 张候选卡`; cards.innerHTML=''; data.forEach(c=>{
let d=document.createElement('div');d.className='card';let v=c.validation||{};
d.innerHTML=`<div class="front">${c.front}</div><div class="core">${c.back.core_answer}</div>
<div>${c.back.analogy||''}</div><div>${c.back.boundary||''}</div>
<div class="${v.overall}">${v.overall||''} | Q=${v.quality_score||''} | 溯源=${v.groundedness||''}
${c.review ? ' | 审核='+c.review.decision : ''}</div>
<div class="source">${c.source_quotes.map(s=>s.span_id+'\\n'+s.text).join('\\n\\n')}</div>
<p><button data-v="accepted">接受</button><button data-v="rejected">拒绝</button></p>`;
d.querySelectorAll('button').forEach(b=>b.onclick=()=>decide(c.card_id,b.dataset.v)); cards.append(d)})}
async function decide(id, decision){await fetch(`/api/runs/${runs.value}/cards/${id}/decision`,{
method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({decision})});load()}
runs.onchange=load;init();
</script></body></html>"""
