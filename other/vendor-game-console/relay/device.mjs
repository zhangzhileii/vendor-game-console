import {createHash,randomBytes} from 'node:crypto';
import {existsSync,mkdirSync,readFileSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';

export function deviceConfig(dir) {
  mkdirSync(dir,{recursive:true});
  const active=join(dir,'gtt-relay.private.json');
  const file=existsSync(active)?active:join(dir,'gtt-relay.pending.private.json');
  if (!existsSync(file)) {
    const record={origin:'https://capture.gttgames.com',key:randomBytes(32).toString('hex')};
    try { writeFileSync(file,JSON.stringify(record),{flag:'wx',mode:0o600}); }
    catch (error) { if (error.code!=='EEXIST') throw error; }
  }
  const config=JSON.parse(readFileSync(file,'utf8').replace(/^﻿/,''));
  if (!/^[a-f0-9]{64}$/.test(config.key)) throw Error('设备登记文件异常');
  return {...config,digest:createHash('sha256').update(config.key).digest('hex')};
}
