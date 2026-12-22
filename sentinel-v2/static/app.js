const $=id=>document.getElementById(id);
const nf=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:2});
const usd=v=>v==null?'—':nf.format(v);
const pct=v=>v==null?'—':(v*100).toFixed(1)+'%';
const cents=v=>v==null?'—':(v*100).toFixed(1)+'¢';
const signed=v=>v==null?'—':(v>=0?'+':'−')+nf.format(Math.abs(v));
const color=v=>v==null?'muted':v>=0?'up':'down';
const esc=v=>String(v??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const label=(s,k)=>s.labels?.[k]||k;
const set=(id,v)=>$(id).textContent=v;
const renderTable=(id,rows,n)=>$(id).innerHTML=rows.length?rows.join(''):'<tr><td colspan="'+n+'" class="empty">No observations yet.</td></tr>';
let last=null;
function chart(s){
  const c=$('chart'), rect=c.getBoundingClientRect(), dpr=window.devicePixelRatio||1;
  if(rect.width<1)return;
  c.width=rect.width*dpr;c.height=rect.height*dpr;
  const ctx=c.getContext('2d');ctx.scale(dpr,dpr);
  const W=rect.width,H=rect.height,pad={l:8,t:14,r:72,b:24};
  const pts=(s.chart||[]).slice(-180), strike=s.market?.strike;
  if(pts.length<2){ctx.fillStyle='#8ea3af';ctx.font='13px system-ui';ctx.fillText('Waiting for completed candles',16,H/2);return}
  const vals=pts.map(p=>p[1]);if(strike!=null)vals.push(strike);
  if(s.price!=null)vals.push(s.price);
  const min=Math.min(...vals),max=Math.max(...vals),span=Math.max(max-min,1),lo=min-span*.06,hi=max+span*.06;
  const x=i=>pad.l+i*(W-pad.l-pad.r)/(pts.length-1);
  const y=v=>pad.t+(hi-v)/(hi-lo)*(H-pad.t-pad.b);
  ctx.font='10px ui-monospace,monospace';ctx.textAlign='left';
  for(let i=0;i<5;i++){let v=lo+(hi-lo)*i/4,Y=y(v);ctx.strokeStyle='#243541';ctx.beginPath();ctx.moveTo(pad.l,Y);ctx.lineTo(W-pad.r,Y);ctx.stroke();ctx.fillStyle='#8ea3af';ctx.fillText(Math.round(v).toLocaleString(),W-pad.r+6,Y+3)}
  let grad=ctx.createLinearGradient(0,pad.t,0,H-pad.b);grad.addColorStop(0,'#40d6cd35');grad.addColorStop(1,'#40d6cd00');
  ctx.beginPath();pts.forEach((p,i)=>i?ctx.lineTo(x(i),y(p[1])):ctx.moveTo(x(i),y(p[1])));ctx.lineTo(x(pts.length-1),H-pad.b);ctx.lineTo(x(0),H-pad.b);ctx.closePath();ctx.fillStyle=grad;ctx.fill();
  ctx.beginPath();pts.forEach((p,i)=>i?ctx.lineTo(x(i),y(p[1])):ctx.moveTo(x(i),y(p[1])));ctx.strokeStyle='#40d6cd';ctx.lineWidth=1.7;ctx.stroke();
  if(strike!=null){ctx.setLineDash([5,4]);ctx.strokeStyle='#ffc47c';ctx.beginPath();ctx.moveTo(pad.l,y(strike));ctx.lineTo(W-pad.r,y(strike));ctx.stroke();ctx.setLineDash([]);ctx.fillStyle='#ffc47c';ctx.fillText('STRIKE',W-pad.r+6,y(strike)+12)}
  ctx.fillStyle='#8ea3af';for(let i=0;i<3;i++){const k=Math.round((pts.length-1)*i/2);ctx.textAlign=i===0?'left':i===2?'right':'center';ctx.fillText(new Date(pts[k][0]*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}),x(k),H-7)}
}
function render(s){
  last=s;const demo=s.mode==='demo',f=s.features||{},combined=s.reports?.combined||{},account=s.accounts?.combined||{}, market=s.market;
  set('mode',demo?'SYNTHETIC DEMO':'LIVE DATA RESEARCH');set('status',s.healthy?'● FEEDS READY':'● WAIT');$('status').className='led'+(s.healthy?' good':'');
  set('source',demo?'Accelerated synthetic scenario · not live market data':(s.source||'No model price')+' · official Kalshi outcomes only');
  $('notice').innerHTML=demo?'<b>SYNTHETIC DEMO:</b> simulated data runs at 30× speed. Demo trades and results have no predictive meaning.':'<b>PAPER ONLY:</b> no real orders are possible. '+esc(s.source||'Feed warming')+' · '+esc(s.fee_note||'Fee verification pending')+' · Book: '+esc(s.book_transport||'warming')+'.';
  const rem=Math.max(0,Math.floor(s.remaining||0));set('countdown',market?String(Math.floor(rem/60)).padStart(2,'0')+':'+String(rem%60).padStart(2,'0'):'—:—');
  $('progress').style.width=Math.min(100,rem/9)+'%';set('marketTicker',market?.ticker||'No active contract');
  set('priceLabel',demo?'SYNTHETIC PRICE':'OFFICIAL BRTI');set('price',usd(demo?s.price:s.index));
  set('spotChange',demo?'Synthetic reference':s.index_rolling?'60s index avg '+usd(s.index_rolling.value)+' ('+s.index_rolling.count+'/60 ticks)':'60s index average —');
  set('strike',usd(market?.strike));set('distance',market&&s.model_price?'Distance '+((s.model_price/market.strike-1)*10000).toFixed(1)+' bps':'Distance —');
  set('prob',pct(s.p_yes));set('flip','Flip risk '+pct(s.flip_risk));set('pnl',signed(account.pnl));$('pnl').className=color(account.pnl);
  set('tradeStat',(account.closed||0)+' settled · '+pct(account.win_rate)+' profitable');
  set('history',(f.history||0)+' / 180');chart(s);
  $('returns').innerHTML=[1,5,15,60].map(n=>{let v=f['return_'+n+'m'];return '<div><small>'+n+' MIN</small><b class="'+color(v)+'">'+(v==null?'—':(v>0?'+':'')+v.toFixed(3)+'%')+'</b></div>'}).join('');
  set('decision',combined.signal||'WAIT');$('decision').className='pill '+(combined.signal==='YES'?'yes':combined.signal==='NO'?'no':'');
  set('yes',cents(s.book?.yes?.[0]?.[0]));set('no',cents(s.book?.no?.[0]?.[0]));
  const checks=['History','BTC trend','Market structure','Sweep / follow-through','Taker pressure','Volume','Contract price','Net edge'];
  $('checks').innerHTML=checks.map(k=>'<div class="check"><span>'+esc(k)+'</span><i class="'+(combined.checks?.[k]?'pass':'')+'">'+(combined.checks?.[k]?'PASS':'WAIT')+'</i></div>').join('');
  set('side',combined.side?.toUpperCase()||'—');set('edge',combined.edge==null?'—':(combined.edge*100).toFixed(2)+' pp');
  set('tape',(f.tape_count||0)+' PRINTS');set('buy',usd(f.buy_notional));set('sell',usd(f.sell_notional));set('share',pct(f.taker_buy));set('volume',f.volume_ratio==null?'—':f.volume_ratio.toFixed(2)+'×');
  $('flowbar').style.width=((f.taker_buy??.5)*100)+'%';
  $('feeds').innerHTML=['coinbase','kraken'].map(k=>{const v=s.venue?.[k];return '<div class="feed"><b>'+esc(demo?k+' (synthetic)':k)+'</b><span>'+usd(v?.price)+'</span><span class="'+(v&&v.age<12?'up':'down')+'">'+(v?v.age.toFixed(1)+'s old':'offline')+'</span></div>'}).join('')+Object.entries(s.errors||{}).filter(([k,v])=>v).map(([k,v])=>'<div class="feed"><b>'+esc(k)+'</b><span class="down">'+esc(v)+'</span></div>').join('');
  $('structure').innerHTML=[['SUPPORT',usd(f.support)],['RESISTANCE',usd(f.resistance)],['TREND',f.trend],['BREAKOUT',f.breakout],['LIQUIDITY SWEEP',f.sweep],['VOLATILITY / √MIN',usd(f.sigma_min)]].map(([k,v])=>'<div><small>'+esc(k)+'</small><b>'+esc(typeof v==='string'?v.toUpperCase():v)+'</b></div>').join('');
  renderTable('strategies',Object.entries(s.accounts||{}).map(([k,a])=>'<tr><td><b>'+esc(label(s,k))+'</b></td><td>'+esc(s.reports?.[k]?.signal||'WAIT')+'</td><td>'+a.closed+' / '+a.open+'</td><td>'+pct(a.win_rate)+'</td><td class="'+color(a.pnl)+'">'+signed(a.pnl)+'</td><td>'+usd(a.drawdown)+'</td><td>'+(a.brier==null?'—':a.brier.toFixed(3))+'</td></tr>'),7);
  renderTable('trades',(s.trades||[]).map(t=>'<tr><td>'+esc(label(s,t.strategy))+'</td><td class="'+(t.side==='yes'?'up':'down')+'">'+esc(t.side.toUpperCase())+'</td><td>'+cents(t.price)+' × '+t.quantity+'</td><td>'+esc(t.result?.toUpperCase()||'PENDING')+'</td><td class="'+color(t.pnl)+'">'+signed(t.pnl)+'</td></tr>'),5);
  renderTable('probes',(s.probes||[]).map(p=>'<tr><td>'+esc(label(s,p.strategy))+'</td><td>'+p.target_ms+' ms</td><td>'+cents(p.ask)+'</td><td>'+esc(p.depth)+'</td><td>'+esc(p.status)+'</td></tr>'),5);
  $('events').innerHTML=(s.events||[]).slice(0,12).map(e=>{let d={};try{d=JSON.parse(e.detail)}catch{}return '<div class="event"><span>'+new Date(e.ts*1000).toLocaleTimeString()+'</span><b>'+esc(label(s,e.strategy))+'</b><span class="'+(e.event==='PAPER_FILL'?'up':'muted')+'">'+esc(e.event)+'</span><span class="detail">'+esc(d.reason||d.result||d.source||e.ticker)+'</span></div>'}).join('')||'<p>No decisions recorded.</p>';
  set('lastUpdate','Last updated '+new Date(s.updated_wall*1000).toLocaleTimeString());
}
async function sync(){try{const r=await fetch('/api/state',{cache:'no-store'});if(!r.ok)throw Error();render(await r.json())}catch{set('status','OFFLINE');$('status').className='led';set('decision','WAIT');$('decision').className='pill';set('lastUpdate','Disconnected — displayed values may be stale')}}
sync();setInterval(sync,1000);window.addEventListener('resize',()=>{if(last)chart(last)});
