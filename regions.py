"""On-demand region discovery; no polling, page waits, or DOM attributes."""

import json


def scan_script(registry):
    # Keep actual node identities, so a reordered list cannot silently retarget
    # a generated nth-child selector. The one registry is replaced on each scan.
    return (
        "JSON.stringify((()=>{const key="
        + json.dumps(registry)
        + r""";
const nodes=new Map(); window[key]=nodes;
const landmark='main,nav,aside,section,form,dialog,[role="region"],[role="dialog"],[role="navigation"],[role="main"],[role="complementary"]';
const candidates=Array.from(document.querySelectorAll(landmark));
const walker=document.createTreeWalker(document.body||document.documentElement,NodeFilter.SHOW_ELEMENT);
let e,scanned=0;
while((e=walker.nextNode()) && scanned++<3000){
  if(e.scrollHeight>e.clientHeight+2 || e.scrollWidth>e.clientWidth+2)candidates.push(e);
}
const out=[];
function selector(el){
  if(el.id){const s='#'+CSS.escape(el.id);if(document.querySelectorAll(s).length===1)return s;}
  const parts=[];
  for(let n=el;n&&n.nodeType===1;n=n.parentElement){
    const i=n.parentElement?Array.prototype.indexOf.call(n.parentElement.children,n)+1:1;
    parts.unshift(n.localName+':nth-child('+i+')');
  }
  return parts.join(' > ');
}
for(const el of new Set(candidates)){
  const r=el.getBoundingClientRect(),style=getComputedStyle(el);
  if(!r.width||!r.height||style.visibility==='hidden'||style.display==='none')continue;
  const vertical=/(auto|scroll|overlay)/.test(style.overflowY)&&el.scrollHeight>el.clientHeight+2;
  const horizontal=/(auto|scroll|overlay)/.test(style.overflowX)&&el.scrollWidth>el.clientWidth+2;
  if(!el.matches(landmark)&&!vertical&&!horizontal)continue;
  const labelled=(el.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.textContent||'').join(' ').trim();
  const name=(el.getAttribute('aria-label')||labelled||el.querySelector('h1,h2,h3,h4')?.textContent||el.id||el.getAttribute('role')||el.localName).trim().slice(0,120);
  const id='r'+(out.length+1);nodes.set(id,el);
  out.push({id,selector:selector(el),name,scrollable:{vertical,horizontal}});
  if(out.length===40)break;
}
return {regions:out,limited:scanned>=3000||out.length===40};
})())"""
    )


def check_script(registry, entry):
    return (
        "(()=>{const el=window["
        + json.dumps(registry)
        + "]?.get("
        + json.dumps(entry["id"])
        + ");return !!el&&el.isConnected&&document.querySelector("
        + json.dumps(entry["selector"])
        + ")===el;})()"
    )
