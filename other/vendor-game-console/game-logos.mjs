import { createHash } from 'node:crypto';
import { lstatSync, readFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const defaultDirectory = fileURLToPath(new URL('./instance/game-logos/', import.meta.url));
const magic = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
const prefix = '/api/game-logos/';

export function createGameLogos(directory = defaultDirectory) {
  const packaged = directory === defaultDirectory
    ? createGameLogos(fileURLToPath(new URL('./cover-materials/catalog/',import.meta.url))) : null;
  let entries = new Map(), lastRevision;
  const indexPath = join(directory, 'index.json');
  function load(target, records, pattern, scope) {
    for (const [id, entry] of Object.entries(records || {})) {
      if (!pattern.test(id) || !entry || !/^[a-f0-9]{64}$/.test(entry.sha256)) continue;
      if (!Number.isSafeInteger(entry.bytes) || entry.bytes <= 32 || entry.bytes > 12 * 1024 * 1024) continue;
      const path = join(directory, entry.sha256 + '.png');
      const info = lstatSync(path, { throwIfNoEntry: false });
      if (info?.isFile() && info.size === entry.bytes) target.set(scope+id, { ...entry, path });
    }
  }
  function refresh() {
    try {
      const stat = lstatSync(indexPath, {throwIfNoEntry:false, bigint:true});
      if (!stat?.isFile()) return false;
      const revision = [stat.ino, stat.mtimeNs, stat.size].join('/');
      if (revision === lastRevision) return false;
      const index = JSON.parse(readFileSync(indexPath, 'utf8'));
      if (index.version !== 1 || !index.games || typeof index.games !== 'object') return false;
      const next = new Map();
      load(next,index.games,/^tes-[0-9]+$/,'');
      load(next,index.brands,/^[A-Z0-9][A-Z0-9_-]{0,31}$/,'brand/');
      entries = next;
      lastRevision = revision;
      return true;
    } catch (error) {
      if (error.code !== 'ENOENT') console.warn('本机游戏封面索引未能载入。');
      return false;
    }
  }
  refresh();
  return {
    refresh,
    urlFor(id) {
      return entries.has(id) ? prefix + id + '.png' : packaged?.urlFor(id) || null;
    },
    urlForBrand(brand) {
      return entries.has('brand/'+brand) ? prefix+'brand/'+brand+'.png' : packaged?.urlForBrand(brand) || null;
    },
    async serve(req, res) {
      const path = req.url.split('?', 1)[0];
      if (!path.startsWith(prefix)) return false;
      const id = /^\/api\/game-logos\/(tes-\d+|brand\/[A-Z0-9][A-Z0-9_-]{0,31})\.png$/.exec(path)?.[1];
      const entry = entries.get(id);
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.writeHead(405, { Allow: 'GET, HEAD' }).end();
      } else if (!entry) {
        if (packaged) return packaged.serve(req,res);
        res.writeHead(404, { 'Cache-Control': 'no-store' }).end();
      } else {
        try {
          const png = await readFile(entry.path);
          if (!png.subarray(0, 8).equals(magic) || png[28] !== 1 || png.length !== entry.bytes ||
              createHash('sha256').update(png).digest('hex') !== entry.sha256) throw new Error('封面文件校验失败');
          const headers = { ETag: '"' + entry.sha256 + '"', 'Cache-Control': 'private, no-cache',
            'X-Content-Type-Options': 'nosniff' };
          if (req.headers['if-none-match'] === headers.ETag) {
            res.writeHead(304, headers).end();
          } else {
            res.writeHead(200, { ...headers, 'Content-Type': 'image/png', 'Content-Length': png.length })
              .end(req.method === 'HEAD' ? undefined : png);
          }
        } catch {
          res.writeHead(503, { 'Cache-Control': 'no-store' }).end();
        }
      }
      return true;
    },
  };
}
