import {execFile} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {readFile,writeFile,rename,rm} from 'node:fs/promises';
import path from 'node:path';
import {promisify} from 'node:util';

const run=promisify(execFile);
const uuid=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

// DPAPI 由 Windows 绑定到本机。磁盘仅保存密文，内容是中继签认的公开设备 ID。
async function protect(operation,value) {
  const expression=operation==='seal'
    ? '$bytes=[Text.Encoding]::UTF8.GetBytes($env:FP_LOCAL_BINDING_INPUT); [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect($bytes,$null,$scope))'
    : '$bytes=[Convert]::FromBase64String($env:FP_LOCAL_BINDING_INPUT); [Text.Encoding]::UTF8.GetString([Security.Cryptography.ProtectedData]::Unprotect($bytes,$null,$scope))';
  const script="$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Security; $scope=[Security.Cryptography.DataProtectionScope]::LocalMachine; "+expression;
  const shell=path.join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0','powershell.exe');
  const result=await run(shell,['-NoProfile','-NonInteractive','-Command',script],
    {windowsHide:true,timeout:8000,maxBuffer:16384,env:{...process.env,FP_LOCAL_BINDING_INPUT:value}});
  return result.stdout.trim();
}

export function createMachineAccount(dir) {
  const file=path.join(dir,'device-account.dpapi');
  let verified='',verifiedId='';
  async function matches(id) {
    if (!uuid.test(id || '')) return false;
    let sealed;
    try { sealed=await readFile(file,'utf8'); }
    catch (error) { if (error.code==='ENOENT') return false; throw error; }
    if (sealed===verified && verified) return verifiedId===id;
    if (!sealed || sealed.length>8192 || !/^[A-Za-z0-9+/=]+$/.test(sealed)) return false;
    try { verifiedId=await protect('open',sealed); verified=sealed; }
    catch { return false; }
    return verifiedId===id;
  }
  return {matches,async save(id) {
    if (!uuid.test(id || '')) throw Error('设备编号无效。');
    if (await matches(id)) return;
    const sealed=await protect('seal',id);
    const temp=file+'.'+randomUUID();
    try {
      await writeFile(temp,sealed,{flag:'wx',mode:0o600});
      await rename(temp,file);
      verified=sealed; verifiedId=id;
    } finally { await rm(temp,{force:true}); }
  }};
}
