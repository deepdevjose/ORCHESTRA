const $ = id => document.getElementById(id)
let data = /*INITIAL*/null
let selected = 3
const robot = i => `A0${i+1}`
const actions = ['Continue','Inspect','Preventive maintenance','Major service','Urgent maintenance','Pause']
const row = () => data.robots[selected]
const quick=!!data.shift?.quick
const hasTwin=!!data.shift?.twin
const routing=data.context.routing
const capped=routing && ['selective','random'].includes(routing.mode)
let twin, connected=true
const alerting = r => data.shift ? !!r.ticket && !r.answered && (quick?r.review_left>0:data.shift.slot<r.deadline) : !r.busy && r.orchestra_urgency >= 35
function duration(seconds){
 const n=Math.max(0,Math.ceil(seconds))
 return String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0')
}
const axis = () => data.shift?'Poll':'Cycle'
const indexOfFrame = f => f.poll ?? f.cycle
const queue = () => data.robots.map((r,i)=>alerting(r)?i:-1).filter(i=>i>=0)
const hasAlert = r => r.sensors.alarm_code || r.ticket || r.prediction_error || r.orchestra_urgency>=35
const tone = u => u>=68?'red':u>=35?'amber':'blue'
const number = n => n.toLocaleString('en-US')
const pill = (text,color='blue') => `<span class="pill ${color}">${text}</span>`
const bar = n => `<div class="bar"><i style="width:${Math.min(n,100)}%"></i></div>`
const paths = {
 home:'M3 10l9-8 9 8v11h-6v-7H9v7H3Z',
 fleet:'M4 20v-3l4-5 3 2-3 6H4ZM8 12l2-6m3 0 6 7m-9 1 7 1M8 5a3 3 0 1 0 6 0 3 3 0 1 0-6 0M17 14a2 2 0 1 0 4 0 2 2 0 1 0-4 0M19 16v4h3',
 people:'M4 20v-2a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v2M6 6.5a3.5 3.5 0 1 0 7 0 3.5 3.5 0 1 0-7 0M16 3a3.5 3.5 0 0 1 0 7m1 3q5 1 5 7',
 flask:'M8 2h8M10 2v8L3 20q0 1 1 1h16q1 0 1-1l-7-10V2M7 15h10',
 calendar:'M3 5h18v16H3zM3 10h18M8 2v5m8-5v5M7 14h3',
 book:'M2 4q6-2 10 1 4-3 10-1v16q-6-2-10 1-4-3-10-1ZM12 5v16',
 clock:'M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0M12 6v6l5 2',
 info:'M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0M12 11v6m0-10v.4',
 box:'M2 7l10-5 10 5v10l-10 5-10-5ZM2 7l10 5 10-5M12 12v10M7 4.5l10 5',
 layers:'M2 7l10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5',
 down:'M6 9l6 6 6-6',
 alert:'M11 3q1-1.5 2 0l9 16q1 2-1 2H3q-2 0-1-2ZM12 9v5m0 3v.3',
 trend:'M1 12h5L9 3l4 18 3-13 2 4h5',
 star:'M10 3q0 9 8 9-8 0-8 9 0-9-8-9 8 0 8-9ZM19 1v6m-3-3h6',
 play:'M6 3l14 9-14 9Z', pause:'M8 4v16M16 4v16',
 search:'M3 10a7 7 0 1 0 14 0 7 7 0 1 0-14 0M15 15l7 7',
 wrench:'M14 3q-5 2-3 8l-8 8a2 2 0 0 0 3 3l8-8q8 2 8-7l-5 4-4-4 4-5Z'
}
const icon = key => `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[key]}"/></svg>`
document.querySelectorAll('[data-icon]').forEach(i=>i.outerHTML=icon(i.dataset.icon))
function clock(){
 $('clock').textContent='UTC '+new Date().toISOString().slice(0,19).replace('T',' ')
}
clock()
setInterval(clock,1000)

