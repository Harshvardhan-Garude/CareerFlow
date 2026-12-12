/* Local, read-only Career Map. No third-party code or external requests. */
(() => {
  'use strict';
  const NS='http://www.w3.org/2000/svg';
  const palette={Candidate:'#246b66',Experience:'#386e9b',Project:'#6374a8',Evidence:'#386e9b',Skill:'#887245',Company:'#51836a',Job:'#287f87',Preparation:'#996c44',ResumeVersion:'#997550',Contact:'#8a6897',ReferralRequest:'#9b687b',Policy:'#777c86'};
  const readable=value=>String(value||'').replace(/([a-z])([A-Z])/g,'$1 $2').replaceAll('_',' ');
  const svg=(name,attrs={})=>{const node=document.createElementNS(NS,name);for(const [key,value] of Object.entries(attrs))node.setAttribute(key,String(value));return node;};
  function element(tag,className,text){const node=document.createElement(tag);if(className)node.className=className;if(text!=null)node.textContent=String(text);return node;}
  function button(label,action,className=''){const node=element('button',className,label);node.type='button';node.addEventListener('click',action);return node;}
  function short(value,max=26){const s=String(value||'');return s.length>max?s.slice(0,max-1)+'…':s;}
  function actionURL(action,mode){
    if(mode==='redacted'||typeof action?.target!=='string')return null;
    if(action.kind==='resume'&&/^\/api\/v2\/runs\/[A-Za-z0-9_-]{1,160}\/resume\/pdf$/.test(action.target))return action.target;
    if(action.kind==='job')try{const u=new URL(action.target);if(u.protocol==='https:'&&!u.username&&!u.password)return u.href;}catch{}
    return null;
  }
  let active=null,generation=0;
  class MapView {
    constructor(host,options){
      this.host=host;this.options=options;this.mode=options.mode;this.nodes=[];this.edges=[];this.byId=new Map();
      this.selected=null;this.query='';this.type='';this.overview=false;this.controller=null;this.request=0;
      this.transform={x:0,y:0,k:1};this.drag=null;this.destroyed=false;this.layoutVersion=0;
      this.build();
    }
    build(){
      this.host.replaceChildren();
      this.root=element('section','career-map');this.root.setAttribute('aria-label','Career Map');this.host.append(this.root);
      const banner=element('div','map-banner');
      const intro=element('div');this.heading=element('h2',null,'Your career, connected.');intro.append(this.heading);
      this.description=element('p','muted','Explore the evidence, opportunities and people behind your next move.');intro.append(this.description);banner.append(intro);
      const privacy=element('div','map-privacy');privacy.append(element('span','pill',this.mode==='redacted'?'REDACTED LIVE STRUCTURE':this.mode==='demo'?'SYNTHETIC DEMONSTRATION':'PRIVATE RELATIONSHIP MEMORY'));
      if(this.mode==='private'){const a=element('a',null,'Open redacted map ↗');a.href='/v3?view=map&mode=redacted';privacy.append(a);}
      banner.append(privacy);this.root.append(banner);
      this.stats=element('div','map-stats');this.root.append(this.stats);
      const controls=element('div','map-controls');
      const searchLabel=element('label',null,'Find a connection');this.search=element('input');this.search.type='search';this.search.placeholder=this.mode==='redacted'?'Search generic labels…':'Search jobs, skills, companies…';this.search.setAttribute('aria-label','Search Career Map');searchLabel.append(this.search);controls.append(searchLabel);
      const typeLabel=element('label',null,'Show');this.filter=element('select');this.filter.setAttribute('aria-label','Filter map by type');typeLabel.append(this.filter);controls.append(typeLabel);
      this.home=button('Focus on you',()=>this.focusHome(),'secondary');controls.append(this.home);
      this.overviewButton=button('Grouped overview',()=>{this.overview=!this.overview;this.transform={x:0,y:0,k:1};this.draw();},'secondary');this.overviewButton.setAttribute('aria-pressed','false');controls.append(this.overviewButton);
      this.root.append(controls);
      this.search.addEventListener('input',()=>{this.query=this.search.value.trim().toLocaleLowerCase();this.renderList();this.draw();});
      this.filter.addEventListener('change',()=>{this.type=this.filter.value;this.renderList();this.draw();});
      this.message=element('p','map-message','Loading local relationship memory…');this.message.setAttribute('role','status');this.root.append(this.message);
      this.workspace=element('div','map-workspace');
      const visual=element('section','map-visual');visual.setAttribute('aria-label','Relationship graph');
      const graphHead=element('div','map-graph-head');this.breadcrumb=element('div');graphHead.append(this.breadcrumb);
      const zoom=element('div','map-zoom');zoom.setAttribute('aria-label','Graph zoom controls');
      zoom.append(button('−',()=>this.zoom(.8),'map-zoom-out'),button('+',()=>this.zoom(1.25),'map-zoom-in'),button('Reset view',()=>{this.transform={x:0,y:0,k:1};this.applyTransform();}));
      zoom.children[0].setAttribute('aria-label','Zoom out');zoom.children[1].setAttribute('aria-label','Zoom in');graphHead.append(zoom);visual.append(graphHead);
      this.canvas=svg('svg',{viewBox:'0 0 1000 650',role:'group','aria-label':'Interactive relationship graph. Select a node, or use the accessible list below.',tabindex:'0',preserveAspectRatio:'xMidYMid meet'});
      const defs=svg('defs'),pattern=svg('pattern',{id:'career-map-dots',width:24,height:24,patternUnits:'userSpaceOnUse'});pattern.append(svg('circle',{cx:1,cy:1,r:1,fill:'#d9e3df'}));defs.append(pattern);this.canvas.append(defs,svg('rect',{width:1000,height:650,fill:'url(#career-map-dots)'}));
      this.viewport=svg('g');this.canvas.append(this.viewport);visual.append(this.canvas);
      visual.append(element('p','map-canvas-help','Drag the background to pan · + / − to zoom · arrow keys to pan · Enter on a node to explore'));
      this.listHeading=element('h3','map-list-heading','Explore connections');visual.append(this.listHeading);
      this.list=element('div','map-node-list');this.list.setAttribute('aria-label','Accessible list of map nodes');visual.append(this.list);
      this.side=element('aside','map-detail');this.side.setAttribute('aria-label','Selected connection details');this.side.setAttribute('tabindex','-1');
      this.workspace.append(visual,this.side);this.root.append(this.workspace);
      this.notes=element('div','map-source-notes');this.root.append(this.notes);
      this.canvas.addEventListener('pointerdown',event=>{
        if(event.button!==0||event.target.closest('[data-map-node],[data-map-group]'))return;
        const box=this.canvas.getBoundingClientRect();this.drag={id:event.pointerId,x:event.clientX,y:event.clientY,tx:this.transform.x,ty:this.transform.y,sx:1000/Math.max(1,box.width),sy:650/Math.max(1,box.height)};
        this.canvas.setPointerCapture?.(event.pointerId);this.canvas.classList.add('panning');
      });
      this.canvas.addEventListener('pointermove',event=>{if(!this.drag||event.pointerId!==this.drag.id)return;this.transform.x=this.drag.tx+(event.clientX-this.drag.x)*this.drag.sx;this.transform.y=this.drag.ty+(event.clientY-this.drag.y)*this.drag.sy;this.applyTransform();});
      const release=()=>{this.drag=null;this.canvas.classList.remove('panning');};this.canvas.addEventListener('pointerup',release);this.canvas.addEventListener('pointercancel',release);
      this.canvas.addEventListener('keydown',event=>{
        if(event.target!==this.canvas)return;
        if(event.key==='+'||event.key==='='){event.preventDefault();this.zoom(1.25);}else if(event.key==='-'){event.preventDefault();this.zoom(.8);}else if(event.key==='0'){event.preventDefault();this.transform={x:0,y:0,k:1};this.applyTransform();}else if(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)){event.preventDefault();this.transform.x+=event.key==='ArrowLeft'?40:event.key==='ArrowRight'?-40:0;this.transform.y+=event.key==='ArrowUp'?40:event.key==='ArrowDown'?-40:0;this.applyTransform();}
      });
    }
    async load(){
      const request=++this.request;this.controller?.abort();this.controller=new AbortController();
      this.message.textContent='Loading local relationship memory…';
      try{
        const response=await fetch('/api/v3/career-map?mode='+encodeURIComponent(this.mode),{method:'GET',headers:{'Accept':'application/json','X-CareerFlow':'1'},signal:this.controller.signal,cache:'no-store'});
        if(!response.ok)throw Error('MAP_UNAVAILABLE');const data=await response.json();
        if(this.destroyed||request!==this.request)return;
        if(data.mode!==this.mode||Boolean(data.redacted)!==(this.mode==='redacted'))throw Error('MAP_MODE_MISMATCH');
        if(!Array.isArray(data.nodes)||!Array.isArray(data.edges))throw Error('MAP_SCHEMA_INVALID');
        this.data=data;this.nodes=data.nodes.filter(n=>typeof n?.id==='string'&&typeof n?.type==='string'&&typeof n?.label==='string').slice(0,500);this.byId=new Map(this.nodes.map(n=>[n.id,n]));
        this.edges=data.edges.filter(edge=>this.byId.has(edge.source)&&this.byId.has(edge.target)).slice(0,1200);
        this.heading.textContent=String(data.title||'Your career, connected.');this.description.textContent=String(data.description||'Select a connection to see its evidence and related work.');
        this.stats.replaceChildren();for(const [number,label] of [[data.counts?.nodes??this.nodes.length,'records'],[data.counts?.edges??this.edges.length,'relationships'],[Object.keys(data.counts?.by_type||{}).length||new Set(this.nodes.map(n=>n.type)).size,'types']]){const item=element('div');item.append(element('strong',null,number),element('span',null,label));this.stats.append(item);}
        const types=[...new Set(this.nodes.map(n=>n.type))].sort();this.filter.replaceChildren();const all=element('option',null,'All types');all.value='';this.filter.append(all);for(const type of types){const option=element('option',null,readable(type)+' ('+this.nodes.filter(n=>n.type===type).length+')');option.value=type;this.filter.append(option);}if(!types.includes(this.type))this.type='';this.filter.value=this.type;
        if(!this.byId.has(this.selected))this.selected=this.nodes.find(n=>n.type.toLowerCase()==='candidate')?.id||this.nodes[0]?.id||null;
        this.notes.replaceChildren();for(const note of data.source_notes||[])this.notes.append(element('p',null,note));
        const source=element('p','small','Memory: '+String(data.provider||'Local graph')+(data.checked_at&&this.mode!=='redacted'?' · Refreshed '+new Date(data.checked_at).toLocaleString():''));this.notes.append(source);
        if(data.counts?.omitted_nodes||data.counts?.omitted_edges)this.notes.append(element('p','small','This bounded projection omits '+(data.counts.omitted_nodes||0)+' nodes and '+(data.counts.omitted_edges||0)+' relationships.'));
        this.message.textContent=this.nodes.length?'Select any node to follow its connections. Search and filters inspect this saved graph without starting work.':'No relationship records are available in this view yet.';
        this.renderDetail();this.renderList();this.draw();
      }catch(error){if(this.destroyed||request!==this.request||error.name==='AbortError')return;this.message.textContent='The map could not be loaded safely. Refresh to retry. Your saved work is unchanged.';this.nodes=[];this.edges=[];this.byId.clear();this.selected=null;this.viewport.replaceChildren();this.side.replaceChildren();this.list.replaceChildren();this.stats.replaceChildren();this.notes.replaceChildren();}
    }
    matches(node){return (!this.type||node.type===this.type)&&(!this.query||[node.label,node.type,node.summary].join(' ').toLocaleLowerCase().includes(this.query));}
    neighbors(id){const pairs=[];for(const edge of this.edges){const other=edge.source===id?edge.target:edge.target===id?edge.source:null;if(other&&other!==id)pairs.push({node:this.byId.get(other),edge,outgoing:edge.source===id});}return pairs;}
    select(id,{focusDetails=false}={}){if(!this.byId.has(id))return;this.selected=id;this.overview=false;this.transform={x:0,y:0,k:1};this.renderDetail();this.renderList();this.draw();if(focusDetails)this.side.focus();}
    focusHome(){this.query='';this.type='';this.search.value='';this.filter.value='';const id=this.nodes.find(n=>n.type.toLowerCase()==='candidate')?.id||this.nodes[0]?.id;if(id)this.select(id);}
    renderList(){
      const filtered=this.nodes.filter(n=>this.matches(n)).sort((a,b)=>a.type.localeCompare(b.type)||a.label.localeCompare(b.label));
      this.listHeading.textContent=(this.query||this.type?'Matching connections':'All connections')+' · '+filtered.length;
      this.list.replaceChildren();
      for(const n of filtered){const item=button('',()=>this.select(n.id,{focusDetails:true}),'map-list-node');item.setAttribute('aria-pressed',String(n.id===this.selected));const dot=element('span','map-type-dot');dot.style.backgroundColor=palette[n.type]||'#677c7a';item.append(dot,element('span','map-list-label',n.label),element('small',null,readable(n.type)));this.list.append(item);}
      if(!filtered.length)this.list.append(element('p','muted','No matching connections. Try a broader search or another type.'));
    }
    renderDetail(){
      this.side.replaceChildren();const n=this.byId.get(this.selected);if(!n){this.side.append(element('p','muted','Select a connection to inspect its relationships.'));return;}
      this.side.append(element('div','eyebrow',readable(n.type)),element('h3',null,n.label));if(n.status&&this.mode!=='redacted')this.side.append(element('span','pill',readable(n.status)));if(n.summary)this.side.append(element('p','map-summary',n.summary));
      const facts=element('dl','map-facts');for(const detail of n.details||[]){facts.append(element('dt',null,detail.label),element('dd',null,detail.value));}this.side.append(facts);
      const actions=element('div','actions');if(this.mode!=='redacted')for(const action of n.actions||[]){
        if(action.kind==='run'&&typeof action.target==='string'&&/^[A-Za-z0-9_-]{1,160}$/.test(action.target)){actions.append(button(String(action.label||'Review preparation'),()=>Promise.resolve(this.options.onRun?.(action.target)).catch(()=>{this.message.textContent='The saved preparation could not be opened. Refresh and try again.';}),'primary'));continue;}
        const href=actionURL(action,this.mode);if(href){const a=element('a',null,action.label|| (action.kind==='resume'?'Open saved PDF':'Employer posting'));a.href=href;a.target='_blank';a.rel='noopener noreferrer';actions.append(a);}
      }if(actions.children.length)this.side.append(actions);
      const pairs=this.neighbors(n.id).sort((a,b)=>a.node.type.localeCompare(b.node.type)||a.node.label.localeCompare(b.node.label));this.side.append(element('h4',null,'Connected records · '+pairs.length));
      const connections=element('div','map-connected');for(const {node,edge,outgoing} of pairs){const item=button('',()=>this.select(node.id,{focusDetails:true}),'map-connection');item.append(element('span','small',(outgoing?'→ ':'← ')+readable(edge.label)),element('strong',null,node.label),element('small',null,readable(node.type)));connections.append(item);}if(!pairs.length)connections.append(element('p','muted','No connected records in this bounded projection.'));this.side.append(connections);
      if(this.mode==='redacted')this.side.append(element('p','small','Anonymized live structure. Labels are placeholders; private details and actions were removed by the server.'));
    }
    draw(){
      this.viewport.replaceChildren();this.layoutVersion++;this.overviewButton.setAttribute('aria-pressed',String(this.overview));this.overviewButton.textContent=this.overview?'Return to neighborhood':'Grouped overview';
      const selected=this.byId.get(this.selected);if(!selected){this.breadcrumb.textContent='No nodes to display';return;}
      if(this.overview){this.drawOverview();this.applyTransform();return;}
      const matches=this.nodes.filter(n=>this.matches(n));
      let others;if(this.query||this.type)others=matches.filter(n=>n.id!==selected.id);else{
        const unique=new Map(this.neighbors(selected.id).map(p=>[p.node.id,p.node])),groups=new Map();
        for(const node of [...unique.values()].sort((a,b)=>a.type.localeCompare(b.type)||a.label.localeCompare(b.label))){if(!groups.has(node.type))groups.set(node.type,[]);groups.get(node.type).push(node);}
        others=[];for(let index=0;others.length<unique.size;index++)for(const group of groups.values())if(group[index])others.push(group[index]);
      }
      const shown=others.slice(0,12),ids=new Set([selected.id,...shown.map(n=>n.id)]),points=new Map([[selected.id,{x:500,y:325}]]);
      const left=shown.slice(0,6),right=shown.slice(6);for(const [items,x] of [[left,160],[right,840]])items.forEach((n,i)=>points.set(n.id,{x,y:items.length===1?325:85+i*480/Math.max(1,items.length-1)}));
      this.breadcrumb.replaceChildren(element('strong',null,short(selected.label,48)),element('span','small',(this.query||this.type?'Filtered view':'Focused neighborhood')+' · '+(shown.length+1)+' shown'+(others.length>12?' · '+(others.length-12)+' more in the list':'')));
      for(const edge of this.edges){if(!ids.has(edge.source)||!ids.has(edge.target))continue;const a=points.get(edge.source),b=points.get(edge.target);this.drawEdge(a,b,edge.label,edge.source===selected.id||edge.target===selected.id);}
      for(const n of [selected,...shown])this.drawNode(n,points.get(n.id),n.id===selected.id,()=>this.select(n.id));
      this.applyTransform();
    }
    drawEdge(a,b,label,focused=false){const path=svg('path',{d:`M${a.x},${a.y} C${(a.x+b.x)/2},${a.y} ${(a.x+b.x)/2},${b.y} ${b.x},${b.y}`,fill:'none',stroke:focused?'#9bbdb3':'#ccd9d3','stroke-width':focused?1.8:1,'vector-effect':'non-scaling-stroke',class:'map-edge'});const title=svg('title');title.textContent=readable(label);path.append(title);this.viewport.append(path);}
    drawNode(n,p,selected,activate,group=false){
      const g=svg('g',{transform:`translate(${p.x},${p.y})`,class:'map-svg-node'+(selected?' is-selected':''),role:'button',tabindex:'0','aria-label':readable(n.type)+': '+n.label,'aria-pressed':String(selected),[group?'data-map-group':'data-map-node']:n.id});
      const color=palette[n.type]||'#677c7a';g.append(svg('rect',{x:-112,y:-34,width:224,height:68,rx:14,fill:selected?'#246b66':'#fff',stroke:selected?'#246b66':color,'stroke-width':selected?2:1.5}));
      const type=svg('text',{x:-95,y:-12,fill:selected?'#c7e6dc':color,'font-size':10,'font-weight':700,'letter-spacing':'.06em'});type.textContent=readable(n.type).toUpperCase();g.append(type);
      const label=svg('text',{x:-95,y:9,fill:selected?'#fff':'#183b3d','font-size':13,'font-weight':650});label.textContent=short(n.label,27);g.append(label);
      if(group){const count=svg('text',{x:94,y:-11,'text-anchor':'end',fill:color,'font-size':11});count.textContent=n.count;g.append(count);}
      const hint=svg('text',{x:-95,y:25,fill:selected?'#d7ebe3':'#647a76','font-size':9.5});hint.textContent=group?'Choose this type to explore':selected?'SELECTED · relationships at right':'SELECT TO FOLLOW CONNECTIONS';g.append(hint);
      const title=svg('title');title.textContent=n.label+(n.summary?' — '+n.summary:'');g.append(title);
      g.addEventListener('click',activate);g.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();activate();}});this.viewport.append(g);
    }
    drawOverview(){
      const nodes=this.nodes.filter(n=>this.matches(n)),types=[...new Set(nodes.map(n=>n.type))].sort(),positions=new Map();
      const rows=Math.ceil(types.length/3);types.forEach((type,i)=>positions.set(type,{x:types.length===1?500:160+(i%3)*340,y:rows===1?325:65+Math.floor(i/3)*520/Math.max(1,rows-1)}));
      const visible=new Set(nodes.map(n=>n.id)),links=new Map();for(const edge of this.edges){if(!visible.has(edge.source)||!visible.has(edge.target))continue;const a=this.byId.get(edge.source).type,b=this.byId.get(edge.target).type;if(a===b)continue;const key=[a,b].sort().join('|');links.set(key,(links.get(key)||0)+1);}
      for(const [key,number] of links){const [a,b]=key.split('|');this.drawEdge(positions.get(a),positions.get(b),number+' recorded relationships');}
      for(const type of types){const matches=nodes.filter(n=>n.type===type);this.drawNode({id:'group:'+type,type,label:readable(type),count:matches.length},positions.get(type),false,()=>{this.type=type;this.filter.value=type;this.overview=false;this.select(matches[0].id);},true);}
      this.breadcrumb.replaceChildren(element('strong',null,'Grouped overview'),element('span','small',types.length+' types · '+nodes.length+' records · lines summarize actual relationships'));
    }
    zoom(factor){const old=this.transform.k,next=Math.max(.55,Math.min(2.5,old*factor));this.transform.x=500-(500-this.transform.x)*next/old;this.transform.y=325-(325-this.transform.y)*next/old;this.transform.k=next;this.applyTransform();}
    applyTransform(){this.viewport.setAttribute('transform',`translate(${this.transform.x} ${this.transform.y}) scale(${this.transform.k})`);}
    destroy(){this.destroyed=true;this.request++;this.controller?.abort();this.nodes=[];this.edges=[];this.byId.clear();this.data=null;this.selected=null;this.query='';this.type='';this.host.replaceChildren();}
  }
  window.CareerMap={
    async mount(host,options){if(!['private','redacted','demo'].includes(options.mode))throw Error('Unsupported map mode');const id=++generation;active?.destroy();active=new MapView(host,options);await active.load();if(id!==generation)return;},
    async refresh(){if(active)await active.load();},
    unmount(){generation++;active?.destroy();active=null;},
    actionURL,
  };
})();
