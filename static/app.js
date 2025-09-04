const form = document.getElementById('inviteForm');
const progressBox = document.getElementById('progressBox');
const bar = document.getElementById('bar');
const processedEl = document.getElementById('processed');
const totalEl = document.getElementById('total');
const successEl = document.getElementById('successful');
const failEl = document.getElementById('failed');
const logEl = document.getElementById('log');
let pollTimer = null;

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const fd = new FormData(form);
  const res = await fetch('/upload', { method: 'POST', body: fd });
  if(!res.ok){
    const data = await res.json().catch(()=>({error:'Upload failed'}));
    alert(data.error || 'Error');
    return;
  }
  const data = await res.json();
  progressBox.style.display = 'block';
  totalEl.textContent = data.count;
  bar.value = 0; bar.max = 100;
  logEl.textContent = '';
  if(pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(()=> pollStatus(data.job_id, data.count), 1200);
});

async function pollStatus(id, total){
  const res = await fetch(`/status/${id}`);
  if(!res.ok){ return; }
  const data = await res.json();
  processedEl.textContent = data.processed;
  successEl.textContent = data.successful;
  failEl.textContent = data.failed;
  const pct = total === 0 ? 0 : Math.round((data.processed/total)*100);
  bar.value = pct;
  let lines = data.results.map(r => `${r.status === 'invited' ? '✅' : (r.status==='failed'?'❌':'•')} ${r.email} - ${r.status}${r.message? ' ('+truncate(r.message,80)+')':''}`);
  logEl.textContent = lines.join('\n');
  if(data.done){
    clearInterval(pollTimer);
  }
}

function truncate(str, n){
  if(str.length <= n) return str;
  return str.slice(0, n-3)+'...';
}
