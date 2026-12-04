import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { createGameLogos } from './game-logos.mjs';

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAMAAAAECAYAAAE8KrWRAAAAGklEQVR4XmOonXZpPwOcgDOYGEAAJoQQgQIAzYkVJRXSUAYAAAAASUVORK5CYII=', 'base64');
const sha256 = createHash('sha256').update(png).digest('hex');
const url = '/api/game-logos/tes-108.png';

async function request(logos, url, method = 'GET', headers = {}) {
  const response = {
    writeHead(status, headers) { Object.assign(this, { status, headers }); return this; },
    end(body) { this.body = body; },
  };
  response.handled = await logos.serve({ method, headers, url }, response);
  return response;
}

test('只提供索引中已经核验的交错 PNG，并支持缓存校验、HEAD 和缺图', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'fp-logo-test-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  writeFileSync(join(dir, sha256 + '.png'), png);
  writeFileSync(join(dir, 'index.json'), JSON.stringify({ version: 1, games: {
    'tes-108': { sha256, bytes: png.length },
    'tes-109': { sha256: '0'.repeat(64), bytes: png.length },
    'tes-110': { sha256: '../outside', bytes: png.length },
  },brands:{PG:{sha256,bytes:png.length}} }));
  const logos = createGameLogos(dir);
  assert.equal(logos.urlFor('tes-108'), url);
  assert.equal(logos.urlFor('tes-109'), null);
  assert.equal(logos.urlForBrand('PG'), '/api/game-logos/brand/PG.png');
  assert.equal((await request(logos,logos.urlForBrand('PG'))).status,200);
  assert.equal(logos.urlForBrand('unknown'),null);
  assert.equal(logos.urlFor('tes-110'), null);
  const get = await request(logos, url);
  assert.equal(get.status, 200);
  assert.equal(get.headers['Content-Type'], 'image/png');
  assert.equal(get.body[28], 1);
  assert.deepEqual(get.body, png);
  assert.equal((await request(logos, url, 'HEAD')).body, undefined);
  assert.equal((await request(logos, url, 'GET', { 'if-none-match': get.headers.ETag })).status, 304);
  assert.equal((await request(logos, url, 'POST')).status, 405);
  assert.equal((await request(logos, '/api/game-logos/tes-109.png')).status, 404);
  assert.equal((await request(logos, '/api/game-logos/../other.png')).status, 404);
  assert.equal((await request(logos, '/api/catalog')).handled, false);
  writeFileSync(join(dir, 'index.json'), JSON.stringify({version:1,games:{'tes-108':{sha256,bytes:png.length},'tes-207':{sha256,bytes:png.length}}}));
  assert.equal(logos.refresh(),true);
  assert.equal(logos.urlFor('tes-207'),'/api/game-logos/tes-207.png');
  assert.equal(logos.urlForBrand('PG'),null);
  assert.equal(logos.refresh(),false);
  const broken = Buffer.from(png);
  broken[28] = 0;
  writeFileSync(join(dir, sha256 + '.png'), broken);
  assert.equal((await request(logos, url)).status, 503);
});
