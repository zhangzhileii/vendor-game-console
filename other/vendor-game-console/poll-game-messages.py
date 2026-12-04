"""按工作台记录的开窗批次读取问题，输出 JSON 供值守按原票核实和领取。"""
from collections import defaultdict
import http.cookiejar
import json
from pathlib import Path
import sqlite3
import urllib.parse
import urllib.request


def poll(state, get):
    waves = get('/api/worklist')['queue']['collectionWaves']
    config = state / '自动开窗批次.json'
    restricted = config.exists()
    roots = {}
    if restricted:
        options = json.loads(config.read_bytes())
        roster = json.loads((state / options['名单']).read_bytes())['items']
        if options.get('候补名单'):
            roster += json.loads((state / options['候补名单']).read_bytes())['items']
        roots = {(item['game_id'], item['originalWindowTask']): None for item in roster}
    order = {}
    for wave in waves:
        for member in wave['members']:
            root = (member['gameId'], member['originalId'])
            if not restricted or root in roots:
                roots[root] = wave['id']
                order.setdefault((wave['id'], root[0]), len(order))
    for (game, _), batch in roots.items():
        order.setdefault((batch, game), len(order))

    # 与工作台按原票、窗位及退回窗位认领续票的口径一致。
    tickets = defaultdict(lambda: defaultdict(set))
    db = sqlite3.connect((state / 'worklist.sqlite').as_uri() + '?mode=ro', uri=True)
    try:
        for (game, root), batch in roots.items():
            rows = db.execute("""WITH RECURSIVE lineage(id) AS (
                SELECT batch_id FROM queue_items WHERE batch_id=? AND game_id=? AND phase<>'removed'
                UNION SELECT q.batch_id FROM queue_items q JOIN lineage l ON q.family=l.id
                    WHERE q.game_id=? AND q.phase<>'removed'
                UNION SELECT q.batch_id FROM lineage l JOIN queue_slots p ON p.batch_id=l.id
                    JOIN queue_slots s ON s.source_id=p.window_id OR s.returned_to=p.window_id
                    JOIN queue_items q ON q.batch_id=s.batch_id WHERE q.game_id=? AND q.phase<>'removed'
                ) SELECT id FROM lineage""", (root, game, game, game))
            for ticket, in rows:
                tickets[game][ticket].add(batch)
    finally:
        db.close()

    # 同一游戏可能有多张原票。同一消息只领取一次，并携带所有获准来源及相应批号。
    output = defaultdict(list)
    for game in dict.fromkeys(game for _, game in order):
        batch_order = [batch for batch, name in order if name == game]
        found = False
        after = 0
        while after is not None:
            page = get('/api/game-messages?' + urllib.parse.urlencode(dict(gameId=game, after=after)))
            for msg in page['messages']:
                sources = []
                included = set()
                for source in msg['sources']:
                    ids = [source.get('ticketId'), *(source.get('conversionFamilyIds') or [])]
                    batches = set().union(*(tickets[game].get(ticket, ()) for ticket in ids))
                    if not batches and restricted:
                        continue
                    if not batches:
                        batches.add(None)
                        if None not in batch_order:
                            batch_order.append(None)
                            order.setdefault((None, game), len(order))
                    included.update(batches)
                    sources.append(dict(source, batches=[b for b in batch_order if b in batches]))
                if not sources:
                    continue
                batches = [b for b in batch_order if b in included]
                batch = batches[0]
                # 兼容只读取 source 的调用方，代表来源须属于本行首个批次。
                primary = next(s for s in reversed(sources) if batch in s['batches'])
                output[batch, game].append(dict(batch=batch, batches=batches, game=game, messageId=msg['id'],
                    status=msg['status'], stage=msg['stage'], detail=msg['detail'], repairHint=msg['repairHint'],
                    repairNote=msg.get('repairNote'), version=msg.get('version'), code=msg.get('code'),
                    matchingSources=len(sources), totalSources=len(msg['sources']), source=primary, sources=sources))
                found = True
            after = page['nextAfter']
        if not found:
            batch = batch_order[0]
            output[batch, game].append(dict(batch=batch, game=game, outstanding=0))
    for key in order:
        yield from output[key]


def main():
    state = Path(__file__).resolve().parent / 'instance' / 'worklist'
    client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(path):
        with client.open('http://127.0.0.1:18118' + path, timeout=20) as response:
            return json.load(response)

    get('/api/catalog')
    for row in poll(state, get):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == '__main__':
    main()