const channels=[
 ['current_a',510,'#0756ff','Current','A'],
 ['voltage_v',51,'#008bcc','Voltage','V'],
 ['wire_m_min',25.5,'#009965','Wire feed','m/min'],
 ['urgency',100,'#ed4352','Urgency','pts']
]
function chart(i,kind){
 const spark=kind==='spark', small=kind==='mini'
 const frames=data.frames.map(frame=>frame[i])
 if(frames.length<2)return '<p>Awaiting samples…</p>'
 const series=spark?[['urgency',100,'#0860ff','Urgency','pts']]:channels.slice(0,small?3:4)
 const w=spark?232:small?305:650, h=spark?61:small?119:226
 const left=spark?32:small?35:56, bottom=h-(spark?7:small?21:42), top=spark?7:12
 const x=j=>left+j*(w-left-12)/(frames.length-1)
 const max=spark?100:Math.max(40,10*Math.ceil(Math.max(...frames.flatMap(r=>series.map(([k,lim])=>100*r[k]/lim)))/10))
 const y=p=>bottom-p*(bottom-top)/max
 const grid=(x1,y1,x2,y2)=>`<path d="M${x1} ${y1}L${x2} ${y2}" stroke="#dde6f3"/>`
 const label=(x,y,t,anchor='middle')=>`<text x="${x}" y="${y}" text-anchor="${anchor}">${t}</text>`
 let svg=`<svg class="chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="${robot(i)} · ${axis()} ${indexOfFrame(frames[0])}–${indexOfFrame(frames.at(-1))}">`
 const n=spark?2:4
 for(let j=0;j<=n;j++){
   const p=j*max/n
   svg+=grid(left,y(p),w-12,y(p))+label(left-7,y(p)+4,p+(spark?'':'%'),'end')
 }
 if(!spark){
   const ticks=Math.min(frames.length-1,small?5:8)
   for(let j=0;j<=ticks;j++){
     const idx=Math.round(j*(frames.length-1)/ticks)
     svg+=grid(x(idx),top,x(idx),bottom)+label(x(idx),bottom+16,indexOfFrame(frames[idx]))
   }
   if(!small)svg+=label(w/2,h-4,axis()+'   ·   % of signal range')
 }
 series.forEach(([key,lim,color,title,unit],k)=>{
   const line=frames.map((f,j)=>`${x(j)},${y(f[key]*100/lim)}`).join(' ')
   if(spark || k===3)svg+=`<polygon points="${left},${bottom} ${line} ${x(frames.length-1)},${bottom}" fill="${color}" opacity=".075"/>`
   svg+=`<polyline points="${line}" fill="none" stroke="${color}" stroke-linejoin="round" stroke-width="${k===0?2.3:1.8}" ${k===1?'stroke-dasharray="6 4"':''}/>`
 })
 if(!spark)frames.forEach((f,j)=>{
   const width=x(1)-x(0)
   svg+=`<rect x="${x(j)-width/2}" y="${top}" width="${width}" height="${bottom-top}" fill="transparent"><title>${axis()} ${indexOfFrame(f)} · ${series.map(([key,,color,name,unit])=>name+' '+f[key].toFixed(2)+' '+unit).join(' · ')}</title></rect>`
 })
 svg+='</svg>'
 const legend=series.map(([key,lim,color,name,unit],j)=>`<span><i style="color:${color};border-top-style:${j===1?'dashed':'solid'}"></i>${small?['I','V','Wire'][j]:name} (${unit})</span>`).join('')
 return svg+(spark?'':`<div class="legend" title="100% = 510 A, 51 V, 25.5 m/min or 100 urgency points">${legend}</div>`)
}
function card(r,i){
 return `<button class="card ${r.cohort==='nueva'?'new':''}" aria-pressed="${i===selected}" data-i="${i}">${cardContent(r,i)}</button>`
}
function cardContent(r,i){
 const s=r.sensors,u=r.orchestra_urgency,young=r.cohort==='nueva'
 const state=s.alarm_code?'red':r.busy?'amber':r.state==='READY'?'green':'blue'
 const values=[['I (A)',s.current_a.toFixed(1)],['V (V)',s.voltage_v.toFixed(1)],['Wire (m/min)',s.wire_m_min.toFixed(2)],['P (kW)',(s.power_w/1000).toFixed(2)],['Deferred',r.deferred_steps]]
 if(data.shift)values[4]=['Shift pcs',r.completed+'/'+r.target]
 return `
 <span class="row"><b>Robot ${robot(i)}</b>${pill(young?'New':'Old',young?'blue':'gray')}
 ${pill(r.state.replace('_',' '),state+' status')}${pill(u>=68?'High':u>=35?'Medium':'Low',tone(u)+' severity')}</span>
 <span class="spark"><span>Urgency<strong class="number c-${tone(u)}">${u.toFixed(1)}</strong></span>${hasTwin?'':chart(i,'spark')}</span>
 <span class="metrics">${values.map(([k,v])=>`<span>${k}<strong>${v}</strong></span>`).join('')}</span>`
}
function events(){
 const log=[]
 const add=(cycle,tag,color,i,text)=>{
   if(!$('filter').value||$('filter').value===tag)
     log.push({cycle, html:`<div class="event"><span>${axis()[0]}${cycle}</span>${pill(tag,color)}<span>${robot(i)} · ${text}</span></div>`})
 }
 data.frames.forEach((frame,j)=>frame.forEach((r,i)=>{
   const prior=data.frames[j-1]?.[i]
   if(prior?.state!==r.state)add(indexOfFrame(r),'STATE','blue',i,r.state.replace('_',' '))
   if(r.urgency>=35 && (!prior||prior.urgency<35||prior.state!==r.state))
     add(indexOfFrame(r),'ALERT',tone(r.urgency),i,'Urgency '+r.urgency.toFixed(1)+' / 100')
 }))
 for(const e of data.history){
   if(data.shift){
     if(e.source==='automatic')add(e.poll,'AUTO','blue',e.robot,actions[e.recommended]+' · '+e.status)
     else add(e.poll,'REVIEW',e.human?'green':'amber',e.robot,(e.human?actions[e.human.action]:'No response')+' · '+e.status)
     continue
   }
   const o=e.outcomes[e.robot]
   add(e.cycle,'REVIEW','green',e.robot,actions[e.action]+' → '+(o.blocked?'Blocked':o.state))
 }
 $('log').innerHTML=log.reverse().sort((a,b)=>b.cycle-a.cycle).map(e=>e.html).join('')||'<p>No events of this type.</p>'
}
function metrics(){
 const fleet=data.robots,order=data.context.order
 const pieces=fleet.reduce((a,r)=>a+r.sensors.pieces,0), pct=100*pieces/order
 const downtime=data.shift?.downtime ?? fleet.length*row().cycle-pieces
 const used=10-row().available
 const avg=fleet.reduce((a,r)=>a+r.orchestra_urgency,0)/fleet.length
 const tile=(type,label,value,color='',extra='')=>`<section><span class="${color}">${icon(type)}</span><div>${label}<strong class="${color}">${value}</strong>${extra}</div></section>`
 $('kpis').innerHTML=tile('layers','Production',`${number(pieces)} / ${number(order)}`,'',`<div class="row progress">${bar(pct)}${pct.toFixed(1)}%</div>`)
 +tile('clock','Downtime',`${downtime} <small>${data.shift?'robot-slots':'robot-cycles'}</small>`)
 +tile('alert','Active alerts',fleet.filter(hasAlert).length,'c-red')
 +tile('people','Staff utilization',`${10*used}% <small>(${used} / 10)</small>`)
 +tile('trend','Avg. urgency',avg.toFixed(2),'c-'+tone(avg))
}
let formKey, lastReceipt
function forecastDetails(r){
 const panel=$('uncertainty')
 panel.hidden=false
 const f=r.review_evidence || r.forecast
 if(!f){
   panel.textContent=r.prediction_error?'Forecast unavailable · Inspection fallback':
    r.sensors.alarm_code?'Alarm latched · Automatic urgent service':'Uncertainty · Awaiting an active welding forecast'
   return
 }
 const reasons={
   unusual_signal:'Unusual signal ('+f.channel+')',
   action_boundary:'Possible actions range from '+actions[f.low_action]+' to '+actions[f.high_action],
   warning_conflict:'Position warning raises the action level'
 }
 const reason=f.flags.map(k=>reasons[k]).join(' · ') || 'One action across the interval'
 const kind=r.review_evidence?'At request':'Latest forecast'
 panel.innerHTML=`<div class="row"><b>Uncertainty · ${kind}</b><strong>±${f.radius.toFixed(1)} pts</strong></div>
 <div class="range" aria-hidden="true"><i style="left:${f.lower}%;width:${f.upper-f.lower}%"></i>
 ${[35,52,68,84].map(v=>`<em style="left:${v}%"></em>`).join('')}
 <b style="left:${f.score}%"></b></div>
 <p>XGBoost ${f.score.toFixed(1)} · Interval ${f.lower.toFixed(1)}–${f.upper.toFixed(1)} / 100</p>
 <p>${reason}</p>`
}
function renderReceipt(){
 if(!lastReceipt)return
 const h=lastReceipt
 const result=data.history.find(e=>e.robot===h.robot && e.human?.timestamp===h.timestamp)
 if(result)h.status=result.status
 const status=h.status?.toUpperCase()??'RECORDED'
 $('receipt').textContent=`${status} · ${h.robot_id} · ${actions[h.action]} · Urgency ${h.robot_urgency.toFixed(1)} · ${h.timestamp.slice(11,19)} UTC`
}
function review(){
 renderReceipt()
 const r=row(),u=r.orchestra_urgency,s=r.sensors,q=queue()
 $('pending').textContent=q.length+' pending'
 if(hasTwin)showAlerts()
 $('name').innerHTML='Robot '+robot(selected)+pill(r.cohort==='nueva'?'New':'Old','gray')
 $('position').textContent=q.includes(selected)?`${q.indexOf(selected)+1} / ${q.length}`:`${selected+1} / 6`
 const stopped=hasTwin && ['MAINTENANCE','INSPECTION','RECOVERY','PAUSED'].includes(r.state)
 const title=stopped?r.arm.mode[0].toUpperCase()+r.arm.mode.slice(1)+' · Production stopped':r.busy?'Service in progress':s.alarm_code?'Alarm '+s.alarm_code:r.prediction_error?'Prediction error':alerting(r)?'Maintenance review requested':'Routine monitoring'
 const evidence=r.busy?`${r.busy} service step(s) remaining.`:
 `TCP deviation ${s.deviation_mm.toFixed(3)} mm · Load ${(r.production_load*100).toFixed(1)}% · ${r.deferred_steps} deferred steps.`
 $('notice').className='notice '+tone(u)
 $('notice').innerHTML=icon(alerting(r)?'alert':'info')+`<div><h3>${title}</h3><p>${evidence}</p></div>`
 if(!hasTwin)$('mini').innerHTML=chart(selected,'mini')
 $('tags').innerHTML=pill(r.state.replace('_',' '),s.alarm_code?'red':'blue')+pill('Cycle '+r.cycle,'gray')+pill(`XGBoost ${r.predicted_urgency?.toFixed(1)??'—'}`,tone(u))
 const recommended=r.busy||stopped?'Wait for the robot to return to service':actions[r.recommended_action]+` · ${r.recommended_staff} staff`
 $('advice').innerHTML=`<h3>${icon('star')}Orchestra recommendation</h3><p>${recommended}. ${s.alarm_code?'Only major or urgent service clears a latched alarm.':'Review the signals and production order before applying.'}</p>
 <div class="row">Urgency <b>${u.toFixed(1)} / 100</b>${bar(u)}</div>`
 $('free').textContent=r.available+' / 10'
 if(routing){
   forecastDetails(r)
   const counts=data.shift.routing_counts
   $('protocol').hidden=false
   $('mode').textContent=routing.mode==='automatic'?'Automatic control':routing.mode+' review'
   $('budget').textContent=counts.requested+' / '+counts.eligible+' forecasts sent to review'+
     (capped?' · Cap '+(100*routing.budget).toFixed(1)+'%':'')
   $('quickInfo').querySelector('p').textContent=alerting(r)||r.manual?
     'One click records the action, current urgency, uncertainty and time.':
     r.answered?'Response recorded. Waiting for dispatch.':
     routing.mode==='automatic'?'Automatic control. No operator input.':q.length?'Choose a pending robot to submit a decision.':'Automatic operation. Wait for a review request.'
 }
 if(data.shift){
   const left=quick?r.review_left:r.deadline-data.shift.slot
   const windowLeft=quick && !data.shift.timing.response_slots?duration(left):Math.max(0,left)+' slots'
   $('queueInfo').textContent=r.answered?'Response queued for next slot':r.ticket?
     'Review open · '+windowLeft+' left · '+(s.welding?'Production continues':r.state):
     r.prediction_error?'Forecast failed · '+r.prediction_error:r.predicting?'Predicting…':
     r.forecast_piece!=null?'Last forecast at order piece '+r.forecast_piece:'No forecast yet · Observable warning only'
   if(stopped&&!r.ticket)$('queueInfo').textContent=robot(selected)+' · '+r.state
   if(hasTwin && r.manual)$('queueInfo').textContent='Manual action available · '+robot(selected)
   if(routing && alerting(r)){
     const why={selective:'Uncertainty',random:'Random sample',all:'Full review'}[routing.mode]
     $('queueInfo').textContent=robot(selected)+' · '+why+' · '+windowLeft+' left'
   }
   if(routing && s.alarm_code && !r.ticket)$('queueInfo').textContent=robot(selected)+' · Automatic urgent service · Production stopped'
   const key=selected+'-'+r.ticket+'-'+r.answered+'-'+alerting(r)+'-'+!!r.manual+'-'+connected
   if(formKey===key)return
   formKey=key
 }
 $('decision').reset()
 $('count').textContent='0 / 300'
 $('error').textContent=''
 const disabled=data.shift?(!connected || (!alerting(r)&&!r.manual)):!!r.busy
 if(quick){
   $('manualFields').hidden=true
   $('manualFields').querySelectorAll('input,textarea,button').forEach(el=>el.disabled=true)
   $('quickInfo').hidden=false
   $('decision').querySelector('fieldset').disabled=disabled
   $('decision').querySelector('legend').textContent='Choose action · '+robot(selected)
   $('choices').innerHTML=[0,1,2,4,3,5].map(i=>`<button type="submit" value="${i}" class="choice a${i}">
     ${icon(['play','search','wrench','wrench','alert','pause'][i])}
     <span><b>${actions[i]}</b><small>${data.staff[i]+' staff'}</small></span></button>`).join('')
   return
 }
 for(const input of $('decision').elements)input.disabled=disabled
 $('staff').min=0
 $('staff').max=10
 $('choices').innerHTML=[0,1,2,4,3,5].map(i=>`<label class="choice a${i}">
 <input type="radio" name="action" value="${i}" required>${icon(['play','search','wrench','wrench','alert','pause'][i])}
 <span><b>${actions[i]}${[2,3,4].includes(i)?' ('+data.staff[i]+')':''}</b>
 ${i<2?'<small>'+(i?'1 person':'Keep current operation')+'</small>':''}</span></label>`).join('')
}
function render(){
 const {context:c,robots}=data
 $('live').textContent='LIVE · '+c.participant
 $('order').textContent=number(c.order)+' pieces'
 $('audit').classList.toggle('on',c.audit)
 $('audit').setAttribute('aria-label','Audit mode '+(c.audit?'on':'off')+'. View session settings')
 const young=robots.filter(r=>r.cohort==='nueva').length
 $('new').textContent=`New robot (${young})`
 $('old').textContent=`Old robot (${robots.length-young})`
 if($('fleet').dataset.poll!==String(data.shift?.poll) || $('fleet').dataset.selected!==String(selected) || !quick){
   const fleet=$('fleet')
   if(!fleet.children.length)fleet.innerHTML=robots.map(card).join('')
   else robots.forEach((r,i)=>{
     const button=fleet.children[i]
     button.setAttribute('aria-pressed',i===selected)
     button.innerHTML=cardContent(r,i)
   })
   $('fleet').dataset.poll=data.shift?.poll
   $('fleet').dataset.selected=selected
 }
 if(!$('robot').options.length)$('robot').innerHTML=robots.map((r,i)=>`<option value="${i}">Robot: ${robot(i)}</option>`).join('')
 $('robot').value=selected
 $('period').textContent='— last '+data.frames.length+(data.shift?' polls':' cycles')
 if(data.shift){
   const sh=data.shift, cfg=sh.timing
   $('shift').hidden=false
   $('start').hidden=sh.status!=='ready'
   $('live').textContent=sh.status.toUpperCase()+' · '+c.participant
   $('shiftName').textContent='Cycle '+sh.cycle+' · '+sh.name
   $('quota').textContent=robots.reduce((n,r)=>n+r.completed,0)+' / '+sh.target+' pieces'
   $('sampling').textContent=cfg.poll_ms+' ms · '+cfg.polls+' polls per piece · '+(cfg.adaptive?'Adaptive ≤ ':'Every ')+cfg.interval+' pcs · '+sh.failures+' faults'
   if(quick){
     $('start').textContent='Agree & start'
     $('recordNotice').hidden=sh.status!=='ready'
     $('sampling').textContent=cfg.polls+' polls per piece · '+(cfg.adaptive?'Adaptive ≤ ':'Every ')+cfg.interval+' pcs · '+sh.failures+' faults'
     $('shiftTime').textContent=cfg.poll_ms || sh.status==='complete'?'Elapsed '+duration(Math.floor(sh.elapsed)):
       sh.elapsed>cfg.shift_seconds?'Overtime +'+duration(sh.elapsed-cfg.shift_seconds):'Target in '+duration(cfg.shift_seconds-sh.elapsed)
   }
 }
 $('chart').innerHTML=chart(selected,'main')
 events()
 metrics()
 review()
 if(hasTwin){
   twin?.update(robots,selected,connected)
   $('focusArm').textContent='Focus '+robot(selected)
   showSignals()
 }
}
function select(i){
 if(selected===i)return
 selected=i
 render()
}
function move(dir){
 const q=queue()
 const pool=q.length?q:data.robots.map((r,i)=>i)
 select(pool.includes(selected)?pool[(pool.indexOf(selected)+dir+pool.length)%pool.length]:pool[dir===1?0:pool.length-1])
}
$('prev').onclick=()=>move(-1)
$('next').onclick=()=>move(1)
$('filter').onchange=events
$('robot').onchange=e=>select(+e.target.value)
$('fleet').onclick=e=>{
 const card=e.target.closest('button')
 if(card){
   select(+card.dataset.i)
   $('fleet').children[selected].focus({preventScroll:true})
 }
}
$('choices').onchange=e=>{
 const n=data.staff[+e.target.value]
 Object.assign($('staff'),{min:n,max:n?10:0,value:n})
}
$('reason').oninput=e=>$('count').textContent=e.target.value.length+' / 300'
$('decision').onsubmit=async e=>{
 e.preventDefault()
 if(quick && (!connected || !e.submitter || (!alerting(row())&&!row().manual) || document.body.inert))return
 const body=quick?{cycle:row().cycle,ticket:row().ticket,manual:row().manual,robot:selected,action:+e.submitter.value,
 clicked_at:new Date().toISOString(),displayed_urgency:row().orchestra_urgency}:
 {cycle:row().cycle,ticket:row().ticket,robot:selected,action:+new FormData(e.target).get('action'),staff:+$('staff').value,
 human_urgency_score:+$('score').value,confidence:+$('confidence').value,consent:$('consent').checked,rationale:$('reason').value}
 revision++
 document.body.inert=true
 try{
   const res=await fetch('/decide',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
   const result=await res.json()
   if(!res.ok)throw Error(result.error)
   data=result
   render()
   if(quick){
     lastReceipt=result.receipt
     renderReceipt()
   }
   if(data.shift)return
   const outcome=data.history.at(-1).outcomes[body.robot]
   $('error').textContent=outcome.blocked?'Decision logged. Action blocked by staffing or alarm.':''
 }catch(error){$('error').textContent=error.message}
 finally{document.body.inert=false}
}
const modal=document.querySelector('dialog')
function show(title,html){
 $('title').textContent=title
 $('content').innerHTML=html
 modal.showModal()
}
$('close').onclick=()=>modal.close()
$('overview').onclick=()=>window.scrollTo(0,0)
$('review').onclick=()=>{
 if(!alerting(row())&&queue().length)move(1)
 document.querySelector('aside').scrollIntoView({block:'start'})
 $('next').focus({preventScroll:true})
}
$('inspect').onclick=$('signals').onclick=()=>{
 if(hasTwin){
   $('telemetry').scrollIntoView({block:'start'})
   return
 }
 const r=row()
 show(`Robot ${robot(selected)} · Cycle ${r.cycle}`,`<p>${r.state} · Production load ${(100*r.production_load).toFixed(1)}% · ${r.deferred_steps} deferred</p>
 <dl>${Object.entries(data.labels).map(([k,label])=>`<div><dt>${label}</dt><dd>${+r.sensors[k].toFixed(3)}</dd></div>`).join('')}</dl>`)
}
$('sessions').onclick=()=>{
 if(data.shift){
   show('Recent decisions · '+data.context.participant,'<p>Completed decisions include automatic actions, timeouts, blocked actions and superseded requests.</p>')
   for(const e of [...data.history].reverse()){
     const h=e.human, o=e.outcome, item=document.createElement('section')
     const response=h?actions[h.action]+' · '+h.timestamp.slice(11,19)+' UTC · Robot urgency '+(h.robot_urgency??h.human_urgency_score).toFixed(1):e.source==='automatic'?'Automatic':'No response · '+e.source
     item.textContent=`Cycle ${e.cycle} · Poll ${e.poll} · ${robot(e.robot)} · Recommended ${actions[e.recommended]} · ${response} · ${e.status} · Executed ${e.status==='executed'?actions[o.executed_action]:'—'} · ${o.state} · ${o.pieces} pieces`
     $('content').append(item)
   }
   return
 }
 show('Recent reviews · '+data.context.participant,'<p>Up to 64 local decisions. Each review advances the fleet by one cycle.</p>')
 if(!data.history.length)$('content').insertAdjacentHTML('beforeend','<section>No decisions recorded yet.</section>')
 for(const e of [...data.history].reverse()){
   const o=e.outcomes[e.robot], item=document.createElement('section')
   item.innerHTML=`<b>Cycle ${e.cycle} · ${robot(e.robot)}</b> · <time></time>
   <p>Orchestra ${actions[e.recommended]} → Human ${actions[e.action]} → ${o.blocked?'Blocked':actions[o.executed_action]}</p>
   <p>Urgency ${e.score} · Confidence ${e.confidence}% · Staff ${e.staff} requested, ${o.crew_used} used</p>
   <p>${o.state} · ${o.pieces} pieces · ${o.failure?'Failure':'No new failure'}</p>`
   item.querySelector('time').textContent=e.timestamp.slice(0,19)+' UTC'
   if(e.rationale)item.append(document.createTextNode(e.rationale))
   $('content').append(item)
 }
}
$('operator').onclick=$('audit').onclick=()=>show('Session settings',`<p>${data.context.participant} · ${data.context.version} · Audit mode ${data.context.audit?'on':'off'}</p>
 <p>Order and audit mode are fixed for session replay. Start a separate participant code with --audit to enable audit mode.</p>`)
$('experiment').onclick=()=>routing?show('ORCHESTRA-Aided · '+routing.mode,
 `<p>One forecast per ${data.shift.timing.adaptive?'up to ':''}${data.shift.timing.interval} completed pieces. ${capped?'The cumulative review cap is '+(100*routing.budget).toFixed(1)+'% of eligible forecasts.':''}</p>
 <p>Selective review prioritizes unusual signals, intervals spanning different actions and disagreement with the position warning. Random review draws the same number of candidates at each boundary for a given batch. Full review requests every eligible forecast. Automatic mode never requests input.</p>
 <p>The interval estimates synthetic XGBoost target uncertainty. The calibration target is 90% marginal coverage on reference data. Coverage can change on this line. The ticks mark action thresholds. An observable warning can raise the action above the forecast.</p>
 <p>${routing.allow_manual?'Additional manual decisions are logged separately.':'Only pending requests accept decisions.'} A latched alarm stops production and triggers automatic urgent service subject to staffing.</p>`):show('Arc-v2 sensitivity',`<p>This session uses the default synthetic arc-v2 controller. The offline PPO study uses empirical windows, a mechanistic hypothesis and four stress levels.</p>
 <p>Find comparative metrics and confidence intervals in results/arc_v2_sensitivity/README.md. The study excludes human decisions. No profile has been physically validated.</p>`)
$('docs').onclick=$('help').onclick=()=>show('Review guide',`<p>Local synthetic simulation. No hardware control. Select a robot to see its signals, history and Orchestra recommendation. ${hasTwin?'Signals opens 17 charts. Select an arm or an alert to review it. A queued action takes effect at the next production boundary if staffing and alarms permit.':'Fleet opens all 17 signals.'}</p>
 <p>Urgency is the larger of the latest available XGBoost estimate and the observable warning score, on a 0–100 scale. Medium starts at 35 and High at 68. ${routing?'Select a Pending robot. Auto requires no input. Experiments explains the review mode and uncertainty interval.':'In shift mode the queue lists open requests from forecasts or alarms.'}</p>
 <p>Charts use % of range. 100% corresponds to 510 A, 51 V, 25.5 m/min or 100 urgency points. Hover for units. Power approximates voltage × current. Downtime includes startup.</p>
 <p>${data.shift?'Start order runs two shifts by quota, day 60% and night 40%. The plant runs while you review. Answer an open ticket before expiry. At the next boundary your action takes priority. On timeout the original recommendation is attempted. A new fault or completed quota supersedes a pending ticket.':'Choose one action and enter your urgency and confidence. Review takes priority for this cycle. Other robots follow recommendations subject to available staff.'} See Sessions for outcomes. Use anonymous notes only.</p>`)
let revision=0, refreshing=false
async function refresh(start=false){
 if(!start && (refreshing || document.body.inert || data.shift.status==='complete'))return
 const id=++revision
 refreshing=true
 try{
   const options=start?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({consent:quick})}:{}
   const res=await fetch(start?'/start':'/state',{...options,signal:AbortSignal.timeout(3500)})
   const state=await res.json()
   if(id!==revision)return
   if(!res.ok)throw Error(state.error)
   connected=state.shift.status!=='error'
   data=state
   render()
 }catch(error){
   connected=false
   twin?.update(data.robots,selected,false)
   review()
   $('live').textContent='OFFLINE'
   $('error').textContent=error.message
 }
 finally{refreshing=false}
}
function setupTwin(){
 document.body.classList.add('twin')
 if(routing)$('filter').add(new Option('AUTO','AUTO'))
 for(const id of ['cell','telemetry','alerts','cellNav'])$(id).hidden=false
 $('cellNav').onclick=()=>$('cell').scrollIntoView({block:'start'})
 $('inspect').innerHTML=icon('trend')+'Signals'
 $('signalRobot').innerHTML=data.robots.map((_,i)=>`<option value="${i}">Robot ${robot(i)}</option>`).join('')
 $('signalRobot').onchange=e=>select(+e.target.value)
 $('focusArm').onclick=()=>twin?.focus(selected)
 $('resetView').onclick=()=>twin?.reset()
 $('alerts').innerHTML=data.robots.map((_,i)=>
   `<button hidden data-robot="${i}"><strong></strong><span></span></button>`
 ).join('')+'<p>No active alerts</p>'
 $('alerts').onclick=e=>{
   const item=e.target.closest('button')
   if(item)select(+item.dataset.robot)
 }
 import('/twin/scene.js').then(mod=>mod.mount($('viewport'),i=>{
   select(i)
   if(matchMedia('(max-width:1030px)').matches)document.querySelector('aside').scrollIntoView()
 })).then(view=>{
   twin=view
   twin.update(data.robots,selected,connected)
   $('linkState').textContent=connected?'ARC-V2 · SYNCED':'OFFLINE'
 }).catch(err=>{
   $('linkState').textContent='3D unavailable'
   $('viewport').textContent='Enable WebGL 2 and check the local CAD files. Fleet controls remain available.'
   console.error(err)
 })
}
function showAlerts(){
 const buttons=$('alerts').children
 for(const [i,r] of data.robots.entries()){
   const button=buttons[i]
   button.hidden=!hasAlert(r)
   if(button.hidden)continue
   const code=r.sensors.alarm_code
   const reason=code?'Alarm '+code:r.prediction_error?'Forecast error':r.ticket?'Review':'Warning'
   const left=data.shift.timing.response_slots?r.review_left+' slots':duration(r.review_left)
   const detail=r.answered?'Queued':alerting(r)?left:r.ticket?'Expired':r.busy?'Service':routing?'Auto':'Watch'
   button.style.order=alerting(r)?0:1
   button.setAttribute('aria-pressed',selected===i)
   button.className=code?'red':tone(r.orchestra_urgency)
   button.firstElementChild.textContent=robot(i)+' · '+(alerting(r)?'Pending · ':'')+r.orchestra_urgency.toFixed(1)+'/100'
   button.lastElementChild.textContent=reason+' · '+detail
 }
 $('alerts').lastElementChild.hidden=data.robots.some(hasAlert)
 if(twin)$('linkState').textContent=connected?'ARC-V2 · SYNCED':'OFFLINE'
}
const sensorGroups=[
 ['Welding process',['current_a','voltage_v','wire_m_min','power_w']],
 ['Motion & production',['tcp_x_mm','deviation_mm','pieces','service_age']],
 ['Arc & safety',['arc_ok','welding','collision','touch','welder_ready','welder_error']],
 ['Controller',['alarm_code','servo','program']]
]
const signalNames=['Current','Voltage','Wire feed','Power','TCP X','Deviation','Pieces','Service age','Arc established','Welding','Collision','Touch sensing','Welder ready','Welder error','Alarm code','Servo','Program']
const signalUnits=['A','V','m/min','kW','mm','mm','pcs','steps']
let signalKey
function showSignals(){
 const id=selected+'-'+data.shift.poll+'-'+data.shift.slot+'-'+data.shift.cycle
 if(signalKey===id)return
 signalKey=id
 $('signalRobot').value=selected
 const frames=data.frames.map(frame=>frame[selected])
 const current=row().sensors
 $('sampleInfo').textContent=`${robot(selected)} · ${row().state} · ${frames.length} polls · Values are current. Charts show recorded samples on individual scales.`
 let j=0
 $('signalGrid').innerHTML=sensorGroups.map(([group,keys])=>`<h3>${group}</h3>`+keys.map(key=>{
    const idx=j++, digital=idx>=8
    const scale=key==='power_w'?1000:1
    const format=v=>digital||idx===6||idx===7?String(v):(v/scale).toFixed(idx===5?3:2)
    const val=current[key]
    const values=frames.map(f=>f.sensors[key])
    const lo=idx>=8&&idx<14?0:Math.min(...values)
    const hi=idx>=8&&idx<14?1:Math.max(...values)
    const x=k=>5+208*k/Math.max(1,values.length-1)
    const y=v=>lo===hi?32:58-52*(v-lo)/(hi-lo)
    const path=values.map((v,k)=>k===0?`M5 ${y(v)}`:digital?`H${x(k)}V${y(v)}`:`L${x(k)} ${y(v)}`).join(' ')
    const chart=values.length?`<svg viewBox="0 0 218 67" aria-label="${signalNames[idx]} by poll">
      <path d="M5 6H213M5 32H213M5 58H213" stroke="#e1ebf6" fill="none"/>
      <path d="${path}" stroke="currentColor" fill="none" stroke-width="2"/>
      <circle cx="${x(values.length-1)}" cy="${y(values.at(-1))}" r="3" fill="currentColor"/>
      ${values.map((v,k)=>`<rect x="${x(k)-104/values.length}" width="${208/values.length}" height="67" fill="transparent"><title>Poll ${frames[k].poll} · ${format(v)}</title></rect>`).join('')}</svg>
      <small>Min ${format(Math.min(...values))} · Max ${format(Math.max(...values))}</small>`:'<p>Waiting for first poll</p>'
    const color=['collision','alarm_code','welder_error'].includes(key)&&val?'#be202e':digital?'#00756d':'#045ad0'
    return `<article style="color:${color}"><div class="row"><b>${signalNames[idx]}</b><strong>${format(val)} <small>${signalUnits[idx]||''}</small></strong></div>${chart}</article>`
 }).join('')).join('')
}
if(hasTwin)setupTwin()
if(data.shift){
 $('start').onclick=()=>refresh(true)
 setInterval(()=>refresh(),500)
}
render()
