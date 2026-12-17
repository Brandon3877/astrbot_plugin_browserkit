"""One-shot popup inspection, folded into the existing page-info evaluation.

No DOM mutation, polling, guessed page waits, or role/name-to-ref matching.
Unknown overlays can always be viewed with bk_observe(labels='off').
"""

FOREGROUND_JS = r"""(()=>{
const visible=el=>{
  const r=el.getBoundingClientRect(),s=getComputedStyle(el);
  return r.width>0&&r.height>0&&r.bottom>0&&r.right>0&&r.top<innerHeight&&r.left<innerWidth&&s.display!=='none'&&s.visibility!=='hidden'&&s.opacity!=='0';
};
const parent=el=>el.parentElement||el.getRootNode()?.host;
const inside=(root,el)=>{for(let n=el;n;n=parent(n))if(n===root)return true;return false;};
const safeMatch=(el,s)=>{try{return el.matches(s);}catch{return false;}};
const hit=(x,y)=>{
  let el=document.elementFromPoint(x,y),next;
  while(el?.shadowRoot?.elementFromPoint&&(next=el.shadowRoot.elementFromPoint(x,y))&&next!==el)el=next;
  return el;
};
const name=el=>(el.getAttribute('aria-label')||(el.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.textContent||'').join(' ').trim()||el.querySelector('h1,h2,h3,h4')?.textContent||el.getAttribute('title')||'').trim().slice(0,120);
const role=el=>el.getAttribute('role')||(el.tagName==='INPUT'?({checkbox:'checkbox',radio:'radio',button:'button',submit:'button',reset:'button',range:'slider',number:'spinbutton',search:'searchbox',file:'file input'}[el.type]||'textbox'):({BUTTON:'button',A:'link',SELECT:'combobox',TEXTAREA:'textbox',DIALOG:'dialog'}[el.tagName]||el.localName));
const selector=el=>{
  if(el.getRootNode()!==document)return null;
  if(el.id&&document.querySelectorAll('#'+CSS.escape(el.id)).length===1)return '#'+CSS.escape(el.id);
  const parts=[];for(let n=el;n&&n.nodeType===1;n=n.parentElement){const i=n.parentElement?Array.prototype.indexOf.call(n.parentElement.children,n)+1:1;parts.unshift(n.localName+':nth-child('+i+')');}return parts.join(' > ');
};
const candidates=[];
function add(el,kind,modal=false){
  if(!visible(el)||candidates.some(c=>c.el===el))return;
  const r=el.getBoundingClientRect(),l=Math.max(0,r.left),t=Math.max(0,r.top),w=Math.min(innerWidth,r.right)-l,h=Math.min(innerHeight,r.bottom)-t;
  const exposed=[[.5,.5],[.2,.2],[.8,.2],[.2,.8],[.8,.8]].some(([x,y])=>inside(el,hit(l+w*x,t+h*y)));
  if(!exposed)return;
  candidates.push({el,kind,modal,rect:{x:r.x,y:r.y,width:r.width,height:r.height}});
}
for(const el of document.querySelectorAll('dialog[open],[role="dialog"],[role="alertdialog"],[aria-modal="true"],[popover],[role="menu"],[role="listbox"]')){
  const nativeModal=safeMatch(el,':modal');
  if(el.hasAttribute('popover')&&!safeMatch(el,':popover-open'))continue;
  // Native SELECT listboxes are regular form controls, not popup windows.
  if(el.tagName==='SELECT')continue;
  add(el,safeMatch(el,':popover-open')?'popover':role(el),nativeModal||el.getAttribute('aria-modal')==='true');
}
// Best-effort recognition for custom overlays without dialog semantics.
// Only actually painted, sizeable positioned panels are candidates; never infer
// that the rest of the page is blocked from this heuristic alone.
if(!candidates.length){
  for(const x of [.2,.5,.8])for(const y of [.2,.5,.8]){
    let el=hit(innerWidth*x,innerHeight*y),depth=0,panel=null;
    for(;el&&depth++<12;el=parent(el)){
      if(el===document.body||el===document.documentElement)break;
      const s=getComputedStyle(el),r=el.getBoundingClientRect();
      if(r.width>=120&&r.height>=60&&r.width<innerWidth*.98&&r.height<innerHeight*.95)panel=el;
      if(['fixed','absolute'].includes(s.position)&&Number(s.zIndex)>=10&&panel){add(panel,'positioned_panel');break;}
    }
  }
}
if(!candidates.length)return null;
// A nested foreground wins over its enclosing dialog. Favor true modals over
// unrelated floating panels. Paint exposure already excludes fully covered ones.
candidates.sort((a,b)=>a.el.contains(b.el)?-1:b.el.contains(a.el)?1:Number(a.modal)-Number(b.modal));
const c=candidates[candidates.length-1],el=c.el;
const modalRoot=c.modal?el:candidates.filter(x=>x.modal&&inside(x.el,el)).at(-1)?.el;
const scopeRoot=modalRoot||el;
const controls='button,a[href],input,select,textarea,[role="button"],[role="link"],[role="checkbox"],[role="combobox"],[role="textbox"],[contenteditable="true"]';
const background=[];let count=0,scanned=0;
if(modalRoot){
  for(const e of document.querySelectorAll(controls)){
    if(++scanned>2000)break;
    // Inert controls still exist behind a native dialog, even if AX omits them.
    if(inside(scopeRoot,e)||!visible(e))continue;
    count++;
    if(background.length<20)background.push({role:role(e),name:(name(e)||e.labels?.[0]?.textContent||e.textContent||e.getAttribute('placeholder')||'').trim().slice(0,100)});
  }
}
return {kind:c.kind,role:role(el),name:name(el),modal:!!modalRoot,selector:selector(scopeRoot),rect:c.rect,
text:(el.innerText||el.textContent||'').trim().slice(0,2400),
background:modalRoot?{context_only:true,items:background,count,limited:count>20||scanned>2000}:null};
})()"""


def foreground_identity(page):
    layer = page.get("foreground")
    if not layer:
        return None
    return tuple(layer.get(k) for k in ("kind", "modal", "selector", "rect"))
