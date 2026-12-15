/* SEC 8-K Filings: load stock prices and 8-K filings, see how each stock moved after each filing, ask the agent.
   API: /api/filings/*. Helpers (AU) are in apps.js; esc() and md() come from index.html. */
const FI={tab:'data',cfg:null,form:null,log:null,running:false,result:null,
  list:{industry:'',ticker:'',item:'',sort:'date',size:10,offset:0},sel:null,chat:[],cid:null,busy:false,
  setup:null,showSql:new Set(),open:new Set(),flash:{}};
AU.mounts.filings=async el=>{
  const live=()=>el.isConnected,body=()=>el.querySelector('#fibody'),$q=x=>el.querySelector(x);
  const TABS=[['data','1 · Data'],['explore','2 · Explore'],['ask','3 · Ask the agent'],['setup','Setup']];
  const pct=v=>v==null?'<span style="color:var(--muted)">&ndash;</span>':`<b style="color:var(--${v<0?'bad':v>0?'ok':'muted'})">${v>0?'+':''}${Number(v).toFixed(2)}%</b>`;
  const num=v=>v==null?'&ndash;':Number(v).toLocaleString(undefined,{maximumFractionDigits:2});
  const short=t=>{t=String(t||'');return t.length>70?t.slice(0,67)+'…':t;};
  const tile=(n,l)=>`<div class="tile"><b>${n}</b><span>${esc(l)}</span></div>`;
  async function shell(){
    el.innerHTML=`<div id="fistatus" class="panel pad" style="margin-bottom:14px">Checking…</div><div id="fitabs">${AU.tabs(TABS,FI.tab)}</div><div id="fibody" style="margin-top:14px"></div>`;
    await statusBar();if(live())tab();
  }
  async function statusBar(){
    const s=await AU.get('/api/filings/status');if(!live())return;
    $q('#fistatus').innerHTML=`<div style="display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center"><b>System status</b>
      ${(s.checks||[]).map(c=>`<span>${c.ok?'✅':'❌'} ${esc(c.label)}</span>`).join('')}</div>
      ${s.error?AU.err('Cannot reach the database: '+s.error):''}
      ${(()=>{const bad=l=>(s.checks||[]).some(c=>c.label===l&&!c.ok);
        return bad('Setup')?AU.msg('info','New here? Open <b>Setup</b> and click Run (it creates the Claude model, the schemas and the item code lookup), then use <b>Data</b> to load the prices and filings.')
          :bad('Data loaded')?AU.msg('info','Setup is done. Open <b>Data</b> and click Load data. It also builds the search index and the agent.'):'';})()}`;
  }
  const tab=()=>({data,explore,ask,setup}[FI.tab])();

  /* ------------------------------------------------------------ job log (shared by Data and Setup) */
  /* The panel is built once and then updated in place, so the page does not jump on every poll and the log stays
     scrolled to its newest line (unless the reader scrolled up). */
  const jobPanel=()=>`<div class="panel pad fijob"><b class="fit"></b>
    <div class="track fitrack" style="margin:8px 0"><div class="fibar" style="height:100%;width:0;background:var(--accent);border-radius:3px"></div></div>
    <pre class="log fipre" style="margin-top:8px"></pre></div>`;
  function paintJob(box,title,j){
    let p=box.querySelector('.fijob');
    if(!p){box.innerHTML=jobPanel();p=box.querySelector('.fijob');p.scrollIntoView({block:'nearest'});}
    const lines=j.lines||[],last=[...lines].reverse().find(l=>l.trim());
    p.querySelector('.fit').textContent=title+(j.done?'':' ⏱ '+(j.elapsed||0)+'s');
    p.querySelector('.fitrack').style.display=j.progress==null?'none':'';
    p.querySelector('.fibar').style.width=Math.round((j.progress||0)*100)+'%';
    const pre=p.querySelector('.fipre'),stick=pre.scrollTop+pre.clientHeight>=pre.scrollHeight-24;
    pre.textContent=lines.join('\n');if(stick)pre.scrollTop=pre.scrollHeight;
  }

  /* ------------------------------------------------------------ 1 · Data */
  async function data(){
    const b=body();b.innerHTML='Loading…';
    const c=await AU.get('/api/filings/config');if(!live()||FI.tab!=='data')return;
    if(c.ok===false){b.innerHTML=AU.err(c.error);return;}
    FI.cfg=c;if(!FI.form)FI.form={...c.defaults};
    if(!document.getElementById('fistyle2')){const st=document.createElement('style');st.id='fistyle2';
      /* The output panel is exactly as tall as the steps list beside it; its log scrolls inside. */
      st.textContent='#fiload{display:grid;grid-template-rows:minmax(0,1fr) auto}#fijobbox{position:relative;min-height:320px}#fijobbox .fijob{position:absolute;inset:0;display:flex;flex-direction:column;box-sizing:border-box}#fijobbox .fipre{flex:1;min-height:0;max-height:none;margin-top:8px}';
      document.head.appendChild(st);}
    const f=FI.form,ind=c.industries.find(i=>i.name===f.industry)||c.industries[0],L=c.loaded;
    b.innerHTML=`<h2 style="margin-top:0">Choose what to analyze</h2>
      <p style="color:var(--muted)">Pick an industry and a time window. The app downloads daily closing prices (Yahoo Finance) and the 8-K filings (SEC EDGAR) for its companies, then works out how each stock moved after each filing.</p>
      <div class="panel pad frm" style="display:block"><div style="display:flex;flex-wrap:wrap;gap:14px;align-items:end">
        <label style="display:grid;gap:4px;font-size:12px;color:var(--muted)">Industry<select id="fiind">${c.industries.map(i=>`<option ${i.name===f.industry?'selected':''}>${esc(i.name)}</option>`).join('')}</select></label>
        <label style="display:grid;gap:4px;font-size:12px;color:var(--muted)">Days back (${c.days_range[0]}–${c.days_range[1]})<input id="fidays" type="number" min="${c.days_range[0]}" max="${c.days_range[1]}" value="${esc(f.days_back)}" style="width:110px"></label>
        <label style="display:grid;gap:4px;font-size:12px;color:var(--muted)">Earnings-only sample<input id="fisample" type="number" min="0" max="50" value="${esc(f.earnings_sample_size)}" style="width:110px"></label>
        <label style="display:grid;gap:4px;font-size:12px;color:var(--muted);flex:1;min-width:260px">SEC user agent (name and email)<input id="fiua" value="${esc(f.user_agent)}" autocomplete="off"></label></div>
        <div><p style="color:var(--muted);font-size:12.5px;margin:10px 0 4px"><b>${ind.tickers.length} companies:</b> ${ind.tickers.map(esc).join(', ')}</p>
        <p style="color:var(--muted);font-size:12.5px;margin:4px 0">Filings made up only of earnings, Regulation FD and exhibit items say little by themselves, so most are skipped. The earnings-only sample keeps a few so you can see what the agent does when the numbers are not in the text.</p>
        <button class="btn" data-act="load" ${FI.running?'disabled':''}>Load data</button></div></div>

      <div id="filoaded">${loadedHtml(L)}</div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px;align-items:stretch;margin-top:12px">
        <div class="panel pad"><b>What happens when you click Load data</b>
          <ol style="margin:8px 0 0;padding-left:22px">${(c.steps||[]).map(st=>`<li style="margin:8px 0"><b>${esc(st.title)}</b>${st.slow?' <span style="color:var(--muted)">(takes a few minutes)</span>':''}<div style="color:var(--muted);font-size:13px">${esc(st.blurb)}</div></li>`).join('')}</ol></div>
        <div id="fiload"><div id="fijobbox"></div><div id="fires"></div></div></div>`;
    paintLoad();
  }
  const loadedHtml=L=>L?AU.msg('info',`<b>Loaded now:</b> ${num(L.filings)} filings from ${num(L.companies)} companies (${esc(L.first_filing)} to ${esc(L.last_filing)}) and ${num(L.price_rows)} daily prices, latest ${esc(L.last_price)}. Loading again replaces them.`):AU.msg('info','Nothing is loaded yet.');
  /* After a load only the "Loaded now" line is refreshed, so the page does not redraw and jump to the top. */
  async function refreshLoaded(){const c=await AU.get('/api/filings/config');const x=$q('#filoaded');if(c.ok&&x&&live()){FI.cfg=c;x.innerHTML=loadedHtml(c.loaded);}}
  function resultHtml(){
    const r=FI.result;let h='';
    if(r){
      if(r.error)h+=AU.err(r.error);
      else{h+=AU.msg(r.ok?'ok':'warn',esc(r.message||''));
        if((r.failed||[]).length)h+=AU.msg('warn','Some filing pages could not be downloaded and were left out:<ul>'+r.failed.map(x=>`<li>${esc(x)}</li>`).join('')+'</ul>');}
    }
    return h;
  }
  const readForm=()=>{FI.form={industry:$q('#fiind').value,days_back:$q('#fidays').value,earnings_sample_size:$q('#fisample').value,user_agent:$q('#fiua').value.trim()};};
  const paintLoad=()=>{if(!live())return;const jb=$q('#fijobbox'),rs=$q('#fires');if(!jb||!rs)return;
    if(FI.log)paintJob(jb,FI.running?'Working…':'Finished',FI.log);else jb.innerHTML='<div class="panel pad" style="color:var(--muted)">The progress of Load data appears here.</div>';rs.innerHTML=resultHtml();};
  /* Run the build job (search pipeline ... agent) and show it in the same log panel. keep: lines to show above. */
  async function runBuild(keep){
    const b2=await AU.post('/api/filings/build');
    if(!b2.ok)return {ok:false,message:b2.error};
    const j2=await AU.job(b2.job,x=>{FI.log={...x,lines:keep.concat(x.lines)};paintLoad();});
    return j2.error?{ok:false,message:'Build failed: '+j2.error}:(j2.result||{ok:false,message:'No result.'});
  }
  const lockButtons=on=>el.querySelectorAll('[data-act=load]').forEach(x=>x.disabled=on);
  async function load(){
    readForm();FI.running=true;FI.result=null;FI.log={lines:[],elapsed:0,done:false};paintLoad();lockButtons(true);
    const r=await AU.post('/api/filings/load',{...FI.form,build:true});
    if(!r.ok){FI.running=false;FI.log=null;FI.result={error:r.error};paintLoad();lockButtons(false);return;}
    const j=await AU.job(r.job,j=>{FI.log=j;paintLoad();});
    let res=j.error?{ok:false,message:'Loading failed: '+j.error}:(j.result||{ok:false,message:'No result.'});
    if(res.ok){
      const r2=await runBuild(j.lines.concat(['']));
      res={ok:r2.ok,message:r2.ok?'Data loaded and the agent is ready. Open Explore or Ask.':(r2.message||'The build did not finish.'),failed:res.failed};
    }
    finish(res);
  }
  function finish(res){
    FI.running=false;FI.result=res;FI.sel=null;FI.chat=[];FI.cid=null;
    if(live()){statusBar();if(FI.tab==='data'){paintLoad();refreshLoaded();lockButtons(false);}}
  }

  /* ------------------------------------------------------------ 2 · Explore */
  async function explore(){
    const b=body();b.innerHTML='Loading…';
    const d=await AU.get('/api/filings/overview');if(!live()||FI.tab!=='explore')return;
    if(d.ok===false){b.innerHTML=AU.err(d.error);return;}
    if(!d.available){b.innerHTML=AU.msg('info','Nothing to explore yet. Load the data on the <b>Data</b> tab and build the agent (or use <b>Setup</b>).');return;}
    const m=d.metrics;
    if(!document.getElementById('fistyle')){const st=document.createElement('style');st.id='fistyle';
      st.textContent='.fimini .tw.app th,.fimini .tw.app td{font-size:12px;padding:5px 7px;white-space:normal}.fimini .tw.app td.w{min-width:0;max-width:none}.fimini .tw.app .lnk{font-size:12px;white-space:nowrap}.fimini .tw.app table{width:100%}';
      document.head.appendChild(st);}
    const filingBtn=r=>`<button class="lnk" data-act="open" data-id="${r.filing_id}">${esc(r.ticker)} · ${esc(r.filing_date)}</button>`;
    const codes=r=>String(r.items||'').split('; ').map(x=>x.split(' ')[0]).filter(Boolean).join(', ');
    const moverTable=x=>`<div class="fimini">${AU.table([{k:'ticker',label:'Filing',html:filingBtn},{k:'company_name',label:'Company'},{k:'items',label:'Items',html:r=>`<span title="${esc(r.items||'')}">${esc(codes(r))||'–'}</span>`},{k:'pct_change',label:'Move',html:r=>pct(r.pct_change)}],x.rows)}</div>`;
    const maxAbs=Math.max(1,...d.by_item.rows.map(r=>Math.abs(r.avg_pct||0)));
    const bar=r=>r.avg_pct==null?AU.cell(null):`<div style="display:flex;align-items:center;gap:8px;min-width:190px"><div style="flex:1;height:10px;position:relative;background:var(--line);border-radius:5px">
      <div style="position:absolute;top:0;height:100%;border-radius:5px;background:var(--${r.avg_pct<0?'bad':'ok'});${r.avg_pct<0?'right':'left'}:50%;width:${Math.abs(r.avg_pct)/maxAbs*50}%"></div></div>${pct(r.avg_pct)}</div>`;
    b.innerHTML=`<div class="grid" style="max-width:900px">${tile(num(m.filings),'8-K filings')}${tile(num(m.companies),'Companies')}
        ${tile(m.avg_move==null?'–':(m.avg_move>0?'+':'')+m.avg_move+'%','Average move after a filing')}${tile(num(m.drops),'Drops of 3% or more')}${tile(num(m.gains),'Gains of 3% or more')}</div>
      <p style="color:var(--muted);font-size:13px">Filed ${esc(m.first_filing)} to ${esc(m.last_filing)}. A move is the change from the close before the market could react to the close on the first trading day it could (a filing accepted after 4 PM Eastern counts from the next trading day). It shows what the stock did, not that the filing caused it.</p>
      <h2>How stocks moved, by type of filing</h2>
      <p style="color:var(--muted);font-size:13px">A filing with several items counts once under each item. Click a heading to sort.</p>
      ${AU.table([{k:'item_code',label:'Item'},{k:'item_name',label:'What it reports',html:r=>esc(short(r.item_name))},{k:'filings',label:'Filings'},{k:'avg_pct',label:'Average move',html:bar},{k:'worst_pct',label:'Worst',html:r=>pct(r.worst_pct)}],d.by_item.rows)}
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:0 24px"><div><h2>Biggest drops</h2>${moverTable(d.drops)}</div><div><h2>Biggest gains</h2>${moverTable(d.gains)}</div></div>
      <h2>All filings</h2><div id="filist">Loading…</div><div id="fidetail"></div>`;
    await list();if(FI.sel)detail(FI.sel);
  }
  async function list(){
    const L=FI.list,q=new URLSearchParams({industry:L.industry,ticker:L.ticker,item:L.item,sort:L.sort,size:L.size||'all',offset:L.offset});
    const d=await AU.get('/api/filings/filings?'+q);const box=$q('#filist');if(!box||!live())return;
    if(d.ok===false){box.innerHTML=AU.err(d.error);return;}
    L.offset=d.offset;  /* the server moves a page number that no longer exists (after a filter change) */
    if(L.ticker&&!d.tickers.includes(L.ticker)){L.ticker='';L.offset=0;return list();}  /* company not in this industry */
    const sel=(id,label,opts,cur)=>`<label>${label} <select id="${id}">${opts.map(([v,t])=>`<option value="${esc(v)}" ${String(v)===String(cur)?'selected':''}>${esc(t)}</option>`).join('')}</select></label>`;
    const from=d.total?d.offset+1:0,to=d.offset+d.count,paged=!!d.size;
    const pager=!paged?'':`<span class="fipager" style="display:inline-flex;align-items:center;gap:8px">
        <button class="btn alt" data-act="pg" data-d="-1" ${d.offset<=0?'disabled':''} aria-label="Previous page" title="Previous page">‹</button>
        <span style="color:var(--muted);font-size:13px;min-width:130px;text-align:center">${from}–${to} of ${d.total}</span>
        <button class="btn alt" data-act="pg" data-d="1" ${to>=d.total?'disabled':''} aria-label="Next page" title="Next page">›</button></span>`;
    box.innerHTML=`<div class="toolbar" style="display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center">
      ${sel('fiin','Industry',[['','All industries'],...d.industries.map(i=>[i,i])],L.industry)}
      ${sel('fitk','Company',[['','All'],...d.tickers.map(t=>[t,t])],L.ticker)}
      ${sel('fiit','Item',[['','All'],...d.item_codes.map(c=>[c.code,c.code+' '+short(c.name).slice(0,40)])],L.item)}
      ${sel('fiso','Sort by',[['date','Newest'],['drop','Biggest drop'],['gain','Biggest gain']],L.sort)}
      ${sel('fisz','Show',[[10,'10'],[20,'20'],[50,'50'],[100,'100'],[0,'All']],L.size||0)}
      ${paged?pager:`<span style="color:var(--muted);font-size:13px">${d.total} filings</span>`}</div>
      ${d.count?AU.table([{k:'filing_date',label:'Filed',html:r=>`<button class="lnk" data-act="open" data-id="${r.filing_id}">${esc(r.filing_date)}</button>`},'ticker',{k:'items',label:'Items',html:r=>esc(short(r.items))},
        {k:'base_close',label:'Close before',html:r=>num(r.base_close)},{k:'reaction_close',label:'Close after',html:r=>num(r.reaction_close)},{k:'pct_change',label:'Move',html:r=>pct(r.pct_change)},
        {k:'filing_url',label:'SEC',html:r=>`<a href="${esc(r.filing_url)}" target="_blank" rel="noopener">filing</a>`}],d.filings.rows):AU.msg('info','No filings match.')}
      ${paged&&d.count?`<div style="margin-top:8px;text-align:right">${pager}</div>`:''}`;
  }
  function chart(prices,f){
    if(!prices||prices.length<2)return AU.msg('info','No prices around this filing.');
    const W=640,H=220,P=34,T=46,B=H-P+4,ys=prices.map(p=>p.close),lo=Math.min(...ys),hi=Math.max(...ys),span=hi-lo||1;
    const X=i=>P+i*(W-2*P)/(prices.length-1),Y=v=>B-(v-lo)/span*(B-T);
    const at=d=>prices.findIndex(p=>p.trade_date===d);
    /* Each marker's label gets its own row above the plot, so two markers on neighbouring days never overlap. */
    const mark=(d,label,col,row)=>{const i=at(d);if(i<0)return '';const x=Math.max(60,Math.min(W-60,X(i)));
      return `<line x1="${X(i)}" x2="${X(i)}" y1="${row+4}" y2="${B}" stroke="${col}" stroke-dasharray="4 3"/><circle cx="${X(i)}" cy="${Y(prices[i].close)}" r="4" fill="${col}"/>
        <text x="${x}" y="${row}" font-size="11" text-anchor="middle" font-weight="600" fill="${col}">${label} · ${esc(d)}</text>`;};
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px;background:var(--surface);border:1px solid var(--line);border-radius:8px;margin-top:8px" role="img" aria-label="Closing prices around the filing">
      <polyline fill="none" stroke="var(--accent)" stroke-width="2" points="${prices.map((p,i)=>X(i)+','+Y(p.close)).join(' ')}"/>
      ${mark(f.base_date,'Close before','#7a8a90',16)}${mark(f.reaction_date,'First reaction day',f.pct_change<0?'#c0392b':'#2f7d4f',32)}
      <text x="4" y="${Y(hi)+4}" font-size="10" fill="var(--muted)">${hi.toFixed(2)}</text><text x="4" y="${Y(lo)+4}" font-size="10" fill="var(--muted)">${lo.toFixed(2)}</text>
      <text x="${P}" y="${H-8}" font-size="10" fill="var(--muted)">${esc(prices[0].trade_date)}</text><text x="${W-P}" y="${H-8}" font-size="10" text-anchor="end" fill="var(--muted)">${esc(prices[prices.length-1].trade_date)}</text></svg>`;
  }
  async function detail(id){
    FI.sel=id;const box=$q('#fidetail');if(!box)return;box.innerHTML='<h2>Filing</h2>Loading…';
    const d=await AU.get('/api/filings/filing/'+id);if(!live()||FI.sel!==id||!$q('#fidetail'))return;
    if(!d.ok){$q('#fidetail').innerHTML=AU.err(d.error);return;}
    const f=d.filing;
    $q('#fidetail').innerHTML=`<h2 id="fiopen" style="scroll-margin-top:80px">${esc(f.company_name)} (${esc(f.ticker)}) · filed ${esc(f.filing_date)}</h2>
      <div class="grid" style="max-width:700px">${tile(num(f.base_close),'Close before ('+(f.base_date||'–')+')')}${tile(num(f.reaction_close),'Close after ('+(f.reaction_date||'–')+')')}${tile(f.pct_change==null?'–':(f.pct_change>0?'+':'')+f.pct_change+'%','Move')}</div>
      <p style="margin:10px 0 4px"><b>Reports:</b> ${esc(f.items||'no item codes')}</p>
      <p style="color:var(--muted);font-size:13px;margin:0 0 10px">Accepted by the SEC ${esc(f.accepted_et||'at an unknown time')} (US Eastern). <a href="${esc(f.filing_url)}" target="_blank" rel="noopener">Open on sec.gov</a></p>
      ${chart(d.prices,f)}
      <details open><summary><b>Filing text</b> (from the first item heading)</summary><pre class="code" style="max-height:340px;overflow:auto;white-space:pre-wrap">${esc(d.text||'')}</pre></details>
      <button class="btn alt" data-act="askabout" data-id="${f.filing_id}" data-t="${esc(f.ticker)}" data-d="${esc(f.filing_date)}">Ask the agent about this filing</button>`;
    $q('#fiopen').scrollIntoView({block:'start',behavior:'smooth'});
  }

  /* ------------------------------------------------------------ 3 · Ask */
  function ask(){
    const b=body(),qs=(FI.cfg&&FI.cfg.sample_questions)||[];
    b.innerHTML=`<h2 style="margin-top:0">Ask the agent</h2>
      <p style="color:var(--muted)">The agent searches the filing text by meaning and queries the prices with SQL, and it shows the SQL it ran. Follow-up questions remember the earlier answer.</p>
      ${FI.chat.length?'':`<div style="display:grid;gap:6px;max-width:820px">${qs.map((q,i)=>`<button class="btn alt" style="text-align:left;white-space:normal;height:auto;padding:8px 12px" data-act="ex" data-i="${i}" ${FI.busy?'disabled':''}>${esc(q)}</button>`).join('')}</div>`}
      <div class="cvmsgs" style="margin-top:12px">${FI.chat.map(m=>`<div class="cvmsg ${m.role}"><div class="who">${m.role==='user'?'You':'Agent'}</div><div class="md">${md(m.content)}</div></div>`).join('')}${FI.busy?AU.working('The agent is searching filings and running queries… this can take a minute'):''}</div>
      <form id="fiform" class="cvform"><input id="fiq" placeholder="${FI.chat.length?'Ask a follow-up…':'Ask about the filings…'}" autocomplete="off" ${FI.busy?'disabled':''}><button class="btn" ${FI.busy?'disabled':''}>Send</button></form>
      ${FI.chat.length?`<button class="btn alt" data-act="clear" ${FI.busy?'disabled':''}>New conversation</button>`:''}
      <div style="color:var(--muted);font-size:12.5px;margin-top:14px"><b>Keep in mind:</b> answers found by search cover only the top passages, not every filing. Price moves describe what the stock did after a filing, not why. Earnings-only filings are mostly left out, so rankings under-represent earnings reactions. The data covers only the loaded companies and dates, and answers can vary from run to run.</div>`;
    if(!FI.busy)$q('#fiq').focus();
  }
  async function send(q){
    FI.chat.push({role:'user',content:q});FI.busy=true;if(FI.tab==='ask')ask();
    const r=await AU.post('/api/filings/ask',{question:q,conversation_id:FI.cid});
    FI.busy=false;if(r.ok){FI.cid=r.conversation_id;FI.chat.push({role:'assistant',content:r.answer});}
    else FI.chat.push({role:'assistant',content:'⚠️ Could not reach the agent: '+r.error});
    if(live()&&FI.tab==='ask')ask();
  }

  /* ------------------------------------------------------------ Setup */
  async function setup(){
    const b=body();b.innerHTML='Loading…';
    const s=await AU.get('/api/filings/setup/state');if(!live()||FI.tab!=='setup')return;
    FI.setup=s;if(s.ok===false){b.innerHTML=AU.err(s.error);return;}
    b.innerHTML=`<h2 style="margin-top:0">Setup</h2>
      <p style="color:var(--muted)">One-time preparation, with the SQL of the demo notebook: the Claude model, the database schemas, and a lookup table of 8-K item codes. Each step can be run again on its own; it replaces what it created before. <b>Run</b> runs the steps in order. Everything else (the search index, the price reactions, the metadata and the agent) is built by <b>Load data</b> on the Data tab.</p>
      ${s.conn_error?AU.err('Cannot reach the database: '+s.conn_error):''}
      <form id="fikeyform" class="panel pad" autocomplete="off"><label style="display:grid;gap:4px;max-width:520px;font-size:12px;color:var(--muted)">Claude API key
        <input id="fikey" type="password" autocomplete="off" style="background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:7px 10px;height:36px;color:var(--fg)"></label>
        <p style="color:var(--muted);font-size:12.5px;margin:6px 0">Used to create the model (step 1), which Run recreates. Sent to AIDB as a parameter; it is not displayed or stored by this app.</p>
        <button class="btn" data-act="runall" type="button">▶ Run</button></form>
      <div id="fisetall" style="margin-top:12px">${FI.flash.all||''}</div>
      <div style="margin:14px 0"><div class="track" style="height:8px"><div style="height:100%;width:${Math.round(s.done/s.total*100)}%;background:var(--ok);border-radius:3px"></div></div>
        <div style="color:var(--muted);font-size:13px;margin-top:4px">${s.done} of ${s.total} steps complete</div></div>
      <div class="cards">${s.groups.map(g=>`<div class="panel pad"><b>${esc(g.title)}</b> <span style="color:var(--muted)">${g.got}/${g.total}</span><div class="chips" style="margin-top:6px">
        ${g.chips.map(c=>`<span class="chip" style="cursor:default"><span class="dot" style="--c:${c.ok?'var(--ok)':'var(--mute)'}"></span>${esc(c.name)}</span>`).join('')}</div></div>`).join('')}</div>
      <div style="margin-top:14px">${s.steps.map(st=>{
        const open=!st.done||st.failed||FI.open.has(st.key)||FI.showSql.has(st.key)||!!FI.flash['s_'+st.key];
        return `<details data-k="${st.key}" ${open?'open':''} class="panel" style="margin-bottom:8px"><summary style="padding:10px 14px;cursor:pointer">${st.failed?'❌':st.done?'✅':'⬜'}&nbsp; ${st.n} · ${esc(st.title)}</summary><div class="pad" style="padding-top:0">
          ${st.failed&&!FI.flash['s_'+st.key]?AU.err('Last run failed: '+st.failed):''}${FI.flash['s_'+st.key]||''}
          ${st.key==='model'?'<p style="color:var(--muted);font-size:13px">Enter your API key in the box at the top of this page and click <b>Run</b>. <code>:creds</code> in the SQL is your key as JSON: {"api_key": "…"}. It is never shown here.</p>'
            :`<p style="color:var(--muted);font-size:13px">${esc(st.blurb||'')}</p>
              ${st.missing.length?`<p style="color:var(--muted);font-size:13px">Needs first: ${esc(st.missing.join(', '))}.</p>`:''}<button class="btn alt" data-act="step" data-k="${st.key}" ${st.missing.length?'disabled':''}>Create ${esc(st.title.toLowerCase())}</button>`}
          <div id="fisj_${st.key}"></div>
          ${st.sql?`<label class="chk"><input type="checkbox" data-act="sql" data-k="${st.key}" ${FI.showSql.has(st.key)?'checked':''}> Show SQL</label>
          ${FI.showSql.has(st.key)?`<pre class="code">${esc(st.sql)}</pre>`:''}`:''}</div></details>`;}).join('')}</div>`;
    FI.flash={};
  }
  async function setupJob(id,box,title){
    const j=await AU.job(id,j=>{const x=$q(box);if(x&&live())paintJob(x,title,j);});
    return j;
  }
  async function runAll(){
    const key=$q('#fikey').value.trim(),box=$q('#fisetall');
    box.innerHTML=AU.working('Starting setup…');
    const r=await AU.post('/api/filings/setup/all',{api_key:key});
    if(!r.ok){box.innerHTML=AU.err(r.error);return;}
    const j=await setupJob(r.job,'#fisetall','Running…');
    const res=j.result||{ok:false,message:j.error||'Failed.'};
    FI.flash.all=AU.msg(res.ok?'ok':'warn',esc(res.message))+`<pre class="log" style="margin-top:0">${esc((j.lines||[]).join('\n'))}</pre>`;
    if(live()){statusBar();if(FI.tab==='setup')setup();}
  }
  el.onclick=async e=>{
    const t=e.target.closest('[data-tab]');
    if(t){FI.tab=t.dataset.tab;$q('#fitabs').innerHTML=AU.tabs(TABS,FI.tab);tab();return;}
    const b=e.target.closest('[data-act]');if(!b)return;const a=b.dataset.act;
    if(a==='load'){if(!FI.running)load();}
    else if(a==='open')detail(+b.dataset.id);
    else if(a==='pg'){const sz=FI.list.size||0;FI.list.offset=Math.max(0,FI.list.offset+(+b.dataset.d)*sz);list();}
    else if(a==='askabout'){FI.tab='ask';$q('#fitabs').innerHTML=AU.tabs(TABS,FI.tab);ask();
      const i=$q('#fiq');i.value=`What does the ${b.dataset.t} 8-K filed on ${b.dataset.d} (filing_id ${b.dataset.id}) report, and how did the stock move afterwards?`;i.focus();}
    else if(a==='ex'){if(!FI.busy)send(FI.cfg.sample_questions[+b.dataset.i]);}
    else if(a==='clear'){FI.chat=[];FI.cid=null;ask();}
    else if(a==='runall')runAll();
    else if(a==='step'){const k=b.dataset.k;b.disabled=true;
      const r=await AU.post('/api/filings/setup/step',{key:k,api_key:$q('#fikey')?$q('#fikey').value:''});
      const slot=k==='model'?'all':'s_'+k;
      if(r.ok&&r.job){const j=await setupJob(r.job,'#fisj_'+k,'Running…');const res=j.result||{ok:false,message:j.error||'Failed.'};
        FI.flash[slot]=res.ok?AU.msg('ok',esc(res.message)):AU.err(res.message);}
      else FI.flash[slot]=r.ok?AU.msg('ok',esc(r.message)):AU.err(r.error);
      if(r.ok&&k==='model'&&$q('#fikey'))$q('#fikey').value='';
      statusBar();setup();}
    else if(a==='sql'){b.checked?FI.showSql.add(b.dataset.k):FI.showSql.delete(b.dataset.k);FI.open.add(b.dataset.k);setup();}
  };
  el.addEventListener('toggle',e=>{const d=e.target;if(d.tagName==='DETAILS'&&d.dataset.k){d.open?FI.open.add(d.dataset.k):FI.open.delete(d.dataset.k);}},true);
  el.onchange=e=>{
    const id=e.target.id;
    if(id==='fiind'){readForm();data();}
    else if(id==='fiin'||id==='fitk'||id==='fiit'||id==='fiso'||id==='fisz'){
      FI.list={industry:$q('#fiin').value,ticker:id==='fiin'?'':$q('#fitk').value,item:$q('#fiit').value,sort:$q('#fiso').value,size:+$q('#fisz').value,offset:0};list();}
  };
  el.onsubmit=e=>{e.preventDefault();const i=$q('#fiq');if(!i)return;const q=i.value.trim();if(q&&!FI.busy)send(q);};
  shell();
};
