import {fundPrefix} from './fundScope.js';
const origin = 'http://localhost:8000'+fundPrefix;
export const projectBase = origin + '/api/v1/pitchdeck/projects';

export async function projectRequest(id='', path='', method='GET', payload) {
  const data = payload instanceof FormData;
  const url = projectBase + (id ? '/'+encodeURIComponent(id) : '') + path;
  const response = await fetch(url, {
    method,
    headers: data || !payload ? {} : {'Content-Type':'application/json'},
    body: data ? payload : JSON.stringify(payload),
  });
  const result = await response.json().catch(()=>null);
  if (!response.ok || !result) {
    throw new Error(typeof result?.detail==='string' ? result.detail : 'Ошибка обработки документов. Проверьте соединение и формат файлов.');
  }
  return result;
}

export function uploadDocuments(files, id='', model='qwen4', consent=false, searchProvider='') {
  const form=new FormData();
  for (const file of files) form.append('files',file);
  if(!id && searchProvider)form.append('search_provider',searchProvider);
  if(!id && model!=='qwen4'){
    form.append('analysis_model',model);
    if(consent) form.append('cloud_consent','yes');
  }
  return projectRequest(id,id?'/files':'','POST',form);
}

export const fileTypes='.pdf,.pptx,.docx,.xlsx';
export const limits='До 6 файлов в чате, 25 МБ каждый и 60 МБ вместе. До 100 страниц или блоков и 180 000 знаков.';
export const excelHint='Excel — до 10 открытых листов, 5 000 непустых ячеек на книгу, 1 000 строк и 100 столбцов на лист. Нужны сохранённые значения формул.';
