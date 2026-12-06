// 彈窗掃描（共用腳本）：任何 repo 內 JS／Python／PowerShell／VBScript 起子行程時，原始碼上看得出沒有隱藏視窗的就紅。
// 採用狀態：repo 有 .agents/popup-allowlist.json（沒有例外寫 {}）才算已採用，違規是 error；沒有該檔只是帶筆數的 WARN。
// 其他規則（原 policy 內文）：排程只准隱藏啟動、不等待的 run-hidden-bg.vbs 在 status 只顯示「結果未知」；detached: true 一律違規，背景執行非 Node 程式用 lib/spawn-background.mjs；gh config get telemetry 必須是 disabled。
// 規則的家：policy.md §本機排程與彈窗（對所有 repo 都適用）（排程總表與登記在 YC-studio-services repo，這裡只掃程式碼）。
//
// 這是靜態「絆線」，不是保證。它保證的：本 repo 追蹤的檔案裡，凡是它認得的起行程寫法，選項必須在呼叫本身（或同檔 const 物件）
// 明寫隱藏旗標；要例外必須在呼叫正上一行寫 popup-ok: 理由，並登記在 popup-allowlist.json（筆數要吻合，過期會紅）。
// 它「做不到」、所以不保證的（誠實列出）：
//   1. 看不見執行期才組出來的選項（參數傳進來的 opts、函式回傳的物件）；遇到 ...spread／變數就要求同檔能解析到含旗標的 const 物件，解析不到一律紅。
//   2. 看不見別的模組裡包好的 spawn 包裝函式（本檔只認 child_process／subprocess／os 的直接呼叫與其 import 別名）。
//   3. 看不見 eval／動態組字串的命令、cmd.exe 或 shell 腳本內部起的程式。
//   4. PowerShell 直接呼叫 exe（& node …）不掃：它繼承父行程的主控台，隱藏與否取決於 ps1 是怎麼被啟動的，那是排程層（YC-studio-services
//      status 的「會彈窗」判定與啟動器）的事。這裡只掃 Start-Process／Start-Job／Process::Start／ProcessStartInfo。
//   5. .cmd／.bat 不解析，只要求逐一列在 popup-allowlist.json 的 scripts（新增就紅，逼人看一眼）。
//   6. 測試（tests/、*.test.*、fixtures/）是人手動跑的，不掃。
//   7. JS 的 regex 字面值判斷是啟發式；極端寫法可能讓括號配對錯位（錯位時偏向多報而非漏報，但不保證）。
// 所以本機 check／health 的強制只在上述範圍成立；其餘靠排程層的啟動器檢查與實測。
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

// 本檔會單獨鏡像到各專案 .governance/（mirror-files.json），不能 import 鏡像外的檔（agent-scripts#265）：入口判斷照 is-main.mjs 內嵌一份。
function isMain(metaUrl, argv1 = process.argv[1]) {
  if (!argv1) return false;
  const real = (p) => { try { return realpathSync.native(p); } catch { return p; } };
  return real(argv1).toLowerCase() === real(fileURLToPath(metaUrl)).toLowerCase();
}

const OK_MARK = 'popup-ok:';

// ---------- 共用小工具 ----------
const blank = (s) => s.replace(/[^\n]/g, ' ');
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const lineOf = (text, idx) => text.slice(0, idx).split('\n').length;
/** text[open] 是 ( [ { 其中之一；回傳對應的收尾位置（text 必須是已遮掉字串與註解的版本）。找不到回 text.length。 */
function matchClose(text, open) {
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    const c = text[i];
    if (c === '(' || c === '[' || c === '{') depth++;
    else if ((c === ')' || c === ']' || c === '}') && --depth === 0) return i;
  }
  return text.length;
}
/** 頂層逗號切引數（text 已遮字串與註解）。 */
function splitArgs(text) {
  const out = []; let depth = 0; let cur = '';
  for (const c of text) {
    if ('([{'.includes(c)) depth++; else if (')]}'.includes(c)) depth--;
    if (c === ',' && depth === 0) { out.push(cur); cur = ''; } else cur += c;
  }
  if (cur.trim()) out.push(cur);
  return out;
}
/** popup-ok 標記必須在呼叫所在行的「正上一行」，且是註解、帶非空理由。 */
function markAbove(raw, line, prefix) {
  const prev = raw.split('\n')[line - 2];
  return prev !== undefined && new RegExp(`^\\s*(?:${prefix})\\s*${esc(OK_MARK)}\\s*\\S`).test(prev);
}
/** 把「違規呼叫」包成命中；有合格標記（正上一行、該行恰好一個呼叫）就標 marked，否則算未標記。 */
function finish(raw, prefix, sites, violations) {
  const perLine = new Map();
  for (const s of sites) perLine.set(s.line, (perLine.get(s.line) || 0) + 1);
  const hits = []; const usedMarkerLines = new Set();
  for (const v of violations) {
    const marked = markAbove(raw, v.line, prefix) && perLine.get(v.line) === 1;
    if (marked) usedMarkerLines.add(v.line - 1);
    hits.push({ line: v.line, what: v.what, marked });
  }
  // 孤兒標記：寫了 popup-ok 卻沒有貼在恰好一個違規呼叫的正上方
  const markerRe = new RegExp(`^\\s*(?:${prefix})\\s*${esc(OK_MARK)}`);
  raw.split('\n').forEach((l, i) => { if (markerRe.test(l) && !usedMarkerLines.has(i + 1)) hits.push({ line: i + 1, what: `${OK_MARK} 標記沒有貼在恰好一個會彈窗的呼叫的正上一行（或沒寫理由、或那一行有多個呼叫）`, marked: false }); });
  return hits.sort((a, b) => a.line - b.line);
}

