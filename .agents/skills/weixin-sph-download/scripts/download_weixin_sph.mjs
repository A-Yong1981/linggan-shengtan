#!/usr/bin/env node
/**
 * 微信视频号（weixin.qq.com/sph/XXX）下载脚本（免扫码）
 * 链路：
 *   1) 启动/复用独立 profile 的非无头 Chrome 打开元宝，同源 POST /api/weixin/get_parse_result 拿 playable_url（含 token / eid）
 *   2) POST channels.weixin.qq.com/finder-preview/api/feed/get_feed_info 拿 h264VideoInfo.videoUrl
 *   3) 带 Referer 下载明文 MP4 并校验 ftyp 头
 *
 * 用法：
 *   node download_weixin_sph.mjs [--out <目录>] [--port 9229] [--json] <sph链接...>
 * 依赖：Node >= 22（内置 WebSocket / fetch）、本机 Google Chrome（可用 CHROME_BIN 指定路径）
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';

const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36';
const DEFAULT_CHROME = process.platform === 'darwin'
  ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  : (process.platform === 'win32'
    ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
    : 'google-chrome');
const CHROME = process.env.CHROME_BIN || DEFAULT_CHROME;
const PROFILE = path.join(os.tmpdir(), 'lgst-sph-chrome');

let port = 9229;
let outDir = process.cwd();
let emitJson = false;
const urls = [];

const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i++) {
  const arg = argv[i];
  if (arg === '--out' && argv[i + 1]) {
    outDir = path.resolve(argv[++i]);
  } else if (arg === '--port' && argv[i + 1]) {
    port = Number(argv[++i]) || 9229;
  } else if (arg === '--json') {
    emitJson = true;
  } else if (arg.includes('weixin.qq.com/sph/')) {
    urls.push(arg.trim());
  }
}

if (!urls.length) {
  console.log('用法：node download_weixin_sph.mjs [--out <目录>] [--port 9229] [--json] https://weixin.qq.com/sph/XXX [更多链接...]');
  process.exit(1);
}

fs.mkdirSync(outDir, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function listTabs() {
  const r = await fetch(`http://127.0.0.1:${port}/json/list`, { signal: AbortSignal.timeout(3000) });
  if (!r.ok) throw new Error(`CDP HTTP ${r.status}`);
  return r.json();
}

async function ensureBrowser() {
  let tabs = [];
  try { tabs = await listTabs(); } catch {}
  if (!tabs.some((t) => t.type === 'page' && t.url.includes('yuanbao.tencent.com'))) {
    console.log(`[init] 启动调试浏览器(port=${port})并打开元宝...`);
    const child = spawn(CHROME, [
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${PROFILE}`,
      '--no-sandbox', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
      'https://yuanbao.tencent.com/',
    ], { stdio: 'ignore' });
    child.unref();
    for (let i = 0; i < 40; i++) {
      await sleep(500);
      try {
        tabs = await listTabs();
        if (tabs.some((t) => t.type === 'page' && t.url.includes('yuanbao.tencent.com'))) {
          await sleep(1200);
          break;
        }
      } catch {}
    }
  }
  const page = tabs.find((t) => t.type === 'page' && t.url.includes('yuanbao.tencent.com'));
  if (!page) throw new Error(`无法打开元宝调试页（port=${port}），请检查 Chrome 是否可启动或端口是否被占用`);
  return page;
}

function connectCDP(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let id = 0;
    const pending = new Map();
    ws.onopen = () => resolve({
      evaluate: (expression) => new Promise((res, rej) => {
        const mid = ++id;
        pending.set(mid, { res, rej });
        ws.send(JSON.stringify({
          id: mid,
          method: 'Runtime.evaluate',
          params: { expression, awaitPromise: true, returnByValue: true, userGesture: true },
        }));
      }),
      close: () => ws.close(),
    });
    ws.onerror = reject;
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.result?.exceptionDetails) rej(new Error(JSON.stringify(msg.result.exceptionDetails)));
        else res(msg.result?.result?.value);
      }
    };
  });
}

async function parseViaYuanbao(cdp, sphUrl) {
  const expr = `(async()=>{const r=await fetch("/api/weixin/get_parse_result",{method:"POST",`
    + `headers:{"Content-Type":"application/json"},body:JSON.stringify({type:"video_channel_url",`
    + `url:${JSON.stringify(sphUrl)},scene:1}),credentials:"include"});return await r.json()})()`;
  let lastRes;
  for (let attempt = 1; attempt <= 2; attempt++) {
    const res = await cdp.evaluate(expr);
    lastRes = res;
    if (res?.code === 0 && res?.data?.playable_url) return res.data;
    if (attempt < 2) await sleep(1500);
  }
  throw new Error(`元宝解析失败: ${JSON.stringify(lastRes)}`);
}

function safeName(desc, sphId) {
  const base = String(desc || '视频号视频').split(/[#\n]/)[0]
    .replace(/[\\/:*?"<>|，。！？、\s]+/g, '').slice(0, 40) || '视频号视频';
  return `${base}_${sphId}.mp4`;
}

async function downloadOne(cdp, sphUrl) {
  const sphId = sphUrl.split('/sph/')[1]?.split(/[?&#]/)[0] || 'unknown';
  const parsed = await parseViaYuanbao(cdp, sphUrl);
  const playable = parsed.playable_url;
  const q = Object.fromEntries(new URL(playable).searchParams);
  if (!q.token || !q.eid) throw new Error('playable_url 缺少 token/eid');

  const fr = await fetch('https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'User-Agent': UA,
      Referer: playable,
      Origin: 'https://channels.weixin.qq.com',
    },
    body: JSON.stringify({ baseReq: { generalToken: q.token }, exportId: q.eid }),
  });
  const info = await fr.json();
  const feed = info?.data?.feedInfo;
  const videoUrl = feed?.h264VideoInfo?.videoUrl || feed?.videoUrl;
  if (!videoUrl) throw new Error(`get_feed_info 无视频直链: ${JSON.stringify(info).slice(0, 300)}`);

  const desc = feed.description || parsed.desc || '';
  const out = path.join(outDir, safeName(desc, sphId));
  const vr = await fetch(videoUrl, { headers: { 'User-Agent': UA, Referer: 'https://channels.weixin.qq.com/' } });
  if (!vr.ok) throw new Error(`视频下载失败 HTTP ${vr.status}`);
  const buf = Buffer.from(await vr.arrayBuffer());
  if (!buf.subarray(4, 8).toString().includes('ftyp')) throw new Error('下载内容不是 MP4');
  fs.writeFileSync(out, buf);
  console.log(`[ok] ${out}  ${(buf.length / 1048576).toFixed(2)} MB  ${desc}`);
  if (emitJson) {
    console.log('RESULT_JSON:' + JSON.stringify({
      sph_id: sphId,
      source_url: sphUrl,
      path: out,
      size_bytes: buf.length,
      author: parsed.author || '',
      desc,
      cover_url: parsed.cover_url || feed.coverUrl || '',
    }));
  }
}

const page = await ensureBrowser();
const cdp = await connectCDP(page.webSocketDebuggerUrl);
let failed = 0;
for (const u of urls) {
  try { await downloadOne(cdp, u); }
  catch (e) { failed++; console.error(`[fail] ${u}: ${e.message}`); }
}
cdp.close();
process.exit(failed ? 1 : 0);
