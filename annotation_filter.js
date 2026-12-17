function installBrowserKitMarkers(key, refs, options={}) {
  const overlayId = '__agent_browser_annotations__'; // agent-browser 0.39.1
  window[key]?.observer?.disconnect();
  const position=options.position||'auto';
  const view=options.crop ? {x:options.crop[0],y:options.crop[1],width:options.crop[2],height:options.crop[3]} : {x:0,y:0,width:innerWidth,height:innerHeight};
  const state = {receipt: {version: 1, applied: false, kept: [], suppressed: [], scan_limited: false, content_limited:false, label_position:position}};
  window[key] = state;
  const parent = e => e?.parentElement || e?.getRootNode()?.host;
  const inside = (root, e) => {for(let n=e;n;n=parent(n))if(n===root)return true;return false;};
  const norm = s => String(s || '').replace(/\s+/g, ' ').trim();
  const safeMatch = (e,s) => {try{return e.matches(s);}catch{return false;}};
  const roles = new Set(['button','link','textbox','checkbox','radio','combobox','listbox','menuitem','menuitemcheckbox','menuitemradio','option','searchbox','slider','spinbutton','switch','tab','treeitem','iframe']);
  function role(e) {
    if(e.getAttribute('role'))return e.getAttribute('role').split(/\s+/)[0].toLowerCase();
    if(e.tagName==='LABEL'&&e.control&&['checkbox','radio'].includes(e.control.type))return e.control.type;
    if(e.tagName==='INPUT')return ({checkbox:'checkbox',radio:'radio',button:'button',submit:'button',reset:'button',range:'slider',number:'spinbutton',search:'searchbox',file:'button'}[e.type]||'textbox');
    return ({BUTTON:'button',A:e.hasAttribute('href')?'link':'generic',TEXTAREA:'textbox',SELECT:e.multiple||e.size>1?'listbox':'combobox',OPTION:'option',IFRAME:'iframe',SUMMARY:'button'}[e.tagName]||'generic');
  }
  function names(e) {
    const root=e.getRootNode();
    const labelled=(e.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>root.getElementById?.(id)?.textContent||'').join(' ');
    return [e.getAttribute('aria-label'),labelled,Array.from(e.labels||[]).map(l=>l.textContent).join(' '),e.textContent,e.getAttribute('alt'),e.getAttribute('title'),['button','submit','reset'].includes(e.type)?e.value:''].map(norm).filter(Boolean);
  }
  function hit(x,y) {
    let e=document.elementFromPoint(x,y),next;
    while(e?.shadowRoot?.elementFromPoint&&(next=e.shadowRoot.elementFromPoint(x,y))&&next!==e)e=next;
    return e;
  }
  function owns(e,x,y) {
    let top=hit(x,y);
    if(!inside(e,top))return false;
    for(let n=top;n&&n!==e;n=parent(n)) {
      const r=role(n),s=getComputedStyle(n);
      if((roles.has(r)&&!(e.tagName==='LABEL'&&n===e.control))||['dialog','alertdialog','menu'].includes(r)||s.position==='fixed')return false;
    }
    return true;
  }
  function unavailable(e) {
    if(safeMatch(e,':disabled'))return 'disabled';
    for(let n=e;n;n=parent(n)) {
      if(n.inert||n.hasAttribute('inert'))return 'inert';
      if(n.getAttribute('aria-disabled')==='true')return 'disabled';
      const s=getComputedStyle(n);
      if(s.display==='none'||s.visibility==='hidden'||s.visibility==='collapse'||Number(s.opacity)===0)return 'hidden';
    }
    if(getComputedStyle(e).pointerEvents==='none')return 'pointer_events_none';
    return null;
  }
  function clip(e,r) {
    let b={x:Math.max(0,view.x,r.x),y:Math.max(0,view.y,r.y),right:Math.min(innerWidth,view.x+view.width,r.x+r.width),bottom:Math.min(innerHeight,view.y+view.height,r.y+r.height)};
    for(let n=parent(e);n&&n!==document.documentElement;n=parent(n)) {
      const s=getComputedStyle(n),a=n.getBoundingClientRect();
      if(/hidden|clip|scroll|auto/.test(s.overflowX)){b.x=Math.max(b.x,a.left+n.clientLeft);b.right=Math.min(b.right,a.left+n.clientLeft+n.clientWidth);}
      if(/hidden|clip|scroll|auto/.test(s.overflowY)){b.y=Math.max(b.y,a.top+n.clientTop);b.bottom=Math.min(b.bottom,a.top+n.clientTop+n.clientHeight);}
    }
    return {x:b.x,y:b.y,width:b.right-b.x,height:b.bottom-b.y};
  }
  function roundedShape(e) {
    const shapes=[];let depth=0,supported=true;
    function radius(value,size) {
      const m=String(value).match(/^(\d+(?:\.\d+)?|\.\d+)(px|%)?$/);
      return m ? Number(m[1])*(m[2]==='%'?size/100:1) : null;
    }
    for(let n=e;n;n=parent(n)) {
      if(++depth>40){supported=false;break;}
      const s=getComputedStyle(n);
      if((s.transform&&s.transform!=='none')||(s.rotate&&s.rotate!=='none'&&s.rotate!=='0deg')||
        (s.scale&&s.scale!=='none'&&s.scale!=='1')||(s.zoom&&s.zoom!=='normal'&&Number(s.zoom)!==1)||
        (s.clipPath&&s.clipPath!=='none')){supported=false;break;}
      const clips=/hidden|clip|scroll|auto/.test(s.overflowX)&&/hidden|clip|scroll|auto/.test(s.overflowY);
      if(n!==e&&!clips)continue;
      const r=rect(n.getBoundingClientRect());
      // Ancestor padding curves with borders/scrollbars need a separate model.
      // Only use the exact borderless overflow-box case in this correction.
      if(n!==e&&(['Top','Right','Bottom','Left'].some(side=>parseFloat(s['border'+side+'Width'])>0)||Math.abs(n.clientWidth-r.width)>.5||Math.abs(n.clientHeight-r.height)>.5))continue;
      const corners=[];
      for(const key of ['TopLeft','TopRight','BottomRight','BottomLeft']) {
        const parts=(s['border'+key+'Radius']||'0px').trim().split(/\s+/);
        const x=radius(parts[0],r.width),y=radius(parts[1]||parts[0],r.height);
        if(parts.length>2||x===null||y===null){supported=false;break;}
        corners.push({x,y});
      }
      if(!supported)break;
      if(!corners.some(c=>c.x>0&&c.y>0))continue;
      const [tl,tr,br,bl]=corners;
      // A zero sum imposes no scaling constraint.
      const ratios=[[r.width,tl.x+tr.x],[r.width,bl.x+br.x],[r.height,tl.y+bl.y],[r.height,tr.y+br.y]];
      const factor=Math.min(1,...ratios.filter(([,sum])=>sum>0).map(([size,sum])=>size/sum));
      for(const c of corners){c.x*=factor;c.y*=factor;}
      shapes.push({r,corners});
    }
    function adjust(x,y) {
      if(!supported)return null;
      let changed=false;
      for(const {r,corners} of [...shapes].reverse()) {
        if(x<r.x||x>r.x+r.width||y<r.y||y>r.y+r.height)continue;
        for(let i=0;i<4;i++) {
          const c=corners[i],right=i===1||i===2,bottom=i>=2;
          if(!c.x||!c.y)continue;
          const cx=right?r.x+r.width-c.x:r.x+c.x,cy=bottom?r.y+r.height-c.y:r.y+c.y;
          if((right?x<=cx:x>=cx)||(bottom?y<=cy:y>=cy))continue;
          const distance=Math.hypot((x-cx)/c.x,(y-cy)/c.y);
          if(distance<=1)continue;
          const factor=(1-Math.min(1,Math.min(c.x,c.y)/4)/Math.min(c.x,c.y))/distance;
          x=cx+(x-cx)*factor;y=cy+(y-cy)*factor;changed=true;
        }
      }
      return changed?{x,y}:null;
    }
    return {adjust,supported,available:supported&&shapes.length>0,adjusted:0};
  }
  function exposedBox(e,r,shape) {
    if(r.width<=1||r.height<=1)return null;
    const cache=new Map();
    function point(x,y){
      const k=x+','+y;if(cache.has(k))return cache.get(k);
      let ok=owns(e,x,y);
      if(!ok&&shape.available) {
        const top=hit(x,y),p=shape.adjust(x,y);
        // Only a background ancestor may explain a rounded cutout. A foreign
        // overlay or nested action is still an obstruction. Probe just inside
        // the actual curve as well; never accept a missing corner on its own.
        if(top&&top!==e&&inside(top,e)&&p&&contains(r,{...p,width:0,height:0})&&owns(e,p.x,p.y)) {ok=true;shape.adjusted++;}
      }
      cache.set(k,ok);return ok;
    }
    function clear(b){
      if(b.width<=1||b.height<=1)return false;
      const pad=Math.min(1,b.width/4,b.height/4);
      for(const x of [b.x+pad,b.x+b.width/2,b.x+b.width-pad])
        for(const y of [b.y+pad,b.y+b.height/2,b.y+b.height-pad])if(!point(x,y))return false;
      return true;
    }
    if(clear(r))return r;
    // A partial control gets a smaller exposed patch, never its full obscured
    // outline. Nine bounded cells; no polling or page waits.
    const cells=Array.from({length:3},(_,y)=>Array.from({length:3},(_,x)=>clear({x:r.x+r.width*x/3,y:r.y+r.height*y/3,width:r.width/3,height:r.height/3})));
    let best=null,area=0;
    for(let y=0;y<3;y++)for(let x=0;x<3;x++)for(let h=1;y+h<=3;h++)for(let w=1;x+w<=3;w++) {
      let ok=true;for(let j=y;j<y+h;j++)for(let i=x;i<x+w;i++)if(!cells[j][i])ok=false;
      if(ok&&w*h>area){area=w*h;best={x:r.x+r.width*x/3,y:r.y+r.height*y/3,width:r.width*w/3,height:r.height*h/3};}
    }
    return best;
  }
  function sameBox(a,b){return ['x','y','width','height'].every(k=>Math.abs(a[k]-b[k])<=1.1);}
  const rect = r => ({x:r.x,y:r.y,width:r.width,height:r.height});
  const contains = (a,b) => b.x>=a.x&&b.y>=a.y&&b.x+b.width<=a.x+a.width&&b.y+b.height<=a.y+a.height;
  const overlap = (a,b) => Math.max(0,Math.min(a.x+a.width,b.x+b.width)-Math.max(a.x,b.x))*Math.max(0,Math.min(a.y+a.height,b.y+b.height)-Math.max(a.y,b.y));
  function points(b, test) {
    const pad=Math.min(1,b.width/4,b.height/4);
    for(const x of [b.x+pad,b.x+b.width/2,b.x+b.width-pad])
      for(const y of [b.y+pad,b.y+b.height/2,b.y+b.height-pad])if(!test(x,y))return false;
    return true;
  }
  function badgeLayout(e,paint,number,content,controls,placed,limited,shape) {
    const normal={width:Math.ceil(number.length*7+6),height:16};
    const width=Math.min(normal.width,Math.max(1,paint.width-4)),height=Math.min(normal.height,Math.max(1,paint.height-4));
    const insetX=Math.min(2,(paint.width-width)/2),insetY=Math.min(2,(paint.height-height)/2);
    const font=Math.max(1,Math.min(11,(width-2)/(number.length*.7),height-2));
    const ink = b => content.reduce((n,r)=>n+overlap(b,r),0);
    const collision = b => placed.some(r=>overlap(b,r)>0);
    const candidates=[];
    for(const bottom of [false,true])for(const right of [false,true]) {
        let x=right?paint.x+paint.width-width-insetX:paint.x+insetX,y=bottom?paint.y+paint.height-height-insetY:paint.y+insetY;
        const adjusted=shape.adjust(right?x+width:x,bottom?y+height:y);
        if(adjusted){x=adjusted.x-(right?width:0);y=adjusted.y-(bottom?height:0);}
        const b={x,y,width,height};
        if(contains(view,b)&&contains(paint,b)&&points(b,(px,py)=>owns(e,px,py)))candidates.push({box:b,ink:ink(b),collision:collision(b)});
      }
    candidates.sort((a,b)=>Number(a.collision)-Number(b.collision)||a.ink-b.ink);
    const inner=candidates[0];
    function insideResult(reason) {
      return inner ? {box:inner.box,position:'inside',font,reason,
        content_overlap:inner.ink>0,badge_collision:inner.collision,small:font<9} : null;
    }
    if(position==='inside')return insideResult('inside_requested');
    // An empty corner in a roomy control is less intrusive than an external
    // label. Size alone never makes a text/icon-covered corner preferable.
    const clearInside=!limited&&inner&&!inner.collision&&inner.ink===0&&font>=9&&normal.width*normal.height/(paint.width*paint.height)<=.08;
    if(position==='auto'&&clearInside)
      return insideResult('clear_inside_corner');
    function outsideClear(b) {
      if(!contains(view,b)||!contains(clip(e,b),b)||collision(b))return false;
      // The contact strip replaces pixels already covered by the 2px outline.
      // Subtract only that intersection, not an entire badge-width strip: a
      // wide badge's overhang still needs the ordinary content/hit checks.
      const x=Math.max(b.x,paint.x),y=Math.max(b.y,paint.y);
      const right=Math.min(b.x+b.width,paint.x+paint.width),bottom=Math.min(b.y+b.height,paint.y+paint.height);
      const contact={x,y,width:right-x,height:bottom-y};
      if(contact.width<=0||contact.height<=0||!points(contact,(px,py)=>owns(e,px,py)))return false;
      const exterior=[
        {x:b.x,y:b.y,width:b.width,height:y-b.y},
        {x:b.x,y:bottom,width:b.width,height:b.y+b.height-bottom},
        {x:b.x,y,width:x-b.x,height:bottom-y},
        {x:right,y,width:b.x+b.width-right,height:bottom-y}
      ].filter(r=>r.width>0&&r.height>0);
      if(exterior.some(r=>ink(r)>0||controls.some(c=>overlap(r,c)>0)))return false;
      for(let n=parent(e);n&&!['BODY','HTML'].includes(n.tagName);n=parent(n)) {
        const s=getComputedStyle(n),r=role(n);
        if(n.tagName==='DIALOG'||['dialog','alertdialog','menu','listbox'].includes(r)||safeMatch(n,':popover-open')||['fixed','sticky'].includes(s.position)||(s.position==='absolute'&&s.zIndex!=='auto'))
          if(!contains(rect(n.getBoundingClientRect()),b))return false;
      }
      return exterior.every(r=>points(r,(px,py)=>{
        const top=hit(px,py);
        if(!top||top===e||!inside(top,e))return false;
        // A native modal's backdrop can hit the dialog itself outside its box.
        if(!['HTML','BODY'].includes(top.tagName)&&!contains(rect(top.getBoundingClientRect()),{x:px,y:py,width:0,height:0}))return false;
        return true;
      }));
    }
    function outside(side) {
      if(limited)return null;
      const depth=Math.min(2,side==='above'||side==='below'?paint.height:paint.width);
      const locations=side==='above'||side==='below'
        ? [paint.x,paint.x+paint.width-normal.width].map(x=>({x,y:side==='above'?paint.y-normal.height+depth:paint.y+paint.height-depth,...normal}))
        : [paint.y,paint.y+paint.height-normal.height].map(y=>({x:side==='right'?paint.x+paint.width-depth:paint.x-normal.width+depth,y,...normal}));
      if(shape.available)locations.push(side==='above'||side==='below'
        ? {x:paint.x+(paint.width-normal.width)/2,y:side==='above'?paint.y-normal.height+depth:paint.y+paint.height-depth,...normal}
        : {x:side==='right'?paint.x+paint.width-depth:paint.x-normal.width+depth,y:paint.y+(paint.height-normal.height)/2,...normal});
      for(const b of locations)if(outsideClear(b))return {box:b,position:side,font:11,
        reason:position==='above'&&side==='above'?'above_requested':'clear_'+side,
        content_overlap:false,badge_collision:false,small:false,border_overlap:depth};
      return null;
    }
    const above=outside('above');
    if(above)return above;
    // Preserve a good inside option before trying less familiar outside edges.
    if(clearInside)return insideResult('clear_inside_fallback');
    for(const side of ['right','left','below']) {
      const alternative=outside(side);if(alternative)return alternative;
    }
    return insideResult(limited?'content_scan_limited':'outside_unavailable');
  }
  function filter(root) {
    state.observer.disconnect();
    state.root=root;
    const receipt=state.receipt;
    try {
      const boxes=Array.from(root.children).map(b=>({node:b,ref:'e'+norm(b.firstElementChild?.textContent),box:{x:parseFloat(b.style.left)-scrollX,y:parseFloat(b.style.top)-scrollY,width:parseFloat(b.style.width),height:parseFloat(b.style.height)}}));
      if(boxes.some(b=>!/^e\d+$/.test(b.ref)||!Object.values(b.box).every(Number.isFinite)))throw Error('Unexpected backend annotation overlay structure');
      const index=new Map(),needed=new Set(boxes.map(b=>Math.round(b.box.width)+','+Math.round(b.box.height)));
      const content=[],controls=[],placed=[];
      let scanned=0,textScanned=0;
      function addContent(r){if(r.width>0&&r.height>0&&overlap(r,view)>0){if(content.length<4000)content.push(rect(r));else receipt.content_limited=true;}}
      function scan(scope) {
        const walker=document.createTreeWalker(scope,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT);let e;
        while((e=walker.nextNode())) {
          if(e===root||root.contains(e))continue;
          if(e.nodeType===3) {
            if(!e.textContent.trim()||['SCRIPT','STYLE','NOSCRIPT','TEMPLATE'].includes(e.parentElement?.tagName))continue;
            if(++textScanned>2000){receipt.content_limited=true;continue;}
            try {const range=document.createRange();range.selectNodeContents(e);const rs=range.getClientRects();for(let i=0;i<Math.min(rs.length,32);i++)addContent(rs[i]);if(rs.length>32)receipt.content_limited=true;}
            catch {receipt.content_limited=true;}
            continue;
          }
          if(++scanned>20000){receipt.scan_limited=true;return;}
          const r=e.getBoundingClientRect(),k=Math.round(r.width)+','+Math.round(r.height);
          if(r.width>0&&r.height>0&&overlap(r,view)>0) {
            if(roles.has(role(e)))controls.push(rect(r));
            if(['SVG','IMG','CANVAS','VIDEO','IFRAME'].includes(e.tagName.toUpperCase()))addContent(r);
            // Native field text/scroll offsets are not Range-measurable. Avoid
            // assuming that a populated field has an empty corner.
            if(['INPUT','TEXTAREA'].includes(e.tagName)&&(e.value||e.placeholder))addContent(r);
          }
          if(r.width>0&&r.height>0&&needed.has(k)){
            if(!index.has(k))index.set(k,[]);index.get(k).push({e,box:{x:r.x,y:r.y,width:r.width,height:r.height}});
          }
          if(e.shadowRoot)scan(e.shadowRoot);
          if(receipt.scan_limited)return;
        }
      }
      scan(document.documentElement);
      for(const b of boxes) {
        const meta=refs[b.ref];let reason=null,paint=null,e=null,domBox=null,clipped=null,shape=null;
        if(!meta)reason='outside_snapshot';
        else if(receipt.scan_limited)reason='scan_limit';
        else {
          const k=Math.round(b.box.width)+','+Math.round(b.box.height);
          let matches=(index.get(k)||[]).filter(c=>sameBox(c.box,b.box)&&role(c.e)===String(meta.role||'generic').toLowerCase());
          if(matches.length>1&&norm(meta.name))matches=matches.filter(c=>names(c.e).includes(norm(meta.name)));
          if(matches.length!==1)reason=matches.length?'ambiguous_node':'unresolved_node';
          else {
            e=matches[0].e;domBox=matches[0].box;reason=unavailable(e);
            if(!reason){shape=roundedShape(e);clipped=clip(e,domBox);paint=exposedBox(e,clipped,shape);if(!paint)reason='covered_or_clipped';}
          }
        }
        if(reason){b.node.remove();receipt.suppressed.push({ref:b.ref,reason});continue;}
        const badge=b.node.firstElementChild;
        const layout=badgeLayout(e,paint,badge.textContent,content,controls,placed,receipt.content_limited,shape);
        if(!layout){b.node.remove();receipt.suppressed.push({ref:b.ref,reason:'no_badge_space'});continue;}
        const lb=layout.box;placed.push(lb);
        b.node.style.cssText=`position:absolute;left:${paint.x}px;top:${paint.y}px;width:${paint.width}px;height:${paint.height}px;border:2px solid rgba(255,0,0,.8);box-sizing:border-box;pointer-events:none;overflow:visible;`;
        const radius=({above:'2px 2px 0 0',right:'0 2px 2px 0',left:'2px 0 0 2px',below:'0 0 2px 2px'})[layout.position]||'2px';
        badge.style.cssText=`position:absolute;left:${lb.x-paint.x-2}px;top:${lb.y-paint.y-2}px;width:${lb.width}px;height:${lb.height}px;box-sizing:border-box;overflow:hidden;background:#e00000;color:white;font:bold ${layout.font}px/${lb.height}px monospace;text-align:center;padding:0;border:0;border-radius:${radius};white-space:nowrap;pointer-events:none;`;
        const geometryReason=!sameBox(paint,clipped)?'occluded_patch':!sameBox(clipped,domBox)?'clipped':shape.adjusted?'rounded_corners':'full';
        receipt.kept.push({ref:b.ref,box:paint,partial:!sameBox(paint,b.box),label_position:layout.position,badge:lb,placement_reason:layout.reason,content_overlap:layout.content_overlap,badge_collision:layout.badge_collision,small_badge:layout.small,border_overlap:layout.border_overlap||0,
          source_box:b.box,dom_box:domBox,clipped_box:clipped,geometry_reason:geometryReason,rounded_adjustments:shape.adjusted,rounded_check_supported:shape.supported});
      }
      // MANUAL popovers coexist with site popovers. This temporary layer has no
      // focusable content or pointer events and works above native <dialog>.
      root.style.cssText='position:fixed;inset:0;width:100vw;height:100vh;max-width:none;max-height:none;margin:0;padding:0;border:0;background:transparent;overflow:visible;pointer-events:none;z-index:2147483647;';
      root.setAttribute('aria-hidden','true');
      const style=document.createElement('style');style.textContent='#'+overlayId+'::backdrop{display:none!important;background:transparent!important;pointer-events:none!important}';root.append(style);
      if(typeof root.showPopover!=='function')throw Error('Chrome manual popover support unavailable');
      root.setAttribute('popover','manual');root.showPopover();
      if(!safeMatch(root,':popover-open'))throw Error('Annotation top layer was not opened');
      receipt.applied=true;
    } catch(error) {
      root.style.setProperty('display','none','important');
      receipt.error=String(error);receipt.kept=[];
    }
  }
  state.observer=new MutationObserver(records=>{
    for(const record of records)for(const node of record.addedNodes)if(node.nodeType===1&&node.id===overlayId){filter(node);return;}
  });
  state.observer.observe(document.documentElement,{childList:true});
  return {installed:true,version:1};
}
