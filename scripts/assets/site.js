// 离线 SPA 外壳的前端逻辑。构建时由 htmlsite.page_shell 内联进 index.html（<script> 包裹）。
// 依赖构建端注入的 window.__TREE__（目录树数据）、window.__PACK__（did→pack 号）；
// 正文片段来自 assets/docs/pack-<k>.js（window.__DOCS），搜索索引来自 assets/search-index.js（window.__SIDX__）。
// 分词逻辑必须与构建端 htmlsite.search_tokens 保持一致。
(function(){
  var DOCS = window.__DOCS = window.__DOCS || {};
  var view = document.getElementById('view');
  var tree = document.getElementById('tree');
  var LANDING = view.innerHTML;
  var BASE_TITLE = document.title;

  // ---- 动图：点击播放压缩 GIF；再点停止并移除，释放解码内存（委托，注入新片段后仍生效）----
  document.addEventListener('click', function(e){
    var b = e.target.closest && e.target.closest('.vplay-btn'); if(!b) return;
    var f = b.closest('.vplay'); if(!f) return;
    if(f.dataset.on){
      var g=f.querySelector('.gifvid'); if(g)g.remove();
      var p=f.querySelector('.vposter'); if(p)p.style.display='';
      f.classList.remove('played'); delete f.dataset.on; b.innerHTML='&#9654; 播放动图'; return;
    }
    f.dataset.on='1';
    var img=document.createElement('img'); img.src=f.dataset.gif; img.className='gifvid'; img.decoding='async'; img.alt='动图';
    var p=f.querySelector('.vposter'); if(p)p.style.display='none';
    f.classList.add('played'); b.innerHTML='&#9632; 停止'; f.appendChild(img);
  });

  // ---- 目录树：懒渲染（上千节点不一次性进 DOM；顶层先建，展开分类才建其子）----
  function makeNode(node, depth){
    if(node.s){ var d=document.createElement('div'); d.className='sep'; d.textContent=node.t; return d; }
    if(node.d!=null){ var a=document.createElement('a'); a.className='art'; a.href='#doc-'+node.d; a.setAttribute('data-did',node.d); a.textContent=node.t; return a; }
    var det=document.createElement('details'); det.className='cat'; det._node=node; det._built=false;
    var s=document.createElement('summary'); s.textContent=node.t; det.appendChild(s);
    var kids=document.createElement('div'); kids.className='kids'; det.appendChild(kids);
    det.addEventListener('toggle', function(){ if(det.open && !det._built) populate(det); });
    if(depth===0){ det.open=true; populate(det); }       // 顶层默认展开一层
    return det;
  }
  function populate(det){ det._built=true; var f=document.createDocumentFragment();
    (det._node.c||[]).forEach(function(ch){ f.appendChild(makeNode(ch,1)); }); det.querySelector('.kids').appendChild(f); }
  (function(){ var f=document.createDocumentFragment(); (window.__TREE__||[]).forEach(function(n){ f.appendChild(makeNode(n,0)); }); tree.appendChild(f); })();
  var PATH={}; (function walk(arr, trail){ (arr||[]).forEach(function(n){ if(n.d!=null) PATH[n.d]=trail; else if(n.c) walk(n.c, trail.concat([n])); }); })(window.__TREE__, []);
  function findDet(container, node){ var ch=container.children; for(var i=0;i<ch.length;i++){ if(ch[i].tagName==='DETAILS' && ch[i]._node===node) return ch[i]; } return null; }
  function reveal(did){ var trail=PATH[did]; if(!trail) return null; var container=tree;
    for(var i=0;i<trail.length;i++){ var det=findDet(container, trail[i]); if(!det) return null; det.open=true; if(!det._built) populate(det); container=det.querySelector('.kids'); }
    return container.querySelector('a.art[data-did="'+did+'"]'); }
  function setActive(did){ var prev=tree.querySelector('a.art.active'); if(prev) prev.classList.remove('active');
    var a=reveal(did); if(a){ a.classList.add('active'); a.scrollIntoView({block:'nearest'}); } }

  // ---- 正文片段懒加载（file:// 下用 <script> 而非 fetch）：点一篇才加载，只渲染本篇媒体 ----
  var PACK=window.__PACK__||{}, packState={};    // pk -> 'loaded' | [deliver…]（加载中，排队）
  function ensureDoc(did, cb){
    if(DOCS[did]!=null){ cb(DOCS[did]); return; }
    var pk=PACK[did]; if(pk==null){ cb(null); return; }
    var deliver=function(){ cb(DOCS[did]!=null?DOCS[did]:null); };   // 闭包捕获各自的 did
    var st=packState[pk];
    if(st==='loaded'){ deliver(); return; }
    if(st){ st.push(deliver); return; }            // 同一 pack 正在载 -> 排队，只载一次
    packState[pk]=[deliver];
    var s=document.createElement('script'); s.src='assets/docs/pack-'+pk+'.js';
    s.onload=function(){ var q=packState[pk]; packState[pk]='loaded'; q.forEach(function(f){f();}); };
    s.onerror=function(){ var q=packState[pk]; packState[pk]=null; q.forEach(function(f){f();}); };
    document.head.appendChild(s); }
  function highlight(root, raw){ var ql=raw.toLowerCase(), first=null, w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,null), ns=[];
    while(w.nextNode()){ var n=w.currentNode, pn=n.parentNode&&n.parentNode.nodeName;
      if(pn!=='SCRIPT'&&pn!=='STYLE'&&pn!=='MARK'&&n.nodeValue.toLowerCase().indexOf(ql)>=0) ns.push(n); }
    ns.forEach(function(n){ var t=n.nodeValue, lt=t.toLowerCase(), i=lt.indexOf(ql); if(i<0)return; var fr=document.createDocumentFragment(), last=0;
      while(i>=0){ fr.appendChild(document.createTextNode(t.slice(last,i))); var m=document.createElement('mark'); m.className='hit'; m.textContent=t.slice(i,i+ql.length); fr.appendChild(m); if(!first)first=m; last=i+ql.length; i=lt.indexOf(ql,last); }
      fr.appendChild(document.createTextNode(t.slice(last))); n.parentNode.replaceChild(fr,n); });
    if(first) first.scrollIntoView({block:'center'}); }
  function showDoc(did, q){ ensureDoc(did, function(html){
      view.innerHTML = html || '<p class="err">未能加载该文章片段（doc-'+did+'）。</p>';
      window.scrollTo(0,0); setActive(did);
      var h1=view.querySelector('h1'); document.title=(h1?h1.textContent+' · ':'')+BASE_TITLE;
      if(q) highlight(view, q); }); }
  function showLanding(){ view.innerHTML=LANDING; window.scrollTo(0,0); var a=tree.querySelector('a.art.active'); if(a)a.classList.remove('active'); document.title=BASE_TITLE; }
  function route(initial){ var h=location.hash.replace(/^#/,''), m=h.match(/^doc-(.+)$/);
    if(m){ showDoc(m[1], window.__pendingQ); window.__pendingQ=null; } else if(initial || h===''){ showLanding(); } }
  window.addEventListener('hashchange', function(){ route(false); });

  // ---- 搜索：倒排索引 + CJK 二元分词（与构建端同一套），查询为命中而非线性扫；标题命中优先 ----
  function tokenize(s){ s=s.toLowerCase(); var toks=[], m, re1=/[a-z0-9]+/g, re2=/[一-鿿]+/g;
    while((m=re1.exec(s))) toks.push(m[0]);
    while((m=re2.exec(s))){ var run=m[0]; if(run.length===1) toks.push(run); else for(var i=0;i<run.length-1;i++) toks.push(run.substr(i,2)); }
    return toks; }
  function inter(a,b){ var r=[],i=0,j=0; while(i<a.length&&j<b.length){ if(a[i]===b[j]){r.push(a[i]);i++;j++;} else if(a[i]<b[j])i++; else j++; } return r; }
  function interAll(map, toks){ var lists=[]; for(var i=0;i<toks.length;i++){ var p=map[toks[i]]; if(!p) return []; lists.push(p); }
    if(!lists.length) return []; lists.sort(function(a,b){return a.length-b.length;}); var acc=lists[0]; for(var i=1;i<lists.length&&acc.length;i++) acc=inter(acc, lists[i]); return acc; }
  (function(){
    var box=document.getElementById('search-box'), panel=document.getElementById('search-results'); if(!box)return;
    var loaded=false, loading=false, q=[], timer=null;
    function ensure(cb){ if(loaded){cb();return;} q.push(cb); if(loading)return; loading=true;
      var s=document.createElement('script'); s.src='assets/search-index.js';
      s.onload=function(){loaded=true;q.forEach(function(f){f();});q=[];}; s.onerror=function(){loading=false;}; document.head.appendChild(s); }
    function esc(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
    function render(raw){ var X=window.__SIDX__; if(!X) return; var D=X.D, ql=raw.toLowerCase(), toks=tokenize(raw), T, B, i;
      if(raw.length<2 || !toks.length){ T=[]; for(i=0;i<D.length;i++){ if(D[i][1].toLowerCase().indexOf(ql)>=0){ T.push(i); if(T.length>=50) break; } } B=[]; }
      else { T=interAll(X.T, toks); var b=interAll(X.B, toks), ts={}; for(i=0;i<T.length;i++) ts[T[i]]=1; B=[]; for(i=0;i<b.length;i++){ if(!ts[b[i]]) B.push(b[i]); } }
      var h='', cap=50, shown=0;
      function row(i){ var did=D[i][0]; return '<a class="sr" href="#doc-'+did+'" data-did="'+esc(did)+'" data-q="'+esc(raw)+'"><span class="sr-t">'+esc(D[i][1])+'</span></a>'; }
      for(i=0;i<T.length&&shown<cap;i++,shown++) h+=row(T[i]);
      if(T.length&&B.length&&shown<cap) h+='<div class="sr-sep">正文匹配</div>';
      for(i=0;i<B.length&&shown<cap;i++,shown++) h+=row(B[i]);
      var total=T.length+B.length; if(total>cap) h+='<div class="sr-sep">… 共 '+total+' 条，仅列前 '+cap+'</div>';
      panel.innerHTML = h || '<div class="sr-none">无匹配</div>'; panel.hidden=false; }
    function run(){ var raw=box.value.trim(); if(!raw){ panel.hidden=true; panel.innerHTML=''; return; }
      if(!loaded){ panel.innerHTML='<div class="sr-none">正在加载搜索索引…</div>'; panel.hidden=false; }   // 索引是懒加载的（首次搜索才注入，大产品几 MB）
      ensure(function(){ render(raw); }); }
    box.addEventListener('input', function(){ clearTimeout(timer); timer=setTimeout(run, 120); });   // 防抖
    box.addEventListener('focus', function(){ ensure(function(){}); });
    panel.addEventListener('click', function(e){ var a=e.target.closest('.sr'); if(!a)return; e.preventDefault();
      var did=a.getAttribute('data-did'); window.__pendingQ=a.getAttribute('data-q')||''; panel.hidden=true;
      if(location.hash==='#doc-'+did){ showDoc(did, window.__pendingQ); window.__pendingQ=null; } else location.hash='doc-'+did; });
    document.addEventListener('click', function(e){ if(!e.target.closest('#search-wrap')) panel.hidden=true; });
  })();

  // ---- 侧栏宽度可拖拽 + 记忆（拖右缘手柄；双击复位 300px）----
  (function(){ var drag=document.getElementById('drag'); if(!drag)return; var KEY='fr_navw', MIN=180, MAX=640;
    function setW(w){ document.documentElement.style.setProperty('--navw', Math.max(MIN,Math.min(MAX,w))+'px'); }
    try{ var w=localStorage.getItem(KEY); if(w) setW(parseInt(w,10)); }catch(e){}
    var on=false;
    drag.addEventListener('mousedown', function(e){ on=true; drag.classList.add('dragging'); document.body.classList.add('resizing'); e.preventDefault(); });
    window.addEventListener('mousemove', function(e){ if(on) setW(e.clientX); });
    window.addEventListener('mouseup', function(){ if(!on)return; on=false; drag.classList.remove('dragging'); document.body.classList.remove('resizing');
      try{ localStorage.setItem(KEY, parseInt(getComputedStyle(document.documentElement).getPropertyValue('--navw'),10)); }catch(e){} });
    drag.addEventListener('dblclick', function(){ setW(300); try{localStorage.setItem(KEY,300);}catch(e){} });
  })();

  route(true);
})();