// ---------- JavaScript ----------
/** 遮掉註解與（預設）字串內容，長度與換行不變；keepStrings 時保留字串內容。regex 字面值用啟發式跳過。 */
export function maskJs(text, keepStrings = false) { return maskJsFrom(text, 0, keepStrings, false).out; }
/** 從 start 開始遮罩；stopAtBrace（樣板字串 ${ } 內）時遇到對應的 } 就停，回傳 { out, i }（i 指向那個 }）。 */
function maskJsFrom(text, start, keepStrings, stopAtBrace) {
  let out = ''; let i = start; const n = text.length; let depth = 0;
  const prevTok = () => {
    let k = out.length - 1; while (k >= 0 && /\s/.test(out[k])) k--;
    if (k < 0) return '';
    if (/\w/.test(out[k])) { let s = k; while (s > 0 && /\w/.test(out[s - 1])) s--; return out.slice(s, k + 1); }
    return out[k];
  };
  while (i < n) {
    const c = text[i]; const d = text[i + 1];
    if (stopAtBrace) {
      if (c === '{') depth++;
      else if (c === '}') { if (depth === 0) return { out, i }; depth--; }
    }
    if (c === '/' && d === '/') { let j = text.indexOf('\n', i); if (j < 0) j = n; out += blank(text.slice(i, j)); i = j; continue; }
    if (c === '/' && d === '*') { let j = text.indexOf('*/', i + 2); j = j < 0 ? n : j + 2; out += blank(text.slice(i, j)); i = j; continue; }
    if (c === '`') {
      // 樣板字串：文字部分遮掉，${ } 裡面是程式碼，要照常遮罩（裡面的 spawn 也要掃得到）
      out += c; let j = i + 1;
      while (j < n && text[j] !== '`') {
        if (text[j] === '\\') { out += keepStrings ? text.slice(j, j + 2) : '  '; j += 2; continue; }
        if (text[j] === '$' && text[j + 1] === '{') {
          const sub = maskJsFrom(text, j + 2, keepStrings, true);
          out += '${' + sub.out + (sub.i < n ? '}' : ''); j = sub.i + 1; continue;
        }
        out += keepStrings || text[j] === '\n' ? text[j] : ' '; j++;
      }
      out += j < n ? '`' : ''; i = j + 1; continue;
    }
    if (c === '"' || c === "'") {
      let j = i + 1;
      while (j < n && text[j] !== c) { if (text[j] === '\\') j++; j++; }
      const body = text.slice(i + 1, j);
      out += c + (keepStrings ? body : blank(body)) + (j < n ? c : ''); i = j + 1; continue;
    }
    if (c === '/') {
      const p = prevTok();
      if (p === '' || /^[(,=:[!&|?{};+\-*%<>~^]$/.test(p) || /^(?:return|typeof|case|in|of|delete|void|throw|new|else|do)$/.test(p)) {
        let j = i + 1; let cls = false;
        while (j < n && text[j] !== '\n') {
          if (text[j] === '\\') { j += 2; continue; }
          if (text[j] === '[') cls = true; else if (text[j] === ']') cls = false; else if (text[j] === '/' && !cls) break;
          j++;
        }
        if (j < n && text[j] === '/') {
          let e = j + 1; while (e < n && /[a-z]/i.test(text[e])) e++;
          out += '/' + blank(text.slice(i + 1, j)) + text.slice(j, e); i = e; continue;
        }
      }
    }
    out += c; i++;
  }
  return { out, i };
}

const JS_FN = ['spawn', 'spawnSync', 'execFile', 'execFileSync', 'exec', 'execSync', 'fork'];
const CP = String.raw`['"](?:node:)?child_process['"]`;
function jsNames(src) {
  const ns = new Set(); const fn = new Map();
  const specs = (list, sep) => { for (const part of list.split(',')) { const [a, b] = part.trim().split(sep).map((x) => x.trim()); if (a && JS_FN.includes(a)) fn.set(b || a, a); } };
  for (const m of src.matchAll(new RegExp(String.raw`import\s*\*\s*as\s+([\w$]+)\s*from\s*${CP}`, 'g'))) ns.add(m[1]);
  for (const m of src.matchAll(new RegExp(String.raw`import\s+([\w$]+)\s*from\s*${CP}`, 'g'))) ns.add(m[1]);
  for (const m of src.matchAll(new RegExp(String.raw`(?:const|let|var)\s+([\w$]+)\s*=\s*(?:await\s+)?(?:require|import)\(\s*${CP}\s*\)`, 'g'))) ns.add(m[1]);
  for (const m of src.matchAll(new RegExp(String.raw`import\s*\{([^}]*)\}\s*from\s*${CP}`, 'g'))) specs(m[1], /\s+as\s+/);
  for (const m of src.matchAll(new RegExp(String.raw`(?:const|let|var)\s*\{([^}]*)\}\s*=\s*(?:await\s+)?(?:require|import)\(\s*${CP}\s*\)`, 'g'))) specs(m[1], ':');
  for (const m of src.matchAll(/(?:const|let|var)\s*\{([^}]*)\}\s*=\s*([\w$]+)\s*[;\n]/g)) if (ns.has(m[2])) specs(m[1], ':');
  for (const m of src.matchAll(/(?:const|let|var)\s+([\w$]+)\s*=\s*([\w$]+)\.([\w$]+)\s*[;\n]/g)) if (ns.has(m[2]) && JS_FN.includes(m[3])) fn.set(m[1], m[3]);
  for (const m of src.matchAll(/(?:const|let|var)\s+([\w$]+)\s*=\s*(?:[\w$]+\.)?promisify\(\s*(?:([\w$]+)\.)?([\w$]+)\s*\)/g)) {
    if (m[2] ? ns.has(m[2]) && JS_FN.includes(m[3]) : fn.has(m[3])) fn.set(m[1], m[2] ? m[3] : fn.get(m[3]));
  }
  for (const m of src.matchAll(new RegExp(String.raw`(?:const|let|var)\s+([\w$]+)\s*=\s*(?:[\w$]+\.)?promisify\(\s*require\(\s*${CP}\s*\)\s*\.\s*([\w$]+)\s*\)`, 'g'))) if (JS_FN.includes(m[2])) fn.set(m[1], m[2]);
  return { ns, fn };
}
function resolveObj(code, name) {
  const m = new RegExp(String.raw`(?:const|let|var)\s+${esc(name)}\s*=\s*(?:Object\.freeze\(\s*)?\{`).exec(code);
  if (!m) return null;
  const open = m.index + m[0].length - 1;
  return code.slice(open + 1, matchClose(code, open));
}
function objHides(body, code, seen) {
  // 旗標必須是物件「頂層」的屬性、值恰好是字面值 true：{ env: { windowsHide: true } }（巢狀）與 { windowsHide: true && !x }（表達式）都不算。
  const parts = splitArgs(body).map((p) => p.trim()).filter(Boolean);
  const flag = parts.map((p) => /^windowsHide\s*:\s*([\s\S]*)$/.exec(p)).filter(Boolean).map((m) => m[1].trim());
  if (flag.includes('false') || flag.some((v) => v !== 'true')) return false;
  if (flag.includes('true')) return true;
  for (const p of parts) {
    const sp = /^\.\.\.\s*([A-Za-z_$][\w$]*)$/.exec(p);
    if (!sp) continue;
    if (seen.has(sp[1])) continue;
    seen.add(sp[1]);
    const b = resolveObj(code, sp[1]);
    if (b != null && objHides(b, code, seen)) return true;
  }
  return false;
}
// detached: true（含 detached: process.platform === 'win32' 這種在 Windows 上等於 true 的寫法）：Windows 的 DETACHED_PROCESS 讓子行程沒有主控台，
// 它啟動的 gh 等主控台程式（gh → tzutil）會自己開出 Windows Terminal 視窗，windowsHide 管不到。所以即使有 windowsHide: true 也是違規，
// 除非被分離的是我們自己稽核過的 Node 程式（呼叫第一個參數是 process.execPath 或 'node'）且該檔登記在 allowlist 的 detachedNode。
function objDetached(body, code, seen) {
  const parts = splitArgs(body).map((p) => p.trim()).filter(Boolean);
  if (parts.some((p) => /^detached\s*:\s*true$/.test(p))) return true;
  for (const p of parts) {
    const sp = /^\.\.\.\s*([A-Za-z_$][\w$]*)$/.exec(p);
    if (!sp || seen.has(sp[1])) continue;
    seen.add(sp[1]);
    const b = resolveObj(code, sp[1]);
    if (b != null && objDetached(b, code, seen)) return true;
  }
  return false;
}
export function scanJs(file, raw) {
  if (!/child_process/.test(raw)) return [];
  let code = maskJs(raw); const src = maskJs(raw, true);
  // windowsHide: process.platform === 'win32'：在 Windows（唯一會彈窗的平台）上就是 true，視同字面值 true；其他運算式（&& !x、!== 等）照舊不認。
  for (const m of src.matchAll(/(?:process\.platform|(?:os\.)?platform\(\))\s*===?\s*(['"])win32\1/g)) code = code.slice(0, m.index) + 'true' + ' '.repeat(m[0].length - 4) + code.slice(m.index + m[0].length);
  const { ns, fn } = jsNames(src);
  const sites = new Map(); // open paren index → name shown
  const add = (m, name, openOffset) => { const open = m.index + m[0].length - 1 + (openOffset || 0); if (!/function\s+$/.test(code.slice(Math.max(0, m.index - 12), m.index))) sites.set(open, name); };
  for (const local of fn.keys()) for (const m of code.matchAll(new RegExp(String.raw`(?<![\w$.])${esc(local)}\s*\(`, 'g'))) add(m, `${local}(${fn.get(local) === local ? '' : ` → ${fn.get(local)}`}`.replace(/\($/, '(') );
  for (const n of ns) for (const m of code.matchAll(new RegExp(String.raw`(?<![\w$.])${esc(n)}\s*\.\s*(${JS_FN.join('|')})\s*\(`, 'g'))) add(m, `${n}.${m[1]}(`);
  for (const m of src.matchAll(new RegExp(String.raw`require\(\s*${CP}\s*\)\s*\.\s*(${JS_FN.join('|')})\s*\(`, 'g'))) add(m, `require(child_process).${m[1]}(`);
  // 內嵌呼叫 promisify(execFile)(…)／util.promisify(cp.execFile)(…)／promisify(require('child_process').execFile)(…)：實際執行的是第二組括號
  for (const m of code.matchAll(/(?<![\w$])(?:[\w$]+\s*\.\s*)?promisify\s*\(/g)) {
    const o = m.index + m[0].length - 1; const c = matchClose(code, o);
    const target = src.slice(o + 1, c).trim();
    const t = /^(?:([\w$]+)\s*\.\s*|require\(\s*['"](?:node:)?child_process['"]\s*\)\s*\.\s*)?([\w$]+)$/.exec(target);
    if (!t) continue;
    const okFn = t[1] ? ns.has(t[1]) && JS_FN.includes(t[2]) : (/^require\(/.test(target) ? JS_FN.includes(t[2]) : fn.has(t[2]));
    const after = /^\s*\(/.exec(code.slice(c + 1));
    if (okFn && after) sites.set(c + after[0].length, `promisify(${target})(`);
  }
  const siteList = [...sites.entries()].map(([open, name]) => ({ open, name, line: lineOf(raw, open) }));
  const violations = []; const detachedHits = [];
  for (const s of siteList) {
    const args = splitArgs(code.slice(s.open + 1, matchClose(code, s.open))).map((a) => a.trim()).filter(Boolean);
    const first = (splitArgs(src.slice(s.open + 1, matchClose(code, s.open))).map((a) => a.trim()).filter(Boolean)[0]) || '';
    const bodiesAll = args.flatMap((a) => {
      if (a.startsWith('{')) return [a.slice(1, a.lastIndexOf('}'))];
      if (/^[A-Za-z_$][\w$]*$/.test(a)) { const b = resolveObj(code, a); return b != null ? [b] : []; }
      return [];
    });
    if (bodiesAll.some((b) => objDetached(b, code, new Set()))) detachedHits.push({ line: s.line, what: `${s.name} detached: true（Windows 上被分離的行程沒有主控台，它啟動的 gh 等程式會彈視窗；改用 lib/spawn-background.mjs，或分離的是已稽核的 Node 程式並登記 allowlist 的 detachedNode）`, marked: false, detached: true, nodeTarget: /^(?:process\.execPath|['"]node(?:\.exe)?['"])$/.test(first) });
    const bodies = args.flatMap((a) => {
      if (a.startsWith('{')) return [a.slice(1, a.lastIndexOf('}'))];
      if (/^[A-Za-z_$][\w$]*$/.test(a)) { const b = resolveObj(code, a); return b != null ? [b] : []; }
      return [];
    });
    if (bodies.some((b) => objHides(b, code, new Set()))) continue;
    const why = bodies.some((b) => /windowsHide\s*:\s*false/.test(b)) ? '設了 windowsHide: false' : '呼叫的選項裡沒有 windowsHide: true（...spread、參數傳入或別的模組組好的選項無法驗證：請把含 windowsHide: true 的 const 物件放在同一檔）';
    violations.push({ line: s.line, what: `${s.name} ${why}` });
  }
  return [...finish(raw, '//|/\\*|\\*', siteList, violations), ...detachedHits].sort((a, b) => a.line - b.line).map((h) => ({ file, ...h }));
}

// ---------- Python ----------
export function maskPy(text, keepStrings = false) {
  let out = ''; let i = 0; const n = text.length;
  while (i < n) {
    const c = text[i];
    if (c === '#') { let j = text.indexOf('\n', i); if (j < 0) j = n; out += blank(text.slice(i, j)); i = j; continue; }
    if (c === '"' || c === "'") {
      const triple = text.startsWith(c.repeat(3), i);
      const q = triple ? c.repeat(3) : c; let j = i + q.length;
      while (j < n && !text.startsWith(q, j)) { if (text[j] === '\\') j++; else if (!triple && text[j] === '\n') break; j++; }
      const body = text.slice(i + q.length, j);
      out += q + (keepStrings ? body : blank(body)) + (text.startsWith(q, j) ? q : ''); i = j + q.length; continue;
    }
    out += c; i++;
  }
  return out;
}
const PY_HIDE = /CREATE_NO_WINDOW|0x0*8000000\b|\b134217728\b/i;
const PY_RUNNERS = new Set(['run', 'Popen', 'call', 'check_output', 'check_call', 'create_subprocess_exec', 'create_subprocess_shell']);
/** 同檔的賦值右側（src＝保留字串的版本）；支援 A, B = x, y 的元組寫法。 */
function pyAssign(src, name) {
  const m = new RegExp(String.raw`^[ \t]*((?:[A-Za-z_]\w*\s*,\s*)*)(${esc(name)})((?:\s*,\s*[A-Za-z_]\w*)*)\s*=(?!=)\s*`, 'm').exec(src);
  if (!m) return null;
  let i = m.index + m[0].length; let depth = 0; let out = '';
  for (; i < src.length; i++) { const c = src[i]; if ('([{'.includes(c)) depth++; else if (')]}'.includes(c)) depth--; if (c === '\n' && depth <= 0) break; out += c; }
  const before = m[1] ? m[1].split(',').filter((x) => x.trim()).length : 0;
  if (before || m[3]) { const parts = splitArgs(out); return parts[before] ?? out; }
  return out;
}
function pyHides(expr, src, depth = 0) {
  if (/CREATE_NEW_CONSOLE|0x0*10(?![0-9a-f])|(?<![\w.])16(?![\w.])/i.test(expr)) return false; // 同時要求新主控台視窗＝會彈窗
  if (PY_HIDE.test(expr)) return true;
  if (depth >= 3) return false;
  for (const id of expr.matchAll(/(?<![\w.])([A-Za-z_]\w*)(?![\w(])/g)) {
    const v = pyAssign(src, id[1]);
    if (v != null && pyHides(v, src, depth + 1)) return true;
  }
  return false;
}
/** 依 code（已遮罩）切引數，但回傳 src（保留字串）上對應的片段。 */
function splitArgsPair(codeBody, srcBody) {
  const out = []; let depth = 0; let start = 0;
  for (let i = 0; i <= codeBody.length; i++) {
    const c = codeBody[i];
    if (c !== undefined && '([{'.includes(c)) depth++; else if (c !== undefined && ')]}'.includes(c)) depth--;
    if ((c === ',' && depth === 0) || i === codeBody.length) { if (codeBody.slice(start, i).trim()) out.push({ code: codeBody.slice(start, i), src: srcBody.slice(start, i) }); start = i + 1; }
  }
  return out;
}
export function scanPy(file, raw) {
  const code = maskPy(raw); const src = maskPy(raw, true);
  const ns = new Map(); const fn = new Map(); let star = null;
  for (const m of src.matchAll(/^[ \t]*import[ \t]+([^\n]+)$/gm)) {
    for (const part of m[1].split(',')) {
      const p = /^\s*([\w.]+)(?:\s+as\s+(\w+))?\s*$/.exec(part); if (!p) continue;
      if (p[2] && (p[1] === 'subprocess' || p[1] === 'os' || p[1] === 'asyncio')) ns.set(p[2], p[1]);
      else if (!p[2] && (p[1] === 'subprocess' || p[1] === 'os' || p[1] === 'asyncio' || p[1].startsWith('os.'))) ns.set(p[1].split('.')[0], p[1].split('.')[0]);
    }
  }
  for (const m of src.matchAll(/^[ \t]*from[ \t]+(subprocess|os|asyncio)[ \t]+import[ \t]+(\([^)]*\)|[^\n]*)/gm)) {
    for (const part of m[2].replace(/[()]/g, '').split(',')) {
      const p = /^\s*(\*|\w+)(?:\s+as\s+(\w+))?\s*$/.exec(part); if (!p) continue;
      if (p[1] === '*') star = lineOf(raw, m.index); else fn.set(p[2] || p[1], `${m[1]}.${p[1]}`);
    }
  }
  const sites = new Map();
  const add = (m, qual) => { const open = m.index + m[0].length - 1; if (!/\bdef\s+$/.test(code.slice(Math.max(0, m.index - 6), m.index))) sites.set(open, qual); };
  for (const [local, qual] of fn) for (const m of code.matchAll(new RegExp(String.raw`(?<![\w.])${esc(local)}\s*\(`, 'g'))) add(m, qual);
  for (const [local, mod] of ns) for (const m of code.matchAll(new RegExp(String.raw`(?<![\w.])${esc(local)}\s*\.\s*(\w+)\s*\(`, 'g'))) add(m, `${mod}.${m[1]}`);
  const siteList = [...sites.entries()].filter(([, q]) => /^(?:subprocess\.(?:run|Popen|call|check_output|check_call|getoutput|getstatusoutput)|os\.(?:system|popen|spawn\w*)|asyncio\.create_subprocess_(?:exec|shell))$/.test(q)).map(([open, qual]) => ({ open, qual, line: lineOf(raw, open) }));
  const violations = [];
  if (star) violations.push({ line: star, what: 'from subprocess/os import * 無法判定哪些是起行程的呼叫' });
  for (const s of siteList) {
    const name = s.qual.split('.')[1];
    if (!PY_RUNNERS.has(name)) { violations.push({ line: s.line, what: `${s.qual}() 沒有辦法隱藏視窗（改用 subprocess.run 並加 creationflags=subprocess.CREATE_NO_WINDOW）` }); continue; }
    const close = matchClose(code, s.open);
    const args = splitArgsPair(code.slice(s.open + 1, close), src.slice(s.open + 1, close));
    let hidden = false;
    for (const a of args) {
      const kw = /^\s*creationflags\s*=\s*/.exec(a.code);
      if (kw) { hidden = pyHides(a.src.slice(kw[0].length), src); break; }
      const sp = /^\s*\*\*\s*([A-Za-z_]\w*)\s*$/.exec(a.code);
      if (sp) { const v = pyAssign(src, sp[1]); if (v != null && /creationflags/.test(v) && pyHides(v.slice(v.indexOf('creationflags')), src)) { hidden = true; break; } }
    }
    if (!hidden) violations.push({ line: s.line, what: `${s.qual}() 的 creationflags 沒有明寫 CREATE_NO_WINDOW（或 0x08000000）；**kwargs 必須在同檔解析到含它的字典` });
  }
  return finish(raw, '#', siteList, violations).map((h) => ({ file, ...h }));
}

// ---------- PowerShell ----------
export function maskPs(text, keepStrings = false) {
  let out = ''; let i = 0; const n = text.length;
  while (i < n) {
    const c = text[i];
    if (c === '<' && text[i + 1] === '#') { let j = text.indexOf('#>', i + 2); j = j < 0 ? n : j + 2; out += blank(text.slice(i, j)); i = j; continue; }
    if (c === '#' && (i === 0 || /[\s;({]/.test(text[i - 1]))) { let j = text.indexOf('\n', i); if (j < 0) j = n; out += blank(text.slice(i, j)); i = j; continue; }
    if (c === '@' && (text[i + 1] === "'" || text[i + 1] === '"') && /^[ \t]*\r?\n/.test(text.slice(i + 2))) {
      const q = text[i + 1]; let j = text.indexOf(`\n${q}@`, i + 2); j = j < 0 ? n : j + 3;
      out += keepStrings ? text.slice(i, j) : `@${q}${blank(text.slice(i + 2, j))}`; i = j; continue;
    }
    if (c === '"' || c === "'") {
      let j = i + 1;
      while (j < n) { if (c === '"' && text[j] === '`') { j += 2; continue; } if (text[j] === c) { if (text[j + 1] === c) { j += 2; continue; } break; } j++; }
      const body = text.slice(i + 1, j);
      out += c + (keepStrings ? body : blank(body)) + (j < n ? c : ''); i = j + 1; continue;
    }
    out += c; i++;
  }
  return out;
}
export function scanPs(file, raw) {
  const code = maskPs(raw); const src = maskPs(raw, true);
  const lines = src.split('\n'); const codeLines = code.split('\n');
  const sites = []; const violations = [];
  const stmtAt = (arr, i) => { let s = arr[i]; let k = i; while (/`\s*\r?$/.test(arr[k]) && k + 1 < arr.length) { k++; s += `\n${arr[k]}`; } return s; };
  // Start-Process 與它的別名 saps／start（只在命令位置：行首或 ; | ( { & 之後，且後面接引數、不是 start = 賦值）
  const procStarts = (str, cont) => {
    const out = [];
    for (const m of str.matchAll(/\bStart-Process\b|(?<![\w$.@-])(?:saps|start)(?![\w.:-])/gi)) {
      if (/^start-process/i.test(m[0])) { out.push(m.index); continue; }
      const before = str.slice(0, m.index).replace(/[ \t]+$/, ''); const after = str.slice(m.index + m[0].length);
      if (((before === '' && !cont) || /[;|({&]$/.test(before)) && /^[ \t]+\S/.test(after) && !/^\s*=/.test(after)) out.push(m.index);
    }
    return out;
  };
  codeLines.forEach((l, i) => {
    const cont = i > 0 && /`\s*\r?$/.test(codeLines[i - 1]);
    if (procStarts(l, cont).length) {
      // 同一行（或同一個接續語句）可能有好幾個：每一個只看自己到下一個之前的那一段。
      const stmt = stmtAt(codeLines, i); const stmtSrc = stmtAt(lines, i);
      const all = procStarts(stmt, cont);
      for (const ix of all.filter((x) => x < l.length)) {
        sites.push({ line: i + 1 });
        const nx = all.find((x) => x > ix);
        const end = nx === undefined ? stmt.length : nx;
        const seg = stmt.slice(ix, end); const segSrc = stmtSrc.slice(ix, end);
        const ws = /-WindowStyle(?:\s*:\s*|\s+)['"]?/i.exec(seg);
        let ok = (!!ws && /^Hidden(?![\w:])/i.test(segSrc.slice(ws.index + ws[0].length))) || /-NoNewWindow\b(?!\s*:\s*(?:\$false|0))/i.test(seg);
        const splat = /@([A-Za-z_]\w*)/.exec(seg);
        if (!ok && splat) { const m = new RegExp(String.raw`\$${esc(splat[1])}\s*=\s*@\{([\s\S]*?)\n\s*\}`, 'i').exec(src); ok = !!m && /WindowStyle\s*=\s*['"]?Hidden(?![\w:])/i.test(m[1]); }
        if (!ok) violations.push({ line: i + 1, what: 'Start-Process（含別名 saps／start）沒有 -WindowStyle Hidden（splat 要在同檔解析到 WindowStyle = Hidden；Hidden:$false 不算）' });
      }
    }
    if (/\bcmd(?:\.exe)?['"]?\s+\/[ck]\s+['"]?start\b(?!\s+\/b\b)/i.test(lines[i])) { sites.push({ line: i + 1 }); violations.push({ line: i + 1, what: 'cmd /c start 會開新的主控台視窗（只有 start /b 不開）' }); }
    if (/\bStart-(?:Thread)?Job\b/i.test(l)) { sites.push({ line: i + 1 }); violations.push({ line: i + 1, what: 'Start-Job 會另起 powershell 子行程，無法在此驗證是否隱藏（要用就在上一行寫 popup-ok: 理由）' }); }
    const pst = /\[(?:System\.)?Diagnostics\.Process\]::Start\s*\(\s*(\$[A-Za-z_]\w*)?/i.exec(l);
    // Process::Start($psi)：$psi 在同檔設了 CreateNoWindow = $true 就算隱藏；沒有變數（直接給檔名）或沒設旗標就是違規
    if (pst) { sites.push({ line: i + 1 }); if (!(pst[1] && new RegExp(String.raw`${esc(pst[1])}\.CreateNoWindow\s*=\s*\$true`, 'i').test(code))) violations.push({ line: i + 1, what: '[Diagnostics.Process]::Start() 沒有選項可隱藏視窗，改用 ProcessStartInfo 並設 CreateNoWindow = $true' }); }
  });
  const psi = [...code.matchAll(/New-Object\s+(?:System\.)?Diagnostics\.ProcessStartInfo|\[(?:System\.)?Diagnostics\.ProcessStartInfo\]/gi)];
  const nowin = (code.match(/CreateNoWindow\s*=\s*\$true/gi) || []).length;
  if (psi.length > nowin) { const line = lineOf(raw, psi[0].index); sites.push({ line }); violations.push({ line, what: `ProcessStartInfo x${psi.length} 但 CreateNoWindow = $true 只有 ${nowin} 處` }); }
  return finish(raw, '#', sites, violations).map((h) => ({ file, ...h }));
}

// ---------- VBScript ----------
export function maskVbs(text, keepStrings = false) {
  return text.split('\n').map((l) => {
    let out = ''; let i = 0;
    while (i < l.length) {
      const c = l[i];
      if (c === "'") { out += blank(l.slice(i)); break; }
      if (c === '"') {
        let j = i + 1;
        while (j < l.length) { if (l[j] === '"') { if (l[j + 1] === '"') { j += 2; continue; } break; } j++; }
        const body = l.slice(i + 1, j); out += '"' + (keepStrings ? body : blank(body)) + (j < l.length ? '"' : ''); i = j + 1; continue;
      }
      out += c; i++;
    }
    return /^\s*Rem\b/i.test(out) ? blank(out) : out;
  }).join('\n');
}
export function scanVbs(file, raw) {
  const code = maskVbs(raw);
  const lines = code.split('\n');
  const consts = new Set([...code.matchAll(/^\s*(?:Const\s+)?([A-Za-z_]\w*)\s*=\s*0\s*$/gim)].map((m) => m[1]));
  const sites = []; const violations = [];
  const logical = (i) => { let s = lines[i]; let k = i; while (/_\s*\r?$/.test(lines[k]) && k + 1 < lines.length) { k++; s = s.replace(/_\s*\r?$/, '') + lines[k]; } return s; };
  const zero = (a) => { const t = (a || '').trim().replace(/\)+$/, '').trim(); return t === '0' || consts.has(t); };
  lines.forEach((l, i) => {
    for (const m of l.matchAll(/\.(Run|ShellExecute)\b/gi)) {
      sites.push({ line: i + 1 });
      const rest = logical(i).slice(logical(i).indexOf(m[0], m.index) + m[0].length).trim();
      const inner = rest.startsWith('(') ? rest.slice(1, matchClose(rest, 0)) : rest.replace(/\s+(?:then|else)\b[\s\S]*$/i, '');
      const args = splitArgs(inner.replace(/\)\s*$/, rest.startsWith('(') ? '' : ')'));
      if (/^run$/i.test(m[1])) { if (!zero(args[1])) violations.push({ line: i + 1, what: '.Run 的視窗樣式不是 0（隱藏）或無法判定' }); }
      else if (!zero(args[4])) violations.push({ line: i + 1, what: 'ShellExecute 的視窗樣式（第 5 個引數）不是 0 或無法判定' });
    }
    if (/\.Exec\b/i.test(l)) { sites.push({ line: i + 1 }); violations.push({ line: i + 1, what: '.Exec 對主控台程式一定會開視窗，改用 .Run 樣式 0' }); }
  });
  return finish(raw, "'", sites, violations).map((h) => ({ file, ...h }));
}

// ---------- 掃整個 repo ----------
export function trackedFiles(root, timeoutMs = 30000) {
  // 有逾時：git 卡住（網路磁碟、鎖檔）時丟出錯誤，由 scanRepo 回報成 failed，不會讓 health 卡住
  const out = execFileSync('git', ['ls-files', '-z'], { cwd: root, encoding: 'utf8', windowsHide: true, timeout: timeoutMs, maxBuffer: 256 * 1024 * 1024 });
  return out.split('\0').filter(Boolean);
}
// .governance/ 是 agent-scripts 的唯讀鏡像（health mirror 驗證與正本逐位元相同），正本已在 agent-scripts 掃過並登記例外；
// 各專案再掃一次只會要求每個專案各登記一份同樣的例外（#432）。
const SKIP = (f) => f.startsWith('.governance/') ||f.includes('node_modules/') || /(^|\/)(vendor|dist)\//.test(f) || /(^|\/)tests?\//.test(f) || /\.test\.(mjs|js|py)$/.test(f) || /(^|\/)fixtures?\//.test(f);
/** 回傳 { hits: 未標記的違規, marks: {檔案: 合格 popup-ok 筆數}, scripts: [.cmd/.bat 檔] }。 */
export function scanAll(files, read) {
  const hits = []; const marks = {}; const scripts = []; const detached = [];
  for (const f of files) {
    if (SKIP(f)) continue;
    if (/\.(cmd|bat)$/i.test(f)) { scripts.push(f); continue; }
    let text; try { text = read(f); } catch { continue; }
    let found;
    if (/\.(mjs|js|cjs)$/.test(f)) found = scanJs(f, text);
    else if (f.endsWith('.py')) found = scanPy(f, text);
    else if (/\.psm?1$/.test(f)) found = scanPs(f, text);
    else if (f.endsWith('.vbs')) found = scanVbs(f, text);
    else continue;
    for (const h of found) { if (h.detached) detached.push(h); else if (h.marked) marks[f] = (marks[f] || 0) + 1; else hits.push(h); }
  }
  return { hits, marks, scripts, detached };
}
/** popup-ok 與 .cmd/.bat 都要在 allowlist 登記理由；筆數要吻合，登記了卻沒有對應標記就是過期。回傳問題清單。 */
export function checkAllowlist(scan, allow) {
  const problems = []; const am = allow.marks || {}; const as = allow.scripts || {};
  for (const [f, n] of Object.entries(scan.marks)) {
    if (!am[f]) problems.push(`${f} 有 ${n} 個 popup-ok 標記但沒有登記在 popup-allowlist.json 的 marks`);
    else if (am[f].count !== n) problems.push(`${f} 的 popup-ok 標記是 ${n} 個，allowlist 登記 ${am[f].count} 個`);
  }
  for (const [f, e] of Object.entries(am)) {
    if (!scan.marks[f]) problems.push(`allowlist 的 ${f} 已經沒有對應的 popup-ok 標記（過期，請移除）`);
    if (!e.reason || e.reason.trim().length < 15) problems.push(`allowlist 的 ${f} 需要寫清楚的理由`);
  }
  const dn = allow.detachedNode || {};
  const seenD = new Set();
  for (const h of scan.detached || []) {
    if (!h.nodeTarget) problems.push(`${h.file}:${h.line} ${h.what}`);
    else if (!dn[h.file]) problems.push(`${h.file}:${h.line} 分離的是 Node 程式，但該檔沒有登記在 popup-allowlist.json 的 detachedNode（請先稽核它的所有子行程都有 windowsHide: true）`);
    else seenD.add(h.file);
  }
  for (const [f, why] of Object.entries(dn)) {
    if (!seenD.has(f)) problems.push(`allowlist 的 detachedNode 裡 ${f} 已沒有對應的 detached Node 呼叫（過期，請移除）`);
    if (!why || why.trim().length < 15) problems.push(`allowlist 的 detachedNode ${f} 需要寫清楚的理由`);
  }
  for (const f of scan.scripts) if (!as[f]) problems.push(`${f} 是 .cmd／.bat：請看過後登記在 popup-allowlist.json 的 scripts（含理由）`);
  for (const [f, why] of Object.entries(as)) {
    if (!scan.scripts.includes(f)) problems.push(`allowlist 的 scripts 裡 ${f} 已不存在（過期，請移除）`);
    if (!why || why.trim().length < 15) problems.push(`allowlist 的 scripts ${f} 需要寫清楚的理由`);
  }
  return problems;
}


// ---------- repo 宣告的執行期預設（例如 spm-hub 的 scripts/test-windows-hide.mjs） ----------
// allowlist 的 "jsPreload": "<repo 相對路徑>" 表示：這個模組在載入時把 child_process 全部預設成 windowsHide: true。
// 認帳條件（靜態可驗）：有違規的 JS 檔，自己或「所有能 import 到它的入口檔」都把該模組當作第一個 import；
// 入口＝沒有任何非測試檔 import 它的非測試檔。沒有入口、或有一個入口沒載入預設，就不認帳、照常報。明寫 windowsHide: false 永遠不認帳。
const importGraphCache = new WeakMap();
function importGraph(files, read) {
  if (importGraphCache.has(files)) return importGraphCache.get(files);
  const js = files.filter((f) => /\.(mjs|cjs|js)$/.test(f) && !SKIP(f));
  const set = new Set(files);
  const text = new Map(js.map((f) => { let t = ''; try { t = read(f); } catch { /* 讀不到當作空 */ } return [f, t]; }));
  const norm = (p) => { const out = []; for (const seg of p.split('/')) { if (seg === '..') out.pop(); else if (seg !== '.' && seg) out.push(seg); } return out.join('/'); };
  const imports = new Map(); const importers = new Map();
  for (const f of js) {
    const dir = f.includes('/') ? f.slice(0, f.lastIndexOf('/')) : '';
    const outs = [];
    for (const m of text.get(f).matchAll(/(?:from\s*|import\s*\(\s*|import\s+|require\s*\(\s*)['"](\.{1,2}\/[^'"]+)['"]/g)) {
      const base = norm(`${dir}/${m[1]}`);
      const hit = [base, `${base}.mjs`, `${base}.js`, `${base}.cjs`, `${base}/index.js`].find((c) => set.has(c));
      if (hit) { outs.push(hit); if (!importers.has(hit)) importers.set(hit, new Set()); importers.get(hit).add(f); }
    }
    imports.set(f, outs);
  }
  const g = { text, importers };
  importGraphCache.set(files, g);
  return g;
}
function firstImportOf(t) {
  let inBlock = false;
  for (const l of t.split(/\r?\n/)) {
    if (inBlock) { if (l.includes('*/')) inBlock = false; continue; }
    if (/^\s*\/\*/.test(l) && !l.includes('*/')) { inBlock = true; continue; }
    const m = /^import\s+(?:[^'"]*?from\s*)?['"]([^'"]+)['"]/.exec(l);
    if (m) return m[1];
    if (/^import[\s{*]/.test(l)) return '(multi-line import)';
  }
  return null;
}
function coveredByPreload(file, files, read, preload, problems) {
  if (!/\.(mjs|cjs|js)$/.test(file)) return false;
  if (!files.includes(preload)) { if (!problems.some((p) => p.startsWith('allowlist 的 jsPreload'))) problems.push(`allowlist 的 jsPreload ${preload} 不存在`); return false; }
  const { text, importers } = importGraph(files, read);
  const loads = (f) => { const first = firstImportOf(text.get(f) || ''); return !!first && first.endsWith(preload.split('/').pop()); };
  if (loads(file)) return true;
  // 往上找所有入口
  const roots = new Set(); const seen = new Set([file]); const stack = [file];
  while (stack.length) {
    const f = stack.pop();
    const ups = [...(importers.get(f) || [])].filter((u) => !seen.has(u));
    if (!(importers.get(f) || new Set()).size) roots.add(f);
    for (const u of ups) { seen.add(u); stack.push(u); }
  }
  roots.delete(file);
  if (!(importers.get(file) || new Set()).size) return false; // 本身就是入口卻沒載入
  return roots.size > 0 && [...roots].every(loads);
}

// ---------- 掃整個 repo（任何 repo 都能用；health.mjs 與各 repo 的測試／交件都呼叫這裡） ----------
/** 採用與否：repo 有例外清單檔（可以是 {}）＝已採用，違規是 error；沒有＝尚未採用，health 只警告並列出筆數。 */
export function adopted(root) {
  return ['governance/test/popup-allowlist.json', '.agents/popup-allowlist.json'].some((rel) => existsSync(join(root, rel)));
}
/** 例外清單的位置：agent-scripts 自己在 governance/test/；其他 repo 在 .agents/popup-allowlist.json（沒有檔案＝沒有任何例外）。 */
export function allowlistFor(root) {
  for (const rel of ['governance/test/popup-allowlist.json', '.agents/popup-allowlist.json']) {
    try { return JSON.parse(readFileSync(join(root, rel), 'utf8')); } catch { /* 試下一個 */ }
  }
  return {};
}
/** 掃 root 這個 git repo。回傳 { problems: 字串清單（空＝通過）, files: 掃過的檔數 }。root 不是 git repo 時 problems 會說明，不當作通過。 */
export function scanRepo(root, allowOverride, opts = {}) {
  let files;
  try { files = trackedFiles(root, opts.timeoutMs); } catch (e) { return { problems: [`${root} 無法掃描（不是可讀的 git repo，或 git ls-files ${e && e.code === 'ETIMEDOUT' ? '逾時' : '失敗'}）：${String(e.message).split('\n')[0]}`], files: 0, failed: true }; }
  const allow = allowOverride || allowlistFor(root);
  const problems = [];
  // skip：整段路徑前綴不掃（例如只在 Linux 容器裡跑的程式），每筆要寫理由。
  const skip = Object.entries(allow.skip || {});
  for (const [prefix, why] of skip) if (!why || why.trim().length < 15) problems.push(`allowlist 的 skip ${prefix} 需要寫清楚的理由`);
  files = files.filter((f) => !skip.some(([p]) => f.startsWith(p)));
  const read = (f) => readFileSync(join(root, f), 'utf8');
  const scan = scanAll(files, read);
  if (allow.jsPreload) scan.hits = scan.hits.filter((h) => h.what.includes('windowsHide: false') || !coveredByPreload(h.file, files, read, allow.jsPreload, problems));
  problems.push(...scan.hits.map((h) => `${h.file}:${h.line} ${h.what}`));
  problems.push(...checkAllowlist(scan, allow));
  return { problems, files: files.length };
}
if (isMain(import.meta.url)) {
  const root = process.argv[2] || process.cwd();
  const ai = process.argv.indexOf('--allowlist');
  const r = scanRepo(root, ai > 0 ? JSON.parse(readFileSync(process.argv[ai + 1], 'utf8')) : undefined);
  if (r.problems.length) { console.log(`[hide-scan] FAIL ${root}\n  ${r.problems.join('\n  ')}`); process.exit(1); }
  console.log(`[hide-scan] OK ${root} (${r.files} tracked files)`);
}
