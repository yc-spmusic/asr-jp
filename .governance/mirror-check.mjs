#!/usr/bin/env node
// 獨立檔案：只用 node 內建模組，可原樣複製（vendor）到任何 repo，不 import agent-scripts 的其他檔案。
// 用法：node mirror-check.mjs <鏡像目錄> [--authority <policy.md|governance 目錄>] [--ref <git ref|default>] [--json] [--hook]
// --ref：不讀工作樹，改在該目錄（git repo）先 git fetch origin --quiet（失敗只警告），再用 git show <ref>:<鏡像目錄>/<檔> 讀 manifest 與各檔（例如 origin/main；default＝origin/HEAD 指的分支，取不到就 origin/main）。
//   讀的是「已合併」的鏡像，不受本機 clone 沒 pull 影響。--json 多 ref 與 localBehind（工作樹 manifest 的 sourceCommit 不同於 ref 上的）。
//   不是 git repo 或 ref 不存在（沒 remote）才退回讀工作樹（ref 為 null）。
// 結果：exit 0 已對照且最新，或只是落後正本的完整鏡像（過期，規範 PR 合併後同步，照鏡像內容工作即可，不必停工）；1 損壞（缺檔、被改過、manifest 壞，停止）；2 無法對照正本（必須明說，不得宣稱已遵守最新版）。
// --hook（SessionStart 用）：一律 exit 0（hook 只有 exit 0 時 stdout 才到模型），只印一行；非最新時以「⚠ 全域規範鏡像」開頭。
// 「最新」(exit 0) 只有一個條件：逐檔比對的是「此刻」GitHub main 的內容。
//   來源順序：GitHub main（先解出 main 的 commit SHA，再逐檔以該 SHA 讀取，判定行帶 SHA；gh api，再 HTTPS 加環境憑證）
//   → agent-scripts 檢出（GOVERNANCE_AUTHORITY_DIR，或鏡像所在 repo 旁的 ../agent-scripts）→ 本機 ~/scripts。
//   檢出要同時滿足才算：origin 是 github.com 的 Story-Path-Music/agent-scripts、toplevel 就是該目錄、現在 git ls-remote origin refs/heads/main 的 SHA 等於 HEAD、governance/ 乾淨。
//   其餘（--authority、離線或落後的檢出、~/scripts、只比 policy.md）即使內容相同也是「未對照」(exit 2)；內容不同則是 1。
// 對照的是正本 governance/mirror-files.json 列出的每個檔案（sha256，CRLF 視為 LF）與檔案集合，不只 policy.md。
// MIRROR_CHECK_NO_NETWORK=1 略過所有網路來源。不印任何憑證。
// 整體期限 20 秒（含所有 gh／git／HTTPS）：到期印「未對照」那一行（--hook exit 0；一般模式 exit 2），不會卡住 session 啟動。
// gh／git 以非同步子行程執行，逾時整棵行程樹一起砍（Windows 交給背景 PowerShell 依父行程編號砍後代，見 killTree；其他系統砍行程群組），孫行程握著管道也不會拖過期限。
// MIRROR_CHECK_TEST_* 環境變數（ALLOW_ORIGIN、TRUST_AUTHORITY、GH_SCRIPT、API_BASE、TIMEOUT_MS、DEADLINE_MS、CRASH）只在 NODE_TEST_CONTEXT 存在且 MIRROR_CHECK_TEST_ENABLE=1 時生效，否則忽略。
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, renameSync, statSync, writeFileSync, writeSync } from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import { homedir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = 'Story-Path-Music/agent-scripts';
const BRANCH = 'main';
const CLOUD_FIX = '雲端 session 修法：把 Story-Path-Music/agent-scripts 加成該雲端環境的額外 repository 來源（讓 ../agent-scripts 出現），或設定 GOVERNANCE_AUTHORITY_DIR 指向它的檢出';
const SHA_RE = /^[0-9a-f]{40}$/;
const testEnv = (name) => (process.env.NODE_TEST_CONTEXT && process.env.MIRROR_CHECK_TEST_ENABLE === '1' ? process.env[name] : undefined);
const T0 = Date.now();
const DEADLINE_MS = Number(testEnv('MIRROR_CHECK_TEST_DEADLINE_MS')) || 20000;
const remaining = () => Math.max(0, T0 + DEADLINE_MS - Date.now());
const sha = (bytes) => createHash('sha256').update(Buffer.from(bytes.toString('utf8').replace(/\r\n/g, '\n'), 'utf8')).digest('hex');

// origin 網址必須是 github.com 上的 Story-Path-Music/agent-scripts（https 或 ssh 形式，可有 .git 與結尾斜線）。純函式。
export function isAgentScriptsUrl(url) {
  if (typeof url !== 'string') return false;
  return /^(?:https:\/\/(?:[^@/\s]+@)?github\.com\/|git@github\.com:|ssh:\/\/git@github\.com(?::22)?\/)Story-Path-Music\/agent-scripts(?:\.git)?\/?$/i.test(url.trim());
}
const originAllowed = (url) => isAgentScriptsUrl(url) || (Boolean(url) && testEnv('MIRROR_CHECK_TEST_ALLOW_ORIGIN') === url);

function listFiles(dir, prefix = '') {
  const out = [];
  for (const d of readdirSync(join(dir, prefix), { withFileTypes: true })) {
    const rel = prefix ? `${prefix}/${d.name}` : d.name;
    if (d.isDirectory()) out.push(...listFiles(dir, rel));
    else out.push(rel);
  }
  return out;
}

// 鏡像內容來源：工作樹目錄，或 git ref 上的同一個目錄。read(rel) 回 Buffer 或 null（不存在／不是檔案）；list() 回所有相對路徑。
function fsSource(dir) {
  return {
    read: (rel) => { const full = join(dir, rel); try { return existsSync(full) && statSync(full).isFile() ? readFileSync(full) : null; } catch { return null; } },
    list: () => listFiles(dir),
  };
}
function gitSource(top, prefix, ref) {
  const run = (args) => spawnSync('git', ['-C', top, ...args], { windowsHide: true, timeout: Math.max(1000, Math.min(10000, remaining())), maxBuffer: 64 * 1024 * 1024 });
  return {
    read: (rel) => { const r = run(['show', `${ref}:${prefix}${rel}`]); return r.status === 0 ? r.stdout : null; },
    list: () => {
      const r = run(['ls-tree', '-r', '-z', '--name-only', ref, '--', prefix || '.']);
      if (r.status !== 0) return [];
      return r.stdout.toString('utf8').split('\0').filter(Boolean).map((p) => p.slice(prefix.length));
    },
  };
}

function verifyMirror(dir, src = fsSource(dir)) {
  const manifestBytes = src.read('manifest.json');
  if (manifestBytes === null) return { error: 'manifest.json 不存在' };
  let manifest;
  try { manifest = JSON.parse(manifestBytes.toString('utf8')); } catch { return { error: 'manifest.json 無法解析' }; }
  if (!manifest || typeof manifest.files !== 'object' || manifest.files === null) return { error: 'manifest.json 格式不符' };
  for (const [rel, want] of Object.entries(manifest.files)) {
    if (rel.includes('\\') || rel.startsWith('/') || rel.split('/').some((p) => !p || p === '..' || p === '.')) return { error: `manifest 路徑不合法：${rel}` };
    const body = src.read(rel);
    if (body === null) return { error: `缺少檔案：${rel}` };
    if (sha(body) !== want) return { error: `內容與 manifest 不符（被改過）：${rel}` };
  }
  const extra = src.list().filter((rel) => rel !== 'manifest.json' && !Object.hasOwn(manifest.files, rel));
  if (extra.length) return { error: `多出未登記的檔案：${extra.join(', ')}` };
  if (!Object.hasOwn(manifest.files, 'policy.md')) return { error: 'manifest 沒有 policy.md' };
  if (!Object.hasOwn(manifest.files, 'mirror-check.mjs')) return { error: 'manifest 沒有登記 mirror-check.mjs' };
  // 版本＝agent-scripts main commit：只看 sourceCommit（舊鏡像可能還帶 policyVersion，忽略不報錯）
  const commit = typeof manifest.sourceCommit === 'string' && /^[0-9a-f]{7,40}$/.test(manifest.sourceCommit) ? manifest.sourceCommit : null;
  return { ok: true, commit, files: manifest.files };
}

const short = (c) => (c ? String(c).slice(0, 7) : 'unknown');

// 正本端要產出「鏡像應含的完整檔案集」：先讀正本的 governance/mirror-files.json（鏡像路徑→來源檔；export.mjs 也讀同一份，唯一住處），
// 再逐檔取內容算 sha256。read(rel) 回傳 governance/ 下該檔的文字，取不到回 null。
async function loadAuthority(read, source, extra = {}) {
  const listText = await read('mirror-files.json');
  if (listText === null) return { reason: `${source} 讀不到 mirror-files.json` };
  let map;
  try { map = JSON.parse(listText); } catch { return { reason: `${source} 的 mirror-files.json 無法解析` }; }
  if (!map || typeof map !== 'object' || Array.isArray(map) || !Object.values(map).every((v) => typeof v === 'string')) return { reason: `${source} 的 mirror-files.json 格式不符` };
  const files = {}; let hasPolicy = false;
  for (const [mirrorPath, src] of Object.entries(map)) {
    const text = await read(src);
    if (text === null) return { reason: `${source} 讀不到 ${src}` };
    files[mirrorPath] = sha(text);
    if (mirrorPath === 'policy.md') hasPolicy = true;
  }
  return hasPolicy ? { ok: true, files, source, ...extra } : { reason: `${source} 的 mirror-files.json 沒有 policy.md` };
}
const dirReader = (dir) => async (rel) => { try { return readFileSync(join(dir, rel), 'utf8'); } catch { return null; } };

// --authority 是呼叫者自己指定的來源，無法證明等於此刻的 GitHub main：永不信任（只有 node --test 子行程能用環境變數打開）。
// 給單一檔案時只比 policy.md（partial），任何情況都不會是 exit 0。
async function fromAuthorityArg(path) {
  const p = resolve(path);
  const trusted = testEnv('MIRROR_CHECK_TEST_TRUST_AUTHORITY') === '1';
  try {
    if (statSync(p).isDirectory()) return await loadAuthority(dirReader(p), '--authority 指定的正本目錄', { trusted });
    const text = readFileSync(p, 'utf8');
    return { ok: true, files: { 'policy.md': sha(text) }, partial: true, source: '--authority 指定的正本', trusted: false };
  } catch { return { reason: '讀不到 --authority 指定的正本' }; }
}

// ---- 外部指令：非同步、逾時砍整棵行程樹 ----
const live = new Set();
// Windows（#261）：程序多的機器上 taskkill /T 要 8–14 秒才掃完樹；同步等會超過期限，5 秒逾時又會把 taskkill 砍掉、孫行程留下。
// 背景 taskkill /T 也不行：本行程一結束，Node 的工作物件就收掉（非 detached 的）子行程，taskkill 找不到樹根（結束碼 128）。
// 子行程不能改 detached（沒有主控台，gh 再開的程式會彈窗）。所以交給背景 PowerShell：依 ParentProcessId 找出子行程的所有後代
// （子行程死了也找得到），只砍在子行程啟動之後才出生的，避免行程編號被重用時誤殺。
// 背景啟動照 lib/spawn-background.mjs 的兩段式（本檔會單獨鏡像到各專案 .governance/，不能 import）：分離的是下面這段 Node，
// 它再以 windowsHide、不分離的方式跑 PowerShell，所以不彈窗。
const BG_RUNNER = "const{spawn}=require('child_process');const[c,...a]=JSON.parse(Buffer.from(process.argv[1],'base64').toString('utf8'));const p=spawn(c,a,{stdio:'ignore',windowsHide:true});p.on('error',()=>process.exit(1));p.on('exit',()=>process.exit(0));";
function spawnBackgroundHidden(cmd, args) {
  spawn(process.execPath, ['-e', BG_RUNNER, Buffer.from(JSON.stringify([cmd, ...args]), 'utf8').toString('base64')], { detached: true, stdio: 'ignore', windowsHide: true }).unref();
}
export function windowsTreeKillScript(pid, sinceIso) {
  return `$root=${Number(pid)};$since=[DateTime]::Parse('${sinceIso}').ToUniversalTime();`
    + '$kids=@{};$alive=@{};foreach($p in (Get-CimInstance Win32_Process)){if($p.CreationDate.ToUniversalTime() -ge $since){$alive[[int]$p.ProcessId]=1;$kids[[int]$p.ParentProcessId]+=,[int]$p.ProcessId}};'
    + '$seen=@{};$q=New-Object System.Collections.Queue;$q.Enqueue($root);while($q.Count){$x=$q.Dequeue();foreach($c in @($kids[$x])){if($c -and -not $seen[$c]){$seen[$c]=1;$q.Enqueue($c)}}};'
    + 'if($alive[$root]){$seen[$root]=1};foreach($id in @($seen.Keys)){Stop-Process -Id $id -Force -ErrorAction SilentlyContinue}';
}
function killTree(child) {
  if (!child || !child.pid) return;
  try {
    if (process.platform === 'win32') {
      const since = new Date((child.startedAt || Date.now()) - 2000).toISOString(); // CreationDate 與 Date.now 的誤差留 2 秒
      const win = process.env.SystemRoot || process.env.windir; // 完整路徑：不靠 PATH（測試與 hook 的 PATH 不一定有它）
      const ps = win ? join(win, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe') : 'powershell.exe';
      spawnBackgroundHidden(ps, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', Buffer.from(windowsTreeKillScript(child.pid, since), 'utf16le').toString('base64')]);
    } else process.kill(-child.pid, 'SIGKILL');
  } catch { try { child.kill('SIGKILL'); } catch { /* 已結束 */ } }
}
function killAll() { for (const c of live) killTree(c); }
// 回傳 { status, stdout } 或 null（無法啟動、逾時）。close 沒來（孫行程握著管道）時，行程結束後最多再等 300ms 就收場。
function runCmd(cmd, args, { timeout, env }) {
  return new Promise((done) => {
    let child; let settled = false; let timer; let grace;
    const finish = (v) => { if (settled) return; settled = true; clearTimeout(timer); clearTimeout(grace); live.delete(child); try { child.stdout.destroy(); child.unref(); } catch { /* 已關閉 */ } done(v); };
    try { child = spawn(cmd, args, { env, stdio: ['ignore', 'pipe', 'ignore'], detached: process.platform !== 'win32', windowsHide: true }); } catch { done(null); return; }
    child.startedAt = Date.now();
    live.add(child);
    let stdout = '';
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', (c) => { stdout += c; });
    child.stdout.on('error', () => {});
    child.on('error', () => finish(null));
    child.on('close', (status) => finish({ status, stdout }));
    child.on('exit', (status) => { grace = setTimeout(() => { killTree(child); finish({ status, stdout }); }, 300); });
    timer = setTimeout(() => { killTree(child); finish(null); }, Math.max(1, timeout));
  });
}

// ---- GitHub 讀取：先解出 main 的 SHA，之後每個檔案都用同一個 SHA 讀 ----
async function ghRun(args) {
  const env = { ...process.env }; delete env.GH_HOST; // 釘死 github.com，不讓 GH_HOST 把請求導去別處
  const script = testEnv('MIRROR_CHECK_TEST_GH_SCRIPT');
  const timeout = Math.min(10000, remaining()); if (timeout <= 0) return null;
  const r = script ? await runCmd(process.execPath, [script, ...args], { timeout, env }) : await runCmd('gh', args, { timeout, env });
  return !r || r.status !== 0 ? null : r.stdout;
}
async function ghSha() { const out = await ghRun(['api', '--hostname', 'github.com', `repos/${REPO}/commits/${BRANCH}`, '--jq', '.sha']); const s = out && out.trim(); return s && SHA_RE.test(s) ? s : null; }
const ghReader = (ref) => async (rel) => ghRun(['api', '--hostname', 'github.com', `repos/${REPO}/contents/governance/${rel}?ref=${ref}`, '-H', 'Accept: application/vnd.github.raw']);

// 一次 GET：整體逾時（預設 15 秒）、回應中途中斷（aborted／close 在 end 之前）、request error 都算失敗（null）。
function httpGet(path, bearer, accept) {
  return new Promise((done) => {
    let settled = false; let req; let timer;
    const finish = (v) => { if (settled) return; settled = true; clearTimeout(timer); done(v); };
    let mod = https; let host = 'api.github.com'; let port;
    const base = testEnv('MIRROR_CHECK_TEST_API_BASE');
    if (base) { try { const u = new URL(base); mod = u.protocol === 'http:' ? http : https; host = u.hostname; port = u.port || undefined; } catch { finish(null); return; } }
    const ms = Math.min(Number(testEnv('MIRROR_CHECK_TEST_TIMEOUT_MS')) || 15000, Math.max(1, remaining()));
    timer = setTimeout(() => { try { req && req.destroy(); } catch { /* 已關閉 */ } finish(null); }, ms);
    try {
      req = mod.get({ host, port, path, headers: { 'User-Agent': 'mirror-check', Accept: accept, Authorization: `Bearer ${bearer}` } }, (res) => {
        let body = ''; let ended = false;
        res.setEncoding('utf8');
        res.on('data', (c) => { body += c; });
        res.on('end', () => { ended = true; finish(res.statusCode === 200 && res.complete !== false ? body : null); });
        res.on('aborted', () => finish(null));
        res.on('error', () => finish(null));
        res.on('close', () => { if (!ended) finish(null); });
      });
      req.on('error', () => finish(null));
    } catch { finish(null); }
  });
}
// 正本快取（#273）：main 的 SHA 沒變就不重讀 mirror-files.json 與各檔（一次 session 啟動約 8 個 gh 請求 → 穩態 1 個）。
// 快取以 SHA 為鍵：SHA 變了（含鏡像清單變了）就整份作廢；壞檔、缺檔、格式不符一律當沒有快取，走正常流程。
// 位置 ~/.governance-health/mirror-check-cache.json；node --test 內預設不用（除非 MIRROR_CHECK_TEST_CACHE_FILE 指定）。
const CACHE_V = 1;
const cacheFile = () => testEnv('MIRROR_CHECK_TEST_CACHE_FILE') || (process.env.NODE_TEST_CONTEXT ? null : join(homedir(), '.governance-health', 'mirror-check-cache.json'));
function readCache(s) {
  const f = cacheFile(); if (!f) return null;
  try {
    const c = JSON.parse(readFileSync(f, 'utf8'));
    if (!c || c.v !== CACHE_V || c.sha !== s || !c.files || typeof c.files !== 'object' || Array.isArray(c.files)) return null;
    const e = Object.entries(c.files);
    if (!e.length || !e.every(([, v]) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v)) || !Object.hasOwn(c.files, 'policy.md')) return null;
    return c.files;
  } catch { return null; }
}
function writeCache(s, files) {
  const f = cacheFile(); if (!f) return;
  try { mkdirSync(dirname(f), { recursive: true }); const tmp = `${f}.${process.pid}.tmp`; writeFileSync(tmp, JSON.stringify({ v: CACHE_V, sha: s, files }), 'utf8'); renameSync(tmp, f); } catch { /* 快取寫不進去不影響結果 */ }
}
async function fromGh() {
  const s = await ghSha();
  if (!s) return { reason: `GitHub ${BRANCH}（gh api）取不到 main 的 commit SHA` };
  const source = `GitHub ${BRANCH}@${s.slice(0, 12)}（gh api）`;
  const cached = readCache(s);
  if (cached) return { ok: true, files: cached, source, trusted: true, sha: s };
  const r = await loadAuthority(ghReader(s), source, { trusted: true, sha: s });
  if (r.ok) writeCache(s, r.files);
  return r;
}
async function fromHttps(bearer) {
  const raw = await httpGet(`/repos/${REPO}/commits/${BRANCH}`, bearer, 'application/vnd.github.sha');
  const s = raw && raw.trim();
  if (!s || !SHA_RE.test(s)) return { reason: `GitHub ${BRANCH}（HTTPS）取不到 main 的 commit SHA` };
  return loadAuthority((rel) => httpGet(`/repos/${REPO}/contents/governance/${rel}?ref=${s}`, bearer, 'application/vnd.github.raw'), `GitHub ${BRANCH}@${s.slice(0, 12)}（HTTPS）`, { trusted: true, sha: s });
}

// ---- agent-scripts 檢出 ----
async function git(dir, args) {
  const timeout = Math.min(10000, remaining()); if (timeout <= 0) return null;
  const r = await runCmd('git', ['-C', dir, ...args], { timeout, env: process.env });
  return r && r.status === 0 ? r.stdout.trim() : null;
}
const samePath = (a, b) => { try { const x = realpathSync(a); const y = realpathSync(b); return process.platform === 'win32' ? x.toLowerCase() === y.toLowerCase() : x === y; } catch { return false; } };
// 回傳 { trusted, why }：trusted 只在 (a) origin 正確 (b) toplevel 即該目錄 (c) 此刻 ls-remote 的 main SHA 等於 HEAD (d) governance/ 乾淨 全部成立時為 true。
async function checkoutTrust(dir) {
  const head = await git(dir, ['rev-parse', 'HEAD']);
  if (!head) return { trusted: false, why: '非 git 檢出' };
  const at = `commit ${head.slice(0, 8)}`;
  const origin = await git(dir, ['remote', 'get-url', 'origin']);
  if (!originAllowed(origin)) return { trusted: false, why: `${at}，origin 不是 github.com 的 ${REPO}` };
  const top = await git(dir, ['rev-parse', '--show-toplevel']);
  if (!top || !samePath(top, dir)) return { trusted: false, why: `${at}，目錄不是該 git 檢出的 toplevel` };
  if (await git(dir, ['status', '--porcelain', '--', 'governance']) !== '') return { trusted: false, why: `${at}，governance/ 有未提交修改` };
  if (process.env.MIRROR_CHECK_NO_NETWORK === '1') return { trusted: false, why: `${at}，離線（MIRROR_CHECK_NO_NETWORK），無法確認 GitHub main` };
  const lsTimeout = Math.min(15000, remaining()); if (lsTimeout <= 0) return { trusted: false, why: `${at}，整體期限已到，沒有查 GitHub main` };
  const r = await runCmd('git', ['-C', dir, 'ls-remote', 'origin', `refs/heads/${BRANCH}`], { timeout: lsTimeout, env: { ...process.env, GIT_TERMINAL_PROMPT: '0' } });
  const m = r && r.status === 0 ? /^([0-9a-f]{40})\trefs\/heads\/main$/m.exec(r.stdout || '') : null;
  if (!m) return { trusted: false, why: `${at}，git ls-remote 取不到此刻的 GitHub main` };
  if (m[1] !== head) return { trusted: false, why: `${at} 不等於此刻 GitHub main（${m[1].slice(0, 8)}）` };
  return { trusted: true, head, why: `${at}，等於此刻 GitHub main` };
}
async function fromCheckout(mirrorDir) {
  const candidates = [];
  if (process.env.GOVERNANCE_AUTHORITY_DIR) candidates.push(['GOVERNANCE_AUTHORITY_DIR', resolve(process.env.GOVERNANCE_AUTHORITY_DIR)]);
  const top = await git(mirrorDir, ['rev-parse', '--show-toplevel']);
  const repoRoot = top ? resolve(top) : dirname(mirrorDir);
  candidates.push(['同層 ../agent-scripts', resolve(repoRoot, '..', 'agent-scripts')]);
  const reasons = [];
  for (const [label, dir] of candidates) {
    const gov = join(dir, 'governance');
    if (!existsSync(join(gov, 'policy.md'))) { reasons.push(`${label} 沒有 governance/policy.md`); continue; }
    const t = await checkoutTrust(dir);
    const r = await loadAuthority(dirReader(gov), `agent-scripts 檢出（${label}，${t.why}）`, { trusted: t.trusted, sha: t.trusted ? t.head : undefined });
    if (r.ok) return r;
    reasons.push(r.reason);
  }
  return { reason: reasons.join('；') };
}
async function findAuthority(authorityPath, mirrorDir) {
  if (authorityPath) return fromAuthorityArg(authorityPath);
  const reasons = [];
  if (process.env.MIRROR_CHECK_NO_NETWORK === '1') reasons.push('已設定 MIRROR_CHECK_NO_NETWORK');
  else {
    const gh = await fromGh(); if (gh.ok) return gh; reasons.push(gh.reason);
    const bearer = process.env.GH_TOKEN || process.env.GITHUB_TOKEN;
    if (bearer) { const h = await fromHttps(bearer); if (h.ok) return h; reasons.push(h.reason); } else reasons.push('沒有可用的 GitHub 憑證環境變數');
  }
  const co = await fromCheckout(mirrorDir); if (co.ok) return co; reasons.push(co.reason);
  const local = join(homedir(), 'scripts', 'governance');
  if (existsSync(join(local, 'policy.md'))) { const r = await loadAuthority(dirReader(local), '本機安裝版，未對照 GitHub', { trusted: false }); if (r.ok) return r; reasons.push(r.reason); } else reasons.push('沒有本機安裝副本');
  return { reason: `${reasons.join('；')}。${CLOUD_FIX}` };
}

// --ref：回傳 { src, ref, warning } 或 { fallback }。fetch 失敗只警告。
async function refSource(dir, refArg) {
  const top = await git(dir, ['rev-parse', '--show-toplevel']);
  if (!top) return { fallback: '不是 git repo' };
  let warning = '';
  const f = await runCmd('git', ['-C', dir, 'fetch', 'origin', '--quiet'], { timeout: Math.min(15000, remaining()) || 1, env: { ...process.env, GIT_TERMINAL_PROMPT: '0' } });
  if (!f || f.status !== 0) warning = 'git fetch origin 失敗，用本機已有的 origin 紀錄';
  let ref = refArg;
  if (refArg === 'default') {
    const h = await git(dir, ['symbolic-ref', '--short', 'refs/remotes/origin/HEAD']);
    ref = h && h.startsWith('origin/') ? h : 'origin/main';
  }
  const ok = await git(dir, ['rev-parse', '--verify', '-q', `${ref}^{commit}`]);
  if (!ok) return { fallback: `找不到 ${ref}`, warning };
  const prefix = (await git(dir, ['rev-parse', '--show-prefix'])) || '';
  return { src: gitSource(resolve(top), prefix, ref), ref, warning };
}
function localCommit(dir) {
  try { const c = JSON.parse(readFileSync(join(dir, 'manifest.json'), 'utf8')).sourceCommit; return typeof c === 'string' && /^[0-9a-f]{7,40}$/.test(c) ? c : null; } catch { return null; }
}

async function evaluate(dir, authorityPath, refArg) {
  let ref = null; let refNote = null; let mirror;
  if (refArg) {
    const rs = await refSource(resolve(dir), refArg);
    if (rs.src) { ref = rs.ref; refNote = rs.warning || null; mirror = verifyMirror(resolve(dir), rs.src); if (mirror.error) mirror.error = `${ref} 上的鏡像：${mirror.error}`; }
    else { refNote = `未用 --ref（${rs.fallback}），改讀工作樹`; mirror = verifyMirror(resolve(dir)); }
  } else mirror = verifyMirror(resolve(dir));
  const res = await evaluateMirror(mirror, resolve(dir), authorityPath);
  if (refArg) {
    res.ref = ref;
    if (refNote) res.refNote = refNote;
    const lc = localCommit(resolve(dir));
    res.localBehind = ref !== null && mirror.commit !== null && lc !== mirror.commit;
    if (res.localBehind) res.message += `（本機 clone 的鏡像是 ${short(lc)}，落後 ${ref}）`;
  }
  return res;
}
async function evaluateMirror(mirror, dir, authorityPath) {
  if (mirror.error) return { status: '損壞', exit: 1, detail: mirror.error, message: `全域規範鏡像損壞：${mirror.error}；停止，先重新產生鏡像` };
  const found = await findAuthority(authorityPath, dir);
  const mc = short(mirror.commit);
  if (!found.ok) return { status: '未對照', exit: 2, detail: `無法對照正本：${found.reason}`, message: `全域規範鏡像 ${mc}（無法對照正本：${found.reason}）— 不得宣稱已遵守最新版；交件／上線會再檢查`, mirrorCommit: mirror.commit };
  const ac = found.sha ? short(found.sha) : 'local';
  const info = { mirrorCommit: mirror.commit, authorityCommit: found.sha || null, source: found.source };
  const wantPaths = Object.keys(found.files);
  const missing = wantPaths.filter((p) => !Object.hasOwn(mirror.files, p));
  const extra = found.partial ? [] : Object.keys(mirror.files).filter((p) => !Object.hasOwn(found.files, p));
  const differ = wantPaths.filter((p) => Object.hasOwn(mirror.files, p) && mirror.files[p] !== found.files[p]);
  if (missing.length || extra.length || differ.length) {
    const parts = [differ.length && `內容與正本不同：${differ.join(', ')}`, missing.length && `缺少正本有的檔案：${missing.join(', ')}`, extra.length && `多出正本沒有的檔案：${extra.join(', ')}`].filter(Boolean).join('；');
    return { status: '過期', exit: 0, detail: `鏡像 ${mc}，正本 ${ac}；${parts}`, message: `全域規範鏡像過期：鏡像 ${mc}，正本 ${ac}；${parts}；落後正本，規範 PR 合併後由合併的 session 同步；照鏡像內容工作即可，不必停工`, ...info };
  }
  if (found.partial) return { status: '未對照', exit: 2, detail: '只比對 policy.md，其餘檔案（workflows、說明檔、mirror-check.mjs）沒有比對', message: `全域規範鏡像 ${mc}（未對照正本：只比對 policy.md，其餘檔案沒有比對）— 不得宣稱已遵守最新版；交件／上線會再檢查`, ...info };
  if (!found.trusted) return { status: '未對照', exit: 2, detail: `只對照到無法證明等於此刻 GitHub main 的來源：${found.source}`, message: `全域規範鏡像 ${mc}（未對照正本：只對照到 ${found.source}，無法證明等於此刻的 GitHub main）— 不得宣稱已遵守最新版；交件／上線會再檢查。${CLOUD_FIX}`, ...info };
  return { status: '最新', exit: 0, detail: `已對照正本：${found.source}`, message: `全域規範鏡像 ${mc}，正本 ${ac}（已對照正本：${found.source}）`, ...info };
}

let printed = false;
const out = (text, fd = 1) => {
  printed = true;
  const buf = Buffer.from(`${text}\n`, 'utf8'); let off = 0;
  for (let tries = 0; off < buf.length && tries < 1000; tries += 1) {
    try { off += writeSync(fd, buf, off); } catch (e) { if (e.code !== 'EAGAIN') break; } // EAGAIN：管道暫時滿，重試；其他錯誤（管道已關）放棄
  }
};
function fallbackVerdict(argv, why, whole) {
  const hook = argv.includes('--hook'); const json = argv.includes('--json');
  const detail = whole || `內部錯誤，沒有產生結論（${why}）`;
  if (json) out(JSON.stringify({ status: '未對照', exit: hook ? 0 : 2, message: `全域規範鏡像未對照：${detail}` }));
  else if (hook) out(`⚠ 全域規範鏡像未對照：${detail}。本 session 不得把全域規範當成已驗證；請讀 .governance/policy.md 但要回報這個狀態；由擁有者／合併 session 重新 export 鏡像。`);
  else out(`全域規範鏡像未對照：${detail} — 不得宣稱已遵守最新版`);
  return hook ? 0 : 2;
}

async function run(argv) {
  const dirs = []; let authorityPath = null; let refArg = null; let json = false; let hook = false; let bad = false;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--json') json = true;
    else if (argv[i] === '--hook') hook = true;
    else if (argv[i] === '--authority' && argv[i + 1]) authorityPath = argv[++i];
    else if (argv[i] === '--ref' && argv[i + 1]) refArg = argv[++i];
    else if (argv[i].startsWith('--')) bad = true;
    else dirs.push(argv[i]);
  }
  const print = (r) => {
    if (json) { const { detail, ...rest } = r; out(JSON.stringify({ ...rest, exit: hook ? 0 : r.exit })); return; }
    if (hook && r.status === '過期') out(`⚠ 全域規範鏡像過期：${r.detail}。落後正本，規範 PR 合併後由合併的 session 同步；照鏡像內容工作即可，不必停工。`);
    else if (hook && r.status !== '最新') out(`⚠ 全域規範鏡像${r.status}：${r.detail}。本 session 不得把全域規範當成已驗證；請讀 .governance/policy.md 但要回報這個狀態；由擁有者／合併 session 重新 export 鏡像。`);
    else out(r.message);
  };
  if (bad || dirs.length !== 1) {
    if (hook) { print({ status: '損壞', exit: 0, detail: '呼叫參數錯誤', message: '' }); return 0; }
    out('usage: node mirror-check.mjs <mirror-dir> [--authority <policy.md|governance-dir>] [--ref <git ref|default>] [--json] [--hook]', 2); return 2;
  }
  const crash = testEnv('MIRROR_CHECK_TEST_CRASH'); // 只供測試最後防線
  if (crash === 'throw') throw new Error('test crash');
  if (crash === 'silent') await new Promise(() => {}); // 永不完成：事件迴圈清空，程序在沒印結論時結束
  if (crash === 'hang') { setInterval(() => {}, 1000); await new Promise(() => {}); } // 永不完成但事件迴圈不空：交給整體期限看門狗
  let r;
  try { r = await evaluate(dirs[0], authorityPath, refArg); } catch (err) {
    r = { status: '損壞', exit: 1, detail: `無法讀取鏡像（${err.code || err.message}）`, message: `全域規範鏡像損壞：無法讀取鏡像（${err.code || err.message}）；停止，先重新產生鏡像` };
  }
  print(r);
  return hook ? 0 : r.exit;
}

const same = (a, b) => { try { const x = realpathSync(a); const y = realpathSync(b); return process.platform === 'win32' ? x.toLowerCase() === y.toLowerCase() : x === y; } catch { return false; } };
// 經符號連結／junction 呼叫時 argv[1] 與 import.meta.url 路徑不同：比對 realpath；仍不符但檔名就是 mirror-check.mjs 也照跑（寧可多跑，不可靜默不跑）。
const isMain = Boolean(process.argv[1]) && (same(process.argv[1], fileURLToPath(import.meta.url)) || basename(process.argv[1]).toLowerCase() === 'mirror-check.mjs');
if (isMain) {
  const argv = process.argv.slice(2);
  // 最後防線：任何路徑沒印出結論（例外、事件迴圈提早清空）都補印「未對照」，絕不靜默結束。
  process.on('exit', () => { if (!printed) process.exitCode = fallbackVerdict(argv, '程序在輸出結論前結束'); });
  // 整體期限看門狗：卡住的網路請求也會在期限內收場（gh／git 子行程另以剩餘時間封頂，到期連同行程樹一起砍）。
  const dog = setTimeout(() => {
    if (printed) return;
    killAll();
    process.exit(fallbackVerdict(argv, 'deadline', `整體期限 ${Math.round(DEADLINE_MS / 1000)} 秒已到，來源沒有在期限內回應，無法對照`));
  }, DEADLINE_MS + 500);
  dog.unref();
  // 結論已同步寫出；明確 process.exit，不等孫行程握著的管道。
  run(argv).then((code) => { process.exitCode = code; process.exit(code); }).catch((err) => { process.exitCode = fallbackVerdict(argv, err && (err.code || err.message) || 'unknown'); });
}
