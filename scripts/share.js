const params = new URLSearchParams(location.hash.slice(1));
function restore(key, id, label=false) {
  const select = $(id);
  if (select.disabled || !params.has(key)) return;
  const option = Array.from(select.options).find(o =>
    (label ? o.textContent : o.value) === params.get(key));
  if (!option) return;
  select.value = option.value;
  S[key] = typeof S[key] === 'number' ? Number(option.value) : option.value;
}
fillProv();
restore('prov', '#f-prov');
fillCity();
restore('city', '#f-city', true);
restore('tier', '#f-tier');
restore('basis', '#f-basis');
restore('range', '#f-range');
const flags = {priv:'#f-priv', finance:'#f-fin', checked:'#f-check', ppn:'#f-ppn'};
for (const [key, id] of Object.entries(flags)) {
  if (params.has(key)) S[key] = $(id).checked = params.get(key) === '1';
}
S.kw = $('#f-kw').value = (params.get('kw') || '').slice(0, 200);
if(params.get('tab')==='p7'){
  publicMode=params.get('mode')==='totals'?'totals':'items';
  queryBox.value=(params.get('search')||'').slice(0,200);
  historyBox.checked=params.get('history')==='1';
  switchPublic(publicMode);
  publicKind.value=params.get('kind')||'';
}
renderAll();
const active = Array.from(document.querySelectorAll('#tabs button')).find(b=>b.dataset.p===params.get('tab'));
if (active) active.click();
const shareButton = $('#btnUpdate');
shareButton.disabled = false;
shareButton.onclick = async () => {
  const tab = $('#tabs button.on').dataset.p;
  const q = new URLSearchParams({tab,tier:S.tier,basis:S.basis,range:S.range});
  for (const key of Object.keys(flags)) q.set(key, Number(S[key]));
  if (S.prov) q.set('prov', S.prov);
  if (S.city !== '') q.set('city', D.city[Number(S.city)]);
  if (tab === 'p4' && S.kw) q.set('kw', S.kw);
  if(tab==='p7'){
    q.set('mode',publicMode);
    if(queryBox.value) q.set('search',queryBox.value);
    if(historyBox.checked) q.set('history','1');
    if(publicKind.value) q.set('kind',publicKind.value);
  }
  const url = location.href.split('#')[0] + '#' + q;
  history.replaceState(null, '', url);
  try {
    await navigator.clipboard.writeText(url);
    shareButton.textContent = '链接已复制';
    setTimeout(()=>shareButton.textContent='复制查询链接',1800);
  } catch { window.prompt('复制查询链接', url); }
};
