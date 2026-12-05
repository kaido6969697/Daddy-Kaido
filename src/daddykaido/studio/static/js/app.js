/* Vanilla JS, escapes via textContent, no innerHTML with dynamic data */
const token = new URLSearchParams(location.search).get('token') || localStorage.getItem('dk_token') || '';
if (token) localStorage.setItem('dk_token', token);
const headers = () => ({'X-Access-Token': token, 'Content-Type':'application/json'});
function el(tag, cls){ const e=document.createElement(tag); if(cls) e.className=cls; return e; }
function setText(parent, text){ parent.textContent = text; }
function api(path, opts={}){ opts.headers = {...headers(), ...(opts.headers||{})}; return fetch(path, opts).then(r=>r.json()); }

// tabs
document.querySelectorAll('#tabs button').forEach(btn=>{
  btn.addEventListener('click', ()=>{
    document.querySelectorAll('#tabs button').forEach(b=>b.classList.remove('active'));
    btn.classList.add('active');
    document.querySelectorAll('main section').forEach(s=>s.style.display='none');
    const id='tab-'+btn.dataset.tab; const sec=document.getElementById(id); if(sec) sec.style.display='block';
  });
});
document.getElementById('hinglishToggle')?.addEventListener('change', e=>{
  document.documentElement.lang = e.target.checked ? 'hi' : 'en';
});

// providers hub
async function loadProviders(){
  const data = await api('/api/providers');
  const grid = document.getElementById('providersGrid'); if(!grid) return;
  grid.innerHTML='';
  (data.providers||[]).forEach(p=>{
    const card=el('div','card');
    const h=el('h4'); setText(h, p.name || p.id); card.appendChild(h);
    const badge=el('span','badge '+(p.has_key?'ok':'warn')); setText(badge, p.has_key ? 'key set' : 'no key'); card.appendChild(badge);
    if(p.trains_on_data==='true'){ const w=el('div'); setText(w,'⚠️ trains on data'); w.style.color='var(--warn)'; card.appendChild(w); }
    if(p.requires_card==='true'){ const n=el('div'); setText(n,'requires card'); card.appendChild(n); }
    const inp=el('input','input'); inp.placeholder='API key (masked)'; inp.type='password'; inp.setAttribute('aria-label', `Key for ${p.id}`);
    card.appendChild(inp);
    const btn=el('button','btn'); setText(btn,'Save key'); btn.addEventListener('click', async()=>{
      await api('/api/providers/key',{method:'POST', body: JSON.stringify({provider_id:p.id, api_key: inp.value})});
      loadProviders();
    }); card.appendChild(btn);
    grid.appendChild(card);
  });
  if(typeof EventSource!=='undefined'){
    const es=new EventSource('/api/events', {withCredentials:false});
    es.addEventListener('baddy_switch', e=>{ const d=JSON.parse(e.data); const log=document.getElementById('baddyLog'); if(log) setText(log, d.msg); });
  }
}
loadProviders();

// sources
async function loadSources(){
  const d=await api('/api/sources'); const box=document.getElementById('sourcesList'); if(!box) return; box.innerHTML='';
  const p=el('p'); setText(p, `Policy: ${d.policy||''} | Monetized: ${d.monetized}`); box.appendChild(p);
  (d.sources||[]).forEach(s=>{ const row=el('div'); setText(row, `${s.id}: ${s.enabled?'enabled':'disabled'}`); box.appendChild(row); });
}
loadSources();

// new video
document.getElementById('btnMake')?.addEventListener('click', async()=>{
  const voice=document.getElementById('voicePath').value.trim();
  const quality=document.getElementById('qualitySel').value;
  const privacy=document.getElementById('privacyMode').checked;
  const res=await api('/api/jobs',{method:'POST', body: JSON.stringify({voice, quality, privacy})});
  const box=document.getElementById('estimateBox'); if(box) setText(box, JSON.stringify(res,null,2));
});

// jobs
async function loadJobs(){
  const d=await api('/api/jobs'); const box=document.getElementById('jobsList'); if(!box) return; box.innerHTML='';
  (d.jobs||[]).forEach(j=>{ const row=el('div','card'); const t=el('div'); setText(t, `${j.id} — ${j.status} (${j.stage||''} ${j.progress||0})`); row.appendChild(t); const btn=el('button','btn'); setText(btn,'Cancel'); btn.addEventListener('click',()=>api(`/api/jobs/${j.id}/cancel`,{method:'POST'})); row.appendChild(btn); box.appendChild(row); });
}
setInterval(loadJobs,5000); loadJobs();

// projects
async function loadProjects(){
  const d=await api('/api/projects'); const box=document.getElementById('projectsList'); if(!box) return; box.innerHTML='';
  (d.projects||[]).forEach(p=>{ const card=el('div','card'); const h=el('h4'); setText(h, p.name||p.id); card.appendChild(h); const m=el('div'); setText(m, `duration ${p.duration||''}`); card.appendChild(m); box.appendChild(card); });
}
loadProjects();

// taste
async function loadTaste(){
  const d=await api('/api/taste'); const box=document.getElementById('tasteBox'); if(!box) return; box.innerHTML='';
  const f=el('div'); setText(f, `Frozen: ${d.frozen}`); box.appendChild(f);
  (d.items||[]).forEach(it=>{ const row=el('div'); setText(row, `${it.key}=${it.value} (${it.evidence_count} ev)`); box.appendChild(row); });
}
loadTaste();

// doctor
async function loadDoctor(){
  const d=await api('/api/doctor'); const box=document.getElementById('doctorBox'); if(!box) return; box.innerHTML='';
  const doc=d.doctor||d; const h=el('h3'); setText(h, `Readiness ${doc.readiness_score||doc.score||0}/100`); box.appendChild(h);
  (doc.checks||[]).forEach(c=>{ const row=el('div'); setText(row, `${c.check}: ${c.ok?'ok':'fail'} — ${c.fix_hint||c.details||''}`); box.appendChild(row); });
}
loadDoctor();

if('serviceWorker' in navigator){ navigator.serviceWorker.register('/static/sw.js').catch(()=>{}); }
