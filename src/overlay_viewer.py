"""
overlay_viewer.py — self-contained HTML viewer for a vista_overlay.v0 document.

Background: the customer's ORIGINAL PDF page, embedded byte-for-byte and drawn
by pdf.js (falls back to the run's page raster, with a visible notice, when
pdf.js cannot load). Foreground: a separate SVG layer in PDF-point space.
The PDF is never modified; annotations live only in the SVG / JSON.

Click an arrow → its barlist row highlights. Click a row → its arrow(s)
highlight. Approximate placements are dashed and badged "≈ APPROX".
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Dict, List

PDFJS = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js"
PDFJS_WORKER = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js"


def render_overlay_html(docs: List[Dict[str, Any]], pdf_bytes: Dict[str, bytes], raster_bytes: Dict[str, bytes]) -> str:
    payload = []
    for d in docs:
        payload.append({"doc": d, "pdf_b64": base64.b64encode(pdf_bytes[d["job"]]).decode("ascii"),
                        "raster_b64": base64.b64encode(raster_bytes[d["job"]]).decode("ascii")})
    data = json.dumps(payload).replace("</", "<\\/")
    return _TEMPLATE.replace("__DATA__", data).replace("__PDFJS__", PDFJS).replace("__PDFJS_WORKER__", PDFJS_WORKER)


def write_overlay_html(path: Path, docs, pdf_bytes, raster_bytes) -> Path:
    path = Path(path)
    path.write_text(render_overlay_html(docs, pdf_bytes, raster_bytes), encoding="utf-8")
    return path


_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PRO Drawing Overlay</title>
<style>
:root{--bg:#f4f5f7;--panel:#fff;--ink:#1d2330;--muted:#5d6675;--line:#d9dde3;
 --ok:#0f8a4a;--warn:#c27400;--bad:#c62828;--sel:#1f5fd6;--selbg:#e6efff}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15181d;--panel:#1d2128;--ink:#e6e9ee;--muted:#9aa3b2;--line:#323844;--selbg:#22324f}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:13px/1.4 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}
header{padding:10px 16px;border-bottom:1px solid var(--line);display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header h1{font-size:15px;margin:0}
.tabs button{border:1px solid var(--line);background:var(--panel);color:var(--ink);padding:5px 12px;border-radius:6px;cursor:pointer;font-weight:600}
.tabs button.on{border-color:var(--sel);color:var(--sel)}
.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:12px}
.legend span{display:inline-flex;gap:5px;align-items:center}
.sw{width:18px;height:0;border-top:3px solid}
main{display:grid;grid-template-columns:minmax(0,1fr) 430px;gap:12px;padding:12px 16px}
@media (max-width:900px){main{grid-template-columns:1fr}}
.sheet{background:#fff;border:1px solid var(--line);border-radius:8px;overflow:auto;max-height:calc(100vh - 110px)}
.stage{position:relative;transform-origin:0 0}
.stage canvas,.stage img{display:block}
.stage svg{position:absolute;inset:0;width:100%;height:100%}
.notice{padding:6px 10px;background:#fff4e0;color:#7a4a00;font-size:12px;display:none}
.side{display:flex;flex-direction:column;gap:12px;max-height:calc(100vh - 110px);overflow:auto}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.card h2{font-size:13px;margin:0 0 8px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600}
tr.row{cursor:pointer}
tr.row:hover{background:var(--selbg)}
tr.row.sel{background:var(--selbg);outline:2px solid var(--sel);outline-offset:-2px}
.badge{display:inline-block;padding:1px 6px;border-radius:9px;font-size:11px;font-weight:700;border:1px solid}
.b-ok{color:var(--ok);border-color:var(--ok)} .b-warn{color:var(--warn);border-color:var(--warn)} .b-bad{color:var(--bad);border-color:var(--bad)}
.detail dl{display:grid;grid-template-columns:110px 1fr;gap:3px 8px;margin:0}
.detail dt{color:var(--muted)} .detail dd{margin:0;word-break:break-word}
.muted{color:var(--muted)}
.ann{cursor:pointer}
.ann .hit{stroke:transparent;stroke-width:10;fill:none}
.ann.sel .arrow,.ann.sel .tip{stroke:#1f5fd6 !important}
.ann.sel .tag rect{fill:#1f5fd6 !important}
.zoom{display:flex;gap:6px;align-items:center;margin-left:auto}
.zoom button{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:5px;padding:3px 9px;cursor:pointer}
label.tg{display:inline-flex;gap:4px;align-items:center;color:var(--muted);font-size:12px}
</style></head><body>
<header>
 <h1>PRO Drawing Overlay <span class="muted">— prototype, read-only layer</span></h1>
 <div class="tabs" id="tabs"></div>
 <div class="legend">
  <span><i class="sw" style="border-color:#0f8a4a"></i>callout text (OCR-verified)</span>
  <span><i class="sw" style="border-color:#c27400;border-top-style:dashed"></i>arrow to approximate bar location</span>
  <span><i class="sw" style="border-color:#c62828;border-top-style:dotted"></i>model row_bbox (unverified)</span>
 </div>
 <div class="zoom"><label class="tg"><input type="checkbox" id="showModel" checked>model boxes</label>
  <button id="zo">−</button><span id="zl">100%</span><button id="zi">+</button></div>
</header>
<div class="notice" id="notice"></div>
<main>
 <div class="sheet" id="sheet"><div class="stage" id="stage"></div></div>
 <div class="side">
  <div class="card"><h2>Barlist <span class="muted" id="blsrc"></span></h2>
   <table><thead><tr><th>#</th><th>Qty</th><th>Size</th><th>Shape</th><th>Length</th><th>On drawing</th></tr></thead>
   <tbody id="rows"></tbody></table></div>
  <div class="card detail" id="detail"><h2>Selection</h2><p class="muted">Click an arrow on the drawing or a barlist row.</p></div>
 </div>
</main>
<script src="__PDFJS__"></script>
<script>
const DATA = __DATA__;
let cur = 0, zoom = 1, selRow = null, selAnn = null;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const SVGNS = "http://www.w3.org/2000/svg";
function el(n, a, p){const e=document.createElementNS(SVGNS,n);for(const k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e;}

DATA.forEach((d,i)=>{const b=document.createElement("button");b.textContent=d.doc.job;b.onclick=()=>show(i);$("tabs").appendChild(b);});

async function drawBackground(entry, stage){
  const [pw, ph] = entry.doc.source_pdf.page_size_pt;
  const scale = 2.0; // render resolution (CSS size stays in PDF points × zoom)
  try {
    if (!window.pdfjsLib) throw new Error("pdf.js not loaded");
    pdfjsLib.GlobalWorkerOptions.workerSrc = "__PDFJS_WORKER__";
    const bytes = Uint8Array.from(atob(entry.pdf_b64), c => c.charCodeAt(0));
    const pdf = await pdfjsLib.getDocument({data: bytes}).promise;
    const page = await pdf.getPage(1);
    const vp = page.getViewport({scale});
    const c = document.createElement("canvas"); c.width = vp.width; c.height = vp.height;
    c.style.width = pw + "px"; c.style.height = ph + "px";
    await page.render({canvasContext: c.getContext("2d"), viewport: vp}).promise;
    stage.appendChild(c); $("notice").style.display = "none";
    return "pdf";
  } catch (e) {
    const img = document.createElement("img"); img.src = "data:image/png;base64," + entry.raster_b64;
    img.style.width = pw + "px"; img.style.height = ph + "px"; stage.appendChild(img);
    $("notice").textContent = "PDF renderer unavailable (" + e.message + ") — showing the run's page raster of the same page instead. The original PDF is still embedded unchanged.";
    $("notice").style.display = "block";
    return "raster";
  }
}

function statusBadge(s){
  const cls = s==="OCR_VERIFIED"||s==="LINKED" ? "b-ok" : (s==="APPROXIMATE"||s==="OCR_PARTIAL" ? "b-warn" : "b-bad");
  const txt = s==="APPROXIMATE" ? "≈ APPROX" : s;
  return `<span class="badge ${cls}">${esc(txt)}</span>`;
}

async function show(i){
  cur = i; selRow = null; selAnn = null;
  [...$("tabs").children].forEach((b,j)=>b.classList.toggle("on", j===i));
  const entry = DATA[i], doc = entry.doc, stage = $("stage");
  stage.innerHTML = "";
  const [pw, ph] = doc.source_pdf.page_size_pt;
  stage.style.width = pw+"px"; stage.style.height = ph+"px";
  await drawBackground(entry, stage);
  const svg = el("svg", {viewBox:`0 0 ${pw} ${ph}`, id:"layer"}, stage);
  const defs = el("defs", {}, svg);
  for (const [id,col] of [["ah-warn","#c27400"],["ah-sel","#1f5fd6"]]) {
    const m = el("marker",{id, viewBox:"0 0 10 10", refX:"9", refY:"5", markerWidth:"5", markerHeight:"5", orient:"auto-start-reverse"}, defs);
    el("path",{d:"M0,0 L10,5 L0,10 z", fill:col}, m);
  }
  doc.annotations.forEach(a => drawAnn(svg, a));
  drawRows(doc);
  $("detail").innerHTML = '<h2>Selection</h2><p class="muted">Click an arrow on the drawing or a barlist row.</p>';
  applyZoom();
}

function drawAnn(svg, a){
  const g = el("g", {class:"ann", "data-id":a.id}, svg);
  const ev = a.evidence, pl = a.placement;
  const mb = ev.model_row_bbox;
  if (mb && mb.box_pt) {
    const [x0,y0,x1,y1] = mb.box_pt;
    el("rect",{x:x0,y:y0,width:x1-x0,height:y1-y0,fill:"none",stroke:"#c62828","stroke-width":0.8,"stroke-dasharray":"1.5 1.5",class:"model"}, g);
  }
  let start = null;
  if (ev.box_pt) {
    const [x0,y0,x1,y1] = ev.box_pt;
    const ok = ev.status==="OCR_VERIFIED";
    el("rect",{x:x0-1.5,y:y0-1.5,width:x1-x0+3,height:y1-y0+3,rx:1.5,fill:ok?"rgba(15,138,74,.10)":"rgba(194,116,0,.10)",
      stroke:ok?"#0f8a4a":"#c27400","stroke-width":1,"stroke-dasharray":ok?"":"3 2"}, g);
    start = pl.side==="right" ? [x1+1, (y0+y1)/2] : [x0-1, (y0+y1)/2];
  }
  if (pl.point_pt && pl.path_pt && pl.path_pt.length) {
    const pts = pl.path_pt.map(p=>p.join(",")).join(" ");
    el("polyline",{points:pts,fill:"none",stroke:"#c27400","stroke-width":1.6,"stroke-dasharray":"4 2.5",
      "marker-end":"url(#ah-warn)",class:"arrow"}, g);
    el("polyline",{points:pts,class:"hit"}, g);
    const [tx,ty] = pl.point_pt;
    el("circle",{cx:tx,cy:ty,r:5.5,fill:"none",stroke:"#c27400","stroke-width":1.2,"stroke-dasharray":"2 1.5",class:"tip"}, g);
  }
  // tag: mark/size + approx badge, placed beside the callout box
  if (ev.box_pt) {
    const r = a.barlist_link.row || {};
    const label = `${r.mark ? r.mark+" · " : ""}${r.qty ?? "?"} ${r.size ?? ""} ${r.shape ?? ""}${pl.status==="APPROXIMATE"?"  ≈ APPROX":""}`;
    const [x0,y0,x1,y1] = ev.box_pt;
    const tg = el("g",{class:"tag"}, g);
    const w = label.length*3.6+6, tx = x0, ty = y0 - 11;
    el("rect",{x:tx,y:ty,width:w,height:9,rx:2,fill:a.barlist_link.status==="LINKED"?"#c27400":"#c62828"}, tg);
    const t = el("text",{x:tx+3,y:ty+6.7,"font-size":6.2,"font-weight":700,fill:"#fff","font-family":"Helvetica,Arial,sans-serif"}, tg);
    t.textContent = label;
  }
  g.addEventListener("click", e => { e.stopPropagation(); select(a.id, a.barlist_link.row_index); });
}

function drawRows(doc){
  const tb = $("rows"); tb.innerHTML = "";
  $("blsrc").textContent = "(" + doc.barlist.path.split("/").slice(-3).join("/") + ")";
  doc.barlist.rows.forEach((r, i) => {
    const anns = doc.annotations.filter(a => a.barlist_link.row_index === i);
    const where = anns.length ? anns.map(a=>statusBadge(a.placement.status)).join(" ") : '<span class="muted">no drawing location</span>';
    const tr = document.createElement("tr"); tr.className = "row"; tr.dataset.i = i;
    tr.innerHTML = `<td>${esc(r.mark ?? i+1)}</td><td>${esc(r.qty)}</td><td>${esc(r.size)}</td><td>${esc(r.shape)}</td><td>${esc(r.length ?? r.total_length ?? "")}</td><td>${where}</td>`;
    tr.onclick = () => select(null, i);
    tb.appendChild(tr);
  });
}

function select(annId, rowIndex){
  const doc = DATA[cur].doc;
  selRow = rowIndex; selAnn = annId;
  document.querySelectorAll("tr.row").forEach(tr => tr.classList.toggle("sel", Number(tr.dataset.i) === rowIndex));
  const anns = doc.annotations.filter(a => annId ? a.id === annId : a.barlist_link.row_index === rowIndex);
  const ids = new Set(anns.map(a=>a.id));
  document.querySelectorAll(".ann").forEach(g => {
    const on = ids.has(g.dataset.id); g.classList.toggle("sel", on);
    g.querySelectorAll(".arrow").forEach(p => p.setAttribute("marker-end", on ? "url(#ah-sel)" : "url(#ah-warn)"));
  });
  if (!annId) { const g = document.querySelector(".ann.sel .tip") || document.querySelector(".ann.sel rect");
    if (g) g.scrollIntoView({block:"center", inline:"center", behavior:"instant"}); }
  const row = rowIndex != null ? doc.barlist.rows[rowIndex] : null;
  const tr = document.querySelector(`tr.row[data-i="${rowIndex}"]`); if (tr) tr.scrollIntoView({block:"nearest"});
  let h = "<h2>Selection</h2>";
  if (row) h += `<dl><dt>Barlist row</dt><dd>${esc(rowIndex+1)} — ${esc(row.qty)} ${esc(row.size)} ${esc(row.shape)} ${esc(row.length ?? "")}</dd>` +
                (row.review_reason ? `<dt>Row review</dt><dd>${esc(row.review_reason)}</dd>` : "") + "</dl>";
  if (!anns.length) h += '<p class="muted">This row has no drawing location in the overlay (no callout for it on this page, e.g. a shop-default item).</p>';
  anns.forEach(a => {
    const ev = a.evidence, pl = a.placement, mb = ev.model_row_bbox;
    h += `<hr><dl><dt>Annotation</dt><dd>${esc(a.id)} · ${esc(a.label)}</dd>
      <dt>Link</dt><dd>${statusBadge(a.barlist_link.status)} ${esc(a.barlist_link.why||"")}</dd>
      <dt>Extraction text</dt><dd>${esc(ev.extraction_text)}</dd>
      <dt>OCR read here</dt><dd>${ev.ocr_text?esc(ev.ocr_text):'<span class="muted">nothing</span>'}</dd>
      <dt>Evidence pos.</dt><dd>${statusBadge(ev.status)} ${ev.box_pt?esc("["+ev.box_pt.join(", ")+"] pt"):""}${ev.ocr_missing&&ev.ocr_missing.length?"<br><span class='muted'>OCR could not read: "+esc(ev.ocr_missing.join(", "))+"</span>":""}</dd>
      <dt>Model row_bbox</dt><dd>${mb ? (mb.agrees_with_ocr ? statusBadge("OCR_VERIFIED")+" agrees" : '<span class="badge b-bad">DISAGREES</span> ') + esc(" xywh "+mb.xywh.join(",")+" px ("+mb.source+")") : '<span class="muted">none recorded</span>'}</dd>
      <dt>Placement</dt><dd>${statusBadge(pl.status)} ${pl.point_pt?esc("["+pl.point_pt.join(", ")+"] pt"):esc(pl.why||"")}</dd>
      <dt>Meaning</dt><dd class="muted">${esc(pl.meaning)}</dd>
      ${pl.checks?`<dt>Trace checks</dt><dd class="muted">${esc(pl.checks.length_px+" px leader, ends on "+pl.checks.end+", "+pl.checks.agreeing_traces+"/"+pl.checks.accepted_traces+" traces agree")}</dd>`:""}
      ${a.notes.length?`<dt>Notes</dt><dd>${a.notes.map(esc).join("<br>")}</dd>`:""}</dl>`;
  });
  $("detail").innerHTML = h;
}

function applyZoom(){ $("stage").style.transform = `scale(${zoom*1.4})`; $("stage").parentElement.style.minHeight="0";
  const [pw,ph]=DATA[cur].doc.source_pdf.page_size_pt; $("stage").style.marginBottom=(ph*(zoom*1.4-1))+"px"; $("stage").style.marginRight=(pw*(zoom*1.4-1))+"px";
  $("zl").textContent = Math.round(zoom*100)+"%"; }
$("zi").onclick = () => { zoom = Math.min(4, zoom+0.25); applyZoom(); };
$("zo").onclick = () => { zoom = Math.max(0.5, zoom-0.25); applyZoom(); };
$("showModel").onchange = e => document.querySelectorAll(".model").forEach(r => r.style.display = e.target.checked ? "" : "none");
$("sheet").addEventListener("click", () => {});
show(0);
</script></body></html>
"""
