#!/usr/bin/env node
// 本地登录态解密助手（仅本机运行，零第三方依赖）
// 通过 WorkBuddy 自带 Electron 原生绑定获取 at-rest 密钥，解密登录态中的加密信封。
// 用法: node wb_decrypt.mjs --refresh   (或 --access / --all)
// 输出: JSON 到 stdout；密钥与明文令牌不会写入任何日志或文件。

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import { execFileSync } from 'node:child_process';

function authCandidates() {
  const out = [
    path.join(os.homedir(), '.workbuddy', 'auth', 'workbuddy-desktop.info'),
  ];
  for (const base of [process.env.LOCALAPPDATA, process.env.APPDATA]) {
    if (base) out.push(path.join(base, 'CodeBuddyExtension', 'Data', 'Public', 'auth', 'workbuddy-desktop.info'));
  }
  out.push(path.join(os.homedir(), 'Library', 'Application Support', 'CodeBuddyExtension', 'Data', 'Public', 'auth', 'workbuddy-desktop.info'));
  out.push(path.join(os.homedir(), '.config', 'CodeBuddyExtension', 'Data', 'Public', 'auth', 'workbuddy-desktop.info'));
  return out.filter((p, i) => out.indexOf(p) === i && fs.existsSync(p));
}

function electronCandidates() {
  const env = process.env.WORKBUDDY_EXE;
  if (env && fs.existsSync(env)) return [env];
  const dirs = [
    process.env.WORKBUDDY_HOME,
    process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'Programs', 'WorkBuddy'),
    'D:/Program Files/WorkBuddyAI',
    'E:/Program Files/WorkBuddyAI',
    'C:/Program Files/WorkBuddyAI',
    'C:/Program Files/WorkBuddy',
    '/Applications/WorkBuddy.app/Contents/MacOS',
  ].filter(Boolean);
  const names = process.platform === 'win32'
    ? ['WorkBuddy-app.exe', 'WorkBuddy.exe']
    : ['WorkBuddy'];
  // 优先 versions/<version>/ 下的 Electron 主程序，再兜底根目录启动器；绝不写死版本号
  const scored = [];
  for (const d of dirs) {
    if (!fs.existsSync(d)) continue;
    const versionsDir = path.join(d, 'versions');
    const searchRoots = [d];
    if (fs.existsSync(versionsDir)) {
      for (const v of fs.readdirSync(versionsDir).sort().reverse()) {
        searchRoots.push(path.join(versionsDir, v));
      }
    }
    for (const [rootIdx, root] of searchRoots.entries()) {
      for (const [nameIdx, name] of names.entries()) {
        const p = path.join(root, name);
        if (fs.existsSync(p)) scored.push({ p, rank: nameIdx * 10 + rootIdx });
      }
    }
  }
  scored.sort((a, b) => a.rank - b.rank);
  return [...new Set(scored.map(x => x.p))];
}

function encLp(s) {
  const b = Buffer.from(s, 'utf8');
  const h = Buffer.alloc(4);
  h.writeUInt32BE(b.length);
  return Buffer.concat([h, b]);
}

function fieldAad(keyId, suite) {
  const h = Buffer.alloc(4);
  h.writeUInt32BE(suite);
  return Buffer.concat([
    Buffer.from('WB-AAD\0', 'ascii'), Buffer.from([1]),
    encLp('WBEV1'), encLp('sym-v1'), h, encLp(keyId),
    Buffer.from([2]), Buffer.from([0]), Buffer.from([0]),
  ]);
}

function deriveKey(atRestSecretKey) {
  const key = crypto.createHash('sha256').update(atRestSecretKey, 'utf8').digest();
  const keyId = crypto.createHash('sha256').update(key).digest('hex').slice(0, 16);
  return { key, keyId };
}

function decryptField(wrapper, key, keyId) {
  if (typeof wrapper === 'string') return wrapper; // 旧版明文登录态
  if (!wrapper || wrapper.$wbEncrypted !== 1 || !wrapper.envelope) {
    throw new Error('登录态字段格式异常（既非明文也非加密信封）');
  }
  const o = JSON.parse(Buffer.from(wrapper.envelope, 'base64').toString('utf8'));
  if (o.keyId !== keyId) throw new Error(`信封 keyId 不匹配: ${o.keyId} != ${keyId}`);
  const d = crypto.createDecipheriv('aes-256-gcm', key, Buffer.from(o.nonce, 'base64'), { authTagLength: 16 });
  d.setAAD(fieldAad(o.keyId, o.suite));
  d.setAuthTag(Buffer.from(o.authTag, 'base64'));
  return Buffer.concat([d.update(Buffer.from(o.ciphertext, 'base64')), d.final()]).toString('utf8');
}

function readAtRestSecret(exe) {
  const tmp = path.join(os.tmpdir(), `wb-key-${process.pid}-${crypto.randomBytes(4).toString('hex')}.js`);
  fs.writeFileSync(tmp, "process.stdout.write(process._linkedBinding('electron_browser_workbuddy_storage').loggerGet());\n", 'utf8');
  try {
    const out = execFileSync(exe, [tmp], {
      env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
      encoding: 'utf8',
      timeout: 20000,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    const parsed = JSON.parse(out.trim());
    if (!parsed.atRestSecretKey) throw new Error('原生绑定返回值缺少 atRestSecretKey');
    return parsed.atRestSecretKey;
  } finally {
    try { fs.unlinkSync(tmp); } catch {}
  }
}

function main() {
  const args = process.argv.slice(2);
  const want = args.includes('--all') ? ['refreshToken', 'accessToken']
    : args.includes('--access') ? ['accessToken'] : ['refreshToken'];

  const authPath = authCandidates()[0];
  if (!authPath) throw new Error('未找到本机登录态文件，请先登录 WorkBuddy 桌面端');
  const authData = JSON.parse(fs.readFileSync(authPath, 'utf8'));
  const auth = authData.auth || {};
  const exe = electronCandidates()[0];
  if (!exe) throw new Error('未找到 WorkBuddy 可执行文件，可设置 WORKBUDDY_EXE 指定');

  const { key, keyId } = deriveKey(readAtRestSecret(exe));
  const out = {
    auth_path: authPath,
    key_id: keyId,
    domain: auth.domain || 'www.workbuddy.cn',
    uid: (authData.account || {}).uid || '',
    refresh_expires_at: auth.refreshExpiresAt || null,
  };
  for (const field of want) {
    const raw = auth[field];
    if (!raw) throw new Error(`登录态缺少 ${field}`);
    out[field] = decryptField(raw, key, keyId);
  }
  process.stdout.write(JSON.stringify(out));
}

try {
  main();
} catch (e) {
  process.stderr.write(`[wb_decrypt] ${e.message}\n`);
  process.exit(1);
}
