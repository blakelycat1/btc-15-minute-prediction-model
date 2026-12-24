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
function cells(items){return items.map(([k,v])=>'<div><small>'+esc(k)+'</small><b>'+esc(v)+'</b></div>').join('')}
function duration(n){return Math.floor(n/60)+':'+String(n%60).padStart(2,'0')}
function render(s){
  last=s;const v=s.v3||{},m=v.model||{},demo=s.mode==='demo',f=s.features||{},market=s.market;
  const healthy=demo?Boolean(s.healthy&&s.p_yes!=null):Boolean(v.healthy&&v.ticker===market?.ticker);
  const p=healthy?(demo?s.p_yes:m.ensemble):null;
  const direction=p==null?'WAIT':p>.5?'YES':p<.5?'NO':'TIE';
  set('mode',demo?'SYNTHETIC DEMO':'LIVE DATA');set('status',healthy?'● PREDICTING':'● WAIT');$('status').className='led'+(healthy?' good':'');
  set('source',demo?'Synthetic demonstration — not real market data':(v.index_transport||s.source||'Waiting for data')+' · actual Kalshi settlement outcomes');
  $('notice').innerHTML=demo?'<b>SYNTHETIC DEMO:</b> values are illustrative and not scored as live forecasts.':'<b>PREDICTION ONLY:</b> no real orders. The auto trader and tests below use paper money. Model accuracy is not yet established.';
  const rem=Math.max(0,Math.floor(s.remaining||0));set('countdown',market?duration(rem):'—:—');$('progress').style.width=Math.min(100,rem/9)+'%';set('marketTicker',market?.ticker||'No active contract');
  set('priceLabel',demo?'SYNTHETIC PRICE':'OFFICIAL BRTI');let price=demo?s.price:m.current??s.index;set('price',usd(price));set('spotChange',s.index_rolling?'60s avg '+usd(s.index_rolling.value)+' ('+s.index_rolling.count+'/60)':'60s index average —');
  set('strike',usd(market?.strike));set('distance',market&&price?'Distance '+usd(price-market.strike):'Distance —');
  set('expected',healthy&&!demo?usd(m.expected_settlement):'—');set('decision',direction);$('decision').className=direction==='YES'?'up':direction==='NO'?'down':'muted';set('confidence',p==null?'Waiting for valid inputs':'Confidence '+pct(Math.max(p,1-p)));
  set('yes',pct(p));set('no',pct(p==null?null:1-p));$('probbar').style.width=((p??.5)*100)+'%';
  $('v3Metrics').innerHTML=cells([['VOLATILITY ONLY',healthy?pct(m.volatility_only):'—'],['MOMENTUM',healthy?pct(m.momentum):'—'],['MICROSTRUCTURE',healthy?pct(m.microstructure):'—'],['MODEL STATUS',v.status||'Warming']]);
  set('comparison','Market midpoint '+pct(healthy?m.market_implied:null)+' · V2.2 reference '+pct(s.healthy?s.p_yes:null));
  set('history',(f.history||0)+' / 180');chart(s);
  $('returns').innerHTML=[1,5,15,60].map(n=>{let x=f['return_'+n+'m'];return '<div><small>'+n+' MIN</small><b class="'+color(x)+'">'+(x==null?'—':(x>0?'+':'')+x.toFixed(3)+'%')+'</b></div>'}).join('');
  let c=v.counts||{};set('count',(c.total||0)+' forecasts · '+(c.graded||0)+' graded · '+(c.markets||0)+' distinct markets');set('v3Compute',v.compute_p95_ms==null?'Compute timing —':'Compute p95 '+v.compute_p95_ms+' ms (not network latency)');
  let cs=v.component_scores||{},cb=cs.brier||{},b4=x=>x==null?'—':x.toFixed(4);
  set('componentCount',(cs.markets||0)+' markets scored');
  $('components').innerHTML=cells([['MARKET (BENCHMARK)',b4(cb.market)],['ENSEMBLE',b4(cb.ensemble)],['VOLATILITY ONLY',b4(cb.volatility_only)],['MOMENTUM',b4(cb.momentum)],['MICROSTRUCTURE',b4(cb.microstructure)]]);
  set('storage',v.durable_storage==null?'Storage —':v.durable_storage?'Permanent storage on':'WARNING: history is lost on restart');$('storage').className=v.durable_storage===false?'down':'';
  renderTable('v3Scores',[840,720,540,360,180,60,45,15].map(h=>{let x=v.score_by_horizon?.[h]||{};return '<tr><td>'+duration(h)+'</td><td>'+(x.total||0)+'</td><td>'+(x.correct||0)+'</td><td>'+pct(x.accuracy)+'</td><td>'+esc(x.brier)+'</td><td>'+(x.n||0)+'</td><td>'+esc(x.v2)+'</td><td>'+esc(x.v3)+'</td><td>'+esc(x.market)+'</td></tr>'}),9);
  renderTable('forecasts',(v.recent_forecasts||[]).map(r=>{let d={};try{d=JSON.parse(r.detail)}catch{}let pred=d.v3>.5?'YES':d.v3<.5?'NO':'TIE',actual=r.result?.toUpperCase(),good=pred===actual;return '<tr><td>'+esc(r.ticker)+'</td><td>'+duration(r.horizon)+'</td><td>'+pct(d.v3)+'</td><td>'+esc(pred)+'</td><td>'+esc(actual||'PENDING')+'</td><td class="'+(actual?(good?'up':'down'):'muted')+'">'+(actual?(good?'CORRECT':'INCORRECT'):'Awaiting result')+'</td></tr>'}),6);
  $('feedMetrics').innerHTML=cells([['INDEX SOURCE',v.index_transport||s.source],['5Hz AGE',v.fast_age==null?'—':v.fast_age.toFixed(2)+' s'],['OFFICIAL TICKS',v.index_samples],['STREAMING TAPE',v.tape_healthy?'Ready':'Warming / optional']]);
  $('feeds').innerHTML=Object.entries(v.venues||{}).map(([k,x])=>'<div class="feed"><b>'+esc(k)+' WebSocket</b><span>'+usd(x.price)+'</span><span>'+esc(x.warming?'Warming':x.connected?'Connected':'Offline')+'</span></div>').join('')+Object.entries(v.fast_errors||{}).map(([k,x])=>'<div class="feed"><b>'+esc(k)+'</b><span class="down">'+esc(x)+'</span></div>').join('');
  $('structure').innerHTML=cells([['BRTI VOL / √SEC',usd(m.sigma_second)],['FINAL-MINUTE TICKS',m.prefix_count==null?'—':m.prefix_count+'/60'],['FLOW FEATURE',m.flow_ready?'Ready':'Neutral fallback'],['BOOK',v.book_transport||'—']]);
  set('lastUpdate','Last updated '+new Date(s.updated_wall*1000).toLocaleTimeString());
}
async function sync(){try{const r=await fetch('/api/state',{cache:'no-store'});if(!r.ok)throw Error();render(await r.json())}catch{set('status','OFFLINE');$('status').className='led';set('decision','WAIT');set('yes','—');set('no','—');set('confidence','Disconnected');set('expected','—');set('lastUpdate','Disconnected — displayed values may be stale')}}
/* Final-minute paper test: scored by the price recorder, shown here. It never touches the V3 forecasts. */
const FM_URL='https://btc-price-delay-recorder.onrender.com/finalminute';
const sc=v=>v==null?'—':(v>=0?'+':'−')+Math.abs(v*100).toFixed(1)+'¢';
const sd=v=>v==null?'—':(v>=0?'+$':'−$')+Math.abs(v).toFixed(2);
function renderFinal(d){
  const p=d.books?.[d.primary]||{},f=d.books?.['0.4']||{},l=d.live||{};
  set('fmVerdict',d.verdict||'—');
  $('fmStats').innerHTML=cells([['PAPER BETS',(p.bets||0)+' ('+(p.settled||0)+' settled)'],['WON',p.settled?p.won+' of '+p.settled:'—'],['AVERAGE PER CONTRACT',sc(p.avg)],['TOTAL, 1 CONTRACT EACH',sd(p.total)],['LIKELY TRUE AVERAGE',p.low==null?'Needs 10 bets':sc(p.low)+' to '+sc(p.high)],['MARKETS CHECKED',d.markets||0]]);
  const s=l.left==null?'':Math.max(0,Math.round(l.left))+' s left';
  set('fmLive',l.state==='CHECKING'?'Checking now, '+s+': odds '+pct(l.prob)+' YES · YES costs '+cents(l.yes_ask)+' · NO costs '+cents(l.no_ask)+(l.filled?' · paper-bought '+l.filled[0]+' at '+cents(l.filled[1]):l.signal?' · signal '+l.signal:' · no gap'):l.state==='WAITING'?'Waiting for the last minute':l.state==='DONE'?(l.filled?'This market: paper-bought '+l.filled[0]+' at '+cents(l.filled[1]):'This market: no more checks'):l.state==='NO DATA'?'Missing price data, not checking':'Waiting for a market');
  set('fmFast','At 0.4 s delay: '+(f.settled?sc(f.avg)+' over '+f.settled+' bets':'—'));
  renderTable('fmBets',(d.recent||[]).map(b=>'<tr><td>'+esc(b.ticker)+'</td><td>'+Math.round(b.left_s)+' s</td><td>'+esc(b.side)+'</td><td>'+pct(b.prob)+'</td><td>'+cents(b.price)+'</td><td>'+esc(Number(b.size).toLocaleString())+'</td><td class="'+(b.won==null?'muted':b.won?'up':'down')+'">'+(b.won==null?'PENDING':b.won?'WON':'LOST')+'</td><td class="'+color(b.pnl)+'">'+sc(b.pnl)+'</td></tr>'),8);
}
async function syncFinal(){if(document.hidden)return;try{const r=await fetch(FM_URL,{cache:'no-store'});if(!r.ok)throw Error();renderFinal(await r.json())}catch{set('fmVerdict','RECORDER OFFLINE');set('fmLive','No connection to the price recorder. Numbers shown may be old.')}}
syncFinal();setInterval(syncFinal,2000);
/* 10-14 minute paper test: also scored by the price recorder. */
const EARLY_URL='https://btc-price-delay-recorder.onrender.com/early';
function renderEarly(d){
  const b=d.book||{},l=d.live||{},o=l.order;set('eVerdict',d.verdict||'—');
  $('eStats').innerHTML=cells([['PAPER ORDERS',(b.orders||0)+' ('+(b.filled||0)+' filled)'],['WON',b.settled?b.won+' of '+b.settled:'—'],['AVERAGE PER CONTRACT',sc(b.avg)],['TOTAL, 1 CONTRACT EACH',sd(b.total)],['LIKELY TRUE AVERAGE',b.low==null?'Needs 30 fills':sc(b.low)+' to '+sc(b.high)],['MARKETS CHECKED',d.markets||0]]);
  const view=l.prob==null?'':' At '+l.minutes+' min: my odds '+pct(l.prob)+' YES, Kalshi '+(l.mid==null?'has no price':pct(l.mid))+'.';
  set('eLive',(l.note?l.note+', not checking yet.':o?'This market: '+o.side+' order at '+cents(o.price)+', '+({FILLED:'filled',RESTING:'waiting to fill'}[o.state]||'not filled')+'.':l.state==='CHECKING'?'Checking this market.':l.state==='DONE'?'This market: no order.':'Waiting for a market.')+view+(l.counts===false?' (Not counted yet.)':''));
  renderTable('eBets',(d.recent||[]).map(x=>'<tr><td>'+esc(x.ticker)+'</td><td>'+esc(x.minutes)+' min</td><td>'+esc(x.side)+'</td><td>'+pct(x.prob==null?null:x.side==='YES'?x.prob:1-x.prob)+'</td><td>'+cents(x.price)+'</td><td>'+(x.filled?'Yes':'No')+'</td><td class="'+(x.won==null?'muted':x.won?'up':'down')+'">'+(!x.filled?'—':x.won==null?'PENDING':x.won?'WON':'LOST')+'</td><td class="'+color(x.pnl)+'">'+sc(x.pnl)+'</td></tr>'),8);
}
async function syncEarly(){if(document.hidden)return;try{const r=await fetch(EARLY_URL,{cache:'no-store'});if(r.status===503){set('eVerdict','LOADING HISTORY');return}if(!r.ok)throw Error();renderEarly(await r.json())}catch{set('eVerdict','RECORDER OFFLINE');set('eLive','No connection to the price recorder. Numbers shown may be old.')}}
syncEarly();setInterval(syncEarly,5000);
/* Value model paper test: scored by the price recorder. */
const VALUE_URL='https://btc-price-delay-recorder.onrender.com/value',STRONG_URL='https://btc-price-delay-recorder.onrender.com/strong';
function renderValue(d,i='v'){
  const b=d.book||{},l=d.live||{},o=l.bet;set(i+'Verdict',d.verdict||'—');
  $(i+'Stats').innerHTML=cells([['PAPER BETS',b.bets||0],['WON',b.settled?b.won+' of '+b.settled:'—'],['AVERAGE PER CONTRACT',sc(b.avg)],['TOTAL, 1 CONTRACT EACH',sd(b.total)],['LIKELY TRUE AVERAGE',b.low==null?'Needs 30 bets':sc(b.low)+' to '+sc(b.high)],['MARKETS CHECKED',d.markets||0]]);
  const view=l.prob==null?'':' At '+l.minutes+' min: model '+pct(l.prob)+' YES, Kalshi '+(l.mid==null?'has no price':pct(l.mid))+'.';
  set(i+'Live',(l.note?l.note+', not checking yet.':o?'This market: bought '+o.side+' at '+cents(o.price)+'.':l.state==='CHECKING'?'Checking this market.':l.state==='DONE'?'This market: no bet.':'Waiting for a market.')+view+(l.counts===false?' (Not counted yet.)':''));
  renderTable(i+'Bets',(d.recent||[]).map(x=>'<tr><td>'+esc(x.ticker)+'</td><td>'+esc(x.minutes)+' min</td><td>'+esc(x.side)+'</td><td>'+pct(x.side==='YES'?x.prob:1-x.prob)+'</td><td>'+cents(x.price)+'</td><td>'+esc(x.size)+'</td><td class="'+(x.won==null?'muted':x.won?'up':'down')+'">'+(x.won==null?'PENDING':x.won?'WON':'LOST')+'</td><td class="'+color(x.pnl)+'">'+sc(x.pnl)+'</td></tr>'),8);
}
async function syncValue(url=VALUE_URL,i='v'){if(document.hidden)return;try{const r=await fetch(url,{cache:'no-store'});if(r.status===503){set(i+'Verdict','LOADING HISTORY');return}if(!r.ok)throw Error();renderValue(await r.json(),i)}catch{set(i+'Verdict','RECORDER OFFLINE');set(i+'Live','No connection to the price recorder. Numbers shown may be old.')}}
const syncModels=()=>{syncValue();syncValue(STRONG_URL,'s')};syncModels();setInterval(syncModels,5000);
/* Paper auto trader: the account is kept by the price recorder. */
const AUTO_URL='https://btc-price-delay-recorder.onrender.com/auto';
function renderAuto(d){
  const a=d.main||{},b=d.small||{},t=a.today||{},o=d.order,by=a.by||{},open=a.open||[],sig=k=>k==='final'?'Final minute':k==='value'?'Value model':'10–14 min',rec=k=>{const x=by[k];return x&&x.settled?x.won+' of '+x.settled+' won · '+sd(x.pnl):'None yet'};set('aStatus',a.status||'—');
  $('aStats').innerHTML=cells([['BALANCE',usd(a.balance)],['TODAY',(t.pnl==null?'—':sd(t.pnl))+' · '+(t.won||0)+' won, '+(t.lost||0)+' lost'],['NEXT BET, 10%',a.status==='TRADING'?usd(a.next_bet):'—'],['VALUE MODEL BETS',rec('value')],['10–14 MIN BETS (OFF)',rec('early')],['SAME BETS AT 3%',usd(b.balance)]]);
  set('aLive',a.status==='DONE FOR TODAY'?'3 losses today, so it is done until midnight ET. Bets skipped so far: '+(a.skipped||0)+'.':a.status==='OUT OF MONEY'?'The balance is too small to bet.':open.length?'In a bet: '+open.map(x=>x.side+' at '+cents(x.price)+' ('+sig(x.kind)+')').join(' and ')+'.':o&&o.state==='RESTING'?'Limit order waiting: '+o.side+' at '+cents(o.price)+'. It bets only if this fills.':'Waiting for the next signal.');
  renderTable('aBets',(a.recent||[]).map(x=>'<tr><td>'+esc(new Date(x.t*1000).toLocaleString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}))+'</td><td>'+sig(x.kind)+'</td><td>'+esc(x.side)+' at '+cents(x.price)+'</td><td>'+esc(x.contracts)+'</td><td>'+usd(x.cost)+'</td><td class="'+(x.won==null?'muted':x.won?'up':'down')+'">'+(x.won==null?'PENDING':x.won?'WON':'LOST')+'</td><td class="'+color(x.pnl)+'">'+(x.pnl==null?'—':sd(x.pnl))+'</td><td>'+usd(x.balance)+'</td></tr>'),8);
}
async function syncAuto(){if(document.hidden)return;try{const r=await fetch(AUTO_URL,{cache:'no-store'});if(r.status===503){set('aStatus','LOADING');return}if(!r.ok)throw Error();renderAuto(await r.json())}catch{set('aStatus','RECORDER OFFLINE');set('aLive','No connection to the price recorder. Numbers shown may be old.')}}
syncAuto();setInterval(syncAuto,5000);
sync();setInterval(sync,1000);window.addEventListener('resize',()=>{if(last)chart(last)});
