"""缺失末笔付费响应时的同窗恢复边界。"""
from pathlib import Path
import sqlite3
import tempfile
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"converter/lib"))
from fp_spin_settlement import _paid_tail_receipt


class PaidTail(unittest.TestCase):
    def test_independent_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "instance/wallet/tes-test-wallet.sqlite"
            ledger.parent.mkdir(parents=True)
            db = sqlite3.connect(ledger)
            self.addCleanup(db.close)
            db.executescript("""
                create table wallets(window_id,game_id,player_name,closed_at);
                create table receipts(game_id,player_name,bet_id,parent_bet_id,bet_units,win_units,balance_after,updated_at);
                insert into wallets values ('w','107','a',null);
                insert into receipts values ('107','a','11','11',20000,0,80000,1000);
                insert into receipts values ('107','a','12','12',20000,0,60000,3000);
            """)
            folder = root / "game/fp/.fp-pending/b"
            identity = dict(batch_id="b",window_id="w",game_id="tes-107")
            prev = dict(sid="11",psid="11",st=1,nst=1,tb=2,tw=0,blb=10,blab=8,bl=8)
            last = dict(prev,sid="12",psid="12",blb=8,blab=6,bl=6)
            def valid(step=last, who=identity):
                return _paid_tail_receipt(folder,who,dict(started="1970-01-01T00:00:02+00:00"),
                                          dict(started="1970-01-01T00:00:04+00:00"),prev,step)
            self.assertTrue(valid())
            for change in (dict(psid="11"),dict(nst=4),dict(bl=7),dict(blb=9),dict(tw=1),dict(tb=0)):
                self.assertFalse(valid(dict(last,**change)))
            self.assertFalse(valid(who=dict(identity,window_id="other")))
            self.assertFalse(valid(who=dict(identity,batch_id="other")))
            for sql in ("update receipts set updated_at=6000 where bet_id='12'",
                        "update wallets set closed_at=4000",
                        "insert into receipts select * from receipts where bet_id='12'"):
                db.execute(sql)
                db.commit()
                self.assertFalse(valid())
                if sql.startswith("update receipts"):
                    db.execute("update receipts set updated_at=3000 where bet_id='12'")
                elif sql.startswith("update wallets"):
                    db.execute("update wallets set closed_at=null")
            db.close()
