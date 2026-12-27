// A fund is fixed for the lifetime of a page. New tabs and downloads carry their own scope.
export function fundId(query){
  const values=new URLSearchParams(query).getAll('fund');
  if(!values.length)return '';
  return values.length===1 && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(values[0])?values[0]:null;
}
export const selectedFund=globalThis.document?.documentElement?.dataset?.portal?'':fundId(globalThis.location?.search);
export const fundPrefix=selectedFund===''?'':'/funds/'+(selectedFund||'invalid');
export function fundURL(id,page='room'){
  return (id?'/?fund='+encodeURIComponent(id):'/')+'#'+page;
}

let directory=null;
export const currentTitle=()=>directory?.funds.find(f=>f.id===selectedFund)?.title||'';
export const managesFunds=()=>!!directory?.admin;

export async function organization(path='',body,method='GET'){
  const url='http://localhost:8000'+'/api/v1/organization'+path;
  const r=await fetch(url,{method,cache:'no-store',headers:body?{'Content-Type':'application/json'}:{},
    body:body?JSON.stringify(body):undefined});
  if(r.status===404 && !path && !body && selectedFund==='')return null;
  const data=await r.json().catch(()=>null);
  if(!r.ok||!data)throw Error(typeof data?.detail==='string'?data.detail:'Проверьте доступ и заполнение полей.');
  if(method==='GET' && (!path||path.startsWith('?')))directory=data;
  return data;
}
