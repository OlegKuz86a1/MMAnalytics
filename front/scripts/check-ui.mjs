import { spawnSync } from 'node:child_process';
import { closeSync, existsSync, mkdtempSync, openSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { basename, dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const front = fileURLToPath(new URL('../', import.meta.url));
const skill = process.env.HALLMARK_DIR || join(homedir(), "Designer WHO DIED in ME", "Removing_AI's_footprint", 'skills', 'hallmark');
const lint = resolve(skill, 'scripts', 'sloplint.mjs');
const note = 'Статическая проверка без браузера. Шаблоны JavaScript проверены частично, без вычисления выражений.';

// sloplint skips .js. Keep markup in string literals and template fragments at its original line.
function markup(code, ast, bundled) {
  const html = code.replace(/[^\n]/g, ' ').split('');
  const tag = /<\/?[a-z][\w-]*\b/i;
  function keep(start, end) {
    for (let i = start; i < end; i++) html[i] = code[i];
  }
  function visit(node) {
    if (!node?.type) return;
    if (node.type === 'TemplateLiteral' && node.quasis.some(q => tag.test(q.value.raw))) {
      // Shared modules may still contain templates used only by the old entry point.
      if (node.quasis.some(q => tag.test(q.value.raw) && !bundled.includes(q.value.raw))) return;
      for (const q of node.quasis) {
        keep(q.start, q.end);
        // A computed attribute such as an image URL isn't an empty string.
        if (!q.tail && /=["']$/.test(q.value.raw)) html[q.end] = '{…}';
      }
    }
    if (node.type === 'Literal' && typeof node.value === 'string' && tag.test(node.value) && bundled.includes(node.raw)) {
      keep(node.start + 1, node.end - 1);
    }
    for (const child of Object.values(node)) Array.isArray(child) ? child.forEach(visit) : visit(child);
  }
  visit(ast);
  return html.join('').replace(/[ \t]+/g, ' ');
}

async function sources() {
  // Use Vite's actual dependency graph, without writing a build or starting the app.
  const { build, parseAst } = await import('vite');
  const { output } = await build({
    root: front, configFile: false, envFile: false, publicDir: false, logLevel: 'silent',
    css: { postcss: { plugins: [] } },
    build: { write: false, minify: false, target: 'esnext', rollupOptions: { input: join(front, 'workbench.html') } }
  });
  const seen = new Set(), files = new Map();
  function read(path, bundled) {
    if (seen.has(path)) return;
    seen.add(path);
    const file = relative(front, path).split(sep).join('/');
    if (!/^(?:workbench\.html|src\/.+\.(?:m?js|css)|\.\.\/prototype\/.+\.css)$/.test(file)) return;
    if (/(^|\/)(?:vendor|node_modules|data|docs|dist[^/]*|tmp|temp)\//.test(file)) return;
    const code = readFileSync(path, 'utf8');
    if (file.endsWith('.html')) {
      files.set(file, code);
    } else if (file.endsWith('.css')) {
      // Each local stylesheet is staged once, including styles shared with prototype/.
      const css = code.replace(/@import\s+(?:url\(\s*)?["']?([^"')\s;]+)[^;]*;/gi, (rule, ref) => {
        if (!/^(?:[a-z]+:|\/\/)/i.test(ref)) {
          read(ref.startsWith('/') ? resolve(front, '.' + ref) : resolve(dirname(path), ref));
        }
        return rule.replace(/[^\n]/g, ' ');
      });
      files.set(file, css);
    } else {
      const html = markup(code, parseAst(code), bundled);
      if (html.trim()) files.set(file, html);
    }
  }
  for (const chunk of output) {
    for (const [id, info] of Object.entries(chunk.modules || {})) read(id, info.code || '');
  }
  if (!files.has('workbench.html') || ![...files.keys()].some(f => f.endsWith('.js')) || ![...files.keys()].some(f => f.endsWith('.css'))) {
    throw Error('Не найдены шаблоны или стили рабочего пространства. Проверьте подключения в workbench.html.');
  }
  return files;
}

function check(files, dir) {
  const names = new Map();
  let links = '';
  for (const file of files.keys()) {
    const css = file.endsWith('.css');
    const name = basename(file) === 'tokens.css' ? 'tokens.css' : names.size + (css ? '.css' : '.html');
    names.set(name, file);
    if (css) links += '<link rel="stylesheet" href="' + name + '">';
  }
  for (const [name, file] of names) {
    writeFileSync(join(dir, name), files.get(file) + (name.endsWith('.html') ? '\n' + links : ''));
  }

  // Keep the full report even when it exceeds Node's default buffer for child processes.
  const output = join(dir, 'report.json'), errors = join(dir, 'errors.log');
  const out = openSync(output, 'w'), err = openSync(errors, 'w');
  let result;
  try {
    result = spawnSync(process.execPath, [lint, ...names.keys(), '--scope', 'app', '--json'], {
      cwd: dir, stdio: ['ignore', out, err]
    });
  } finally {
    closeSync(out);
    closeSync(err);
  }
  if (result.error) throw result.error;
  const stderr = readFileSync(errors, 'utf8').trim();
  if (![0, 1].includes(result.status) || stderr) {
    throw Error(stderr || 'sloplint завершился с кодом ' + (result.signal || result.status));
  }
  // A crash can return 1, the same status as a valid report containing FAIL or REFLEX.
  const raw = readFileSync(output, 'utf8');
  let report;
  try {
    report = JSON.parse(raw);
  } catch {
    throw Error('sloplint не вернул корректный отчёт JSON.');
  }
  const { summary, findings } = report || {};
  if (summary?.files !== files.size || !Array.isArray(findings) ||
      summary.fails !== findings.filter(f => f.grade === 'FAIL').length ||
      summary.reflex !== findings.filter(f => f.grade === 'REFLEX').length ||
      summary.warns !== findings.filter(f => f.grade === 'WARN').length ||
      Number(summary.fails + summary.reflex > 0) !== result.status) {
    throw Error('Неполный отчёт sloplint.');
  }
  for (const finding of findings) {
    if (!names.has(finding.file)) throw Error('Неизвестный файл в отчёте sloplint: ' + finding.file);
    finding.file = names.get(finding.file);
  }
  return { note, summary, sources: [...files.keys()], findings };
}

function print(report) {
  const { summary, sources, findings } = report;
  console.log(note);
  console.log('Hallmark · файлов ' + summary.files + ' · FAIL ' + summary.fails +
    ' · REFLEX ' + summary.reflex + ' · WARN ' + summary.warns);
  console.log('FAIL требует исправления. Для REFLEX можно обосновать исключение. WARN требует ручной проверки.');
  for (const file of sources.sort()) {
    const rows = findings.filter(f => f.file === file);
    if (!rows.length) continue;
    const counts = [...new Set(rows.map(f => f.grade))].map(grade =>
      grade + ' ' + rows.filter(f => f.grade === grade).length);
    console.log(file + '  ' + counts.join(' · '));
  }
  console.log('Все замечания со строками и рекомендациями доступны через npm run --silent check:ui -- --json');
}

try {
  if (!existsSync(lint)) throw Error('Нет ' + lint + '. Укажите в HALLMARK_DIR путь к каталогу skills/hallmark.');
  const files = await sources();
  const dir = mkdtempSync(join(tmpdir(), 'mma-ui-'));
  try {
    const report = check(files, dir);
    if (process.argv.includes('--json')) console.log(JSON.stringify(report, null, 2));
    else print(report);
    process.exitCode = report.summary.fails || report.summary.reflex ? 1 : 0;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
} catch (error) {
  console.error('Ошибка проверки Hallmark. ' + error.message);
  process.exitCode = 2;
}
