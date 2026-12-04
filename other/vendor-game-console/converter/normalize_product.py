"""将一款已登记的旧后缀目录归并到固定目录。只操作已核对的任务和文件。"""
import argparse
from pathlib import Path
import sqlite3
from uuid import uuid4

from product_store import canonical, child, describe, directory, identity, lock, version_path, write


def normalize(root,db,game_id):
    with lock(root) as repo:
        if (repo/'pending.json').exists():
            raise ValueError('先恢复未完成的合并')
        moves=[]
        db.execute('BEGIN IMMEDIATE')
        try:
            rows=db.execute("""SELECT id,output,delivery_sha256 FROM conversion_jobs
                WHERE status='success' AND game_id=? ORDER BY id DESC""",(game_id,)).fetchall()
            if not rows or db.execute("SELECT 1 FROM conversion_jobs WHERE game_id=? AND status='running'",(game_id,)).fetchone():
                raise ValueError('该款没有成功任务或仍在转换')
            if db.execute("""SELECT 1 FROM gtt_publications p JOIN conversion_jobs c ON c.id=p.conversion_id
                    WHERE c.game_id=? AND p.status IN ('queued','running')""",(game_id,)).fetchone():
                raise ValueError('该款仍在发布')
            found={}
            for job,stored,sha in rows:
                parts=stored.split('/')
                if len(parts)!=3 or parts[:2]!=['completed','FP']:
                    raise ValueError('任务路径不属于 FP 成品目录')
                path=child(root/'FP',parts[2])
                if not path.exists() or describe(path)['hash']!=sha:
                    path=version_path(repo,sha)
                item=describe(path,True)
                if item['hash']!=sha or item['game']['id']!=game_id:
                    raise ValueError('任务和交付清单不匹配')
                if path.parent==root/'FP':
                    found.setdefault(path,{**item,'job':job})
            if not found or len({identity(x['game']) for x in found.values()})!=1:
                raise ValueError('无法唯一确认厂商和游戏编号')
            current=max(found.values(),key=lambda x:(x['rank'],x['job']))
            dest=canonical(root,current['game'])
            for path,item in found.items():
                if path==current['path']:
                    continue
                previous=version_path(repo,item['hash'])
                if previous.exists():
                    raise ValueError('旧目录与历史区重复，保留原件待核对')
                path.rename(previous)
                moves.append((path,previous))
            if current['path']!=dest:
                if dest.exists():
                    raise ValueError('固定目录已有其他文件')
                current['path'].rename(dest)
                moves.append((current['path'],dest))
            if describe(dest,True)['hash']!=current['hash']:
                raise ValueError('目录调整后清单变化')
            output='completed/FP/'+dest.name
            db.execute("UPDATE conversion_jobs SET output=? WHERE status='success' AND game_id=?",(output,game_id))
            if moves:
                write(directory(repo/'merges')/('normalize-'+uuid4().hex+'.json'),
                      dict(game=game_id,output=output,previous_jobs=rows,result=current['hash'],
                           moves=[[str(a),str(b)] for a,b in moves]))
            db.commit()
            return output
        except Exception:
            for old,new in reversed(moves):
                new.rename(old)
            db.rollback()
            raise


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('game_id')
    args=parser.parse_args()
    here=Path(__file__).resolve().parents[1]
    with sqlite3.connect((here/'instance/worklist/worklist.sqlite').as_uri()+'?mode=rw',uri=True) as db:
        print(normalize(here/'completed',db,args.game_id))
