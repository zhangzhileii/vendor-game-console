// Migrated from py/core/sessions.py. Runtime is Node.js only.
import * as __rt from "../../../compat/runtime.js";
const __file__ = __rt.sourcePath("py/core/sessions.py");
export let ServiceError, Sessions, hashlib, secrets, time, uuid;
hashlib = __rt.modules["hashlib"];
secrets = __rt.modules["secrets"];
time = __rt.modules["time"];
uuid = __rt.modules["uuid"];
ServiceError = __rt.attr(__rt.modules["py.core.contracts"], "ServiceError");
Sessions = __rt.cls("Sessions", [], { "__init__": __rt.fn("__init__", { names: ["self", "store", "minor_unit"], kwonly: [], defaults: { "minor_unit": 100 }, vararg: null, kwarg: null }, function (self, store, minor_unit) {
        let db, old_unit, row;
        __rt.setattr(self, "store", store);
        if (__rt.truth(__rt.compare(["NotIn"], [() => minor_unit, () => __rt.tuple([100, 10000])]))) {
            throw __rt.call(__rt.b["ValueError"], ["Unsupported monetary precision"], __rt.kw([]));
        }
        __rt.setattr(self, "minor_unit", minor_unit);
        __rt.setattr(self, "initial_credit", __rt.bin("Mult", 2000, minor_unit));
        {
            const __t1 = __rt.context(__rt.call(__rt.attr(store, "connection"), [true], __rt.kw([])));
            let __t3 = false;
            db = __t1.value;
            try {
                __rt.call(__rt.attr(db, "execute"), ["CREATE TABLE IF NOT EXISTS wallet_settings (name TEXT PRIMARY KEY, value INTEGER NOT NULL)"], __rt.kw([]));
                row = __rt.call(__rt.attr(__rt.call(__rt.attr(db, "execute"), ["SELECT value FROM wallet_settings WHERE name='minor_unit'"], __rt.kw([])), "fetchone"), [], __rt.kw([]));
                old_unit = (__rt.truth(row) ? __rt.item(row, 0) : (__rt.truth(__rt.call(__rt.attr(__rt.call(__rt.attr(db, "execute"), ["SELECT 1 FROM players LIMIT 1"], __rt.kw([])), "fetchone"), [], __rt.kw([]))) ? 100 : minor_unit));
                if (__rt.truth(__rt.compare(["NotEq"], [() => old_unit, () => minor_unit]))) {
                    throw __rt.call(__rt.b["ValueError"], ["Database wallet precision does not match the selected games"], __rt.kw([]));
                }
                __rt.call(__rt.attr(db, "execute"), ["INSERT OR IGNORE INTO wallet_settings VALUES ('minor_unit',?)", __rt.tuple([minor_unit])], __rt.kw([]));
            }
            catch (__t2) {
                __t3 = true;
                if (!__t1.exit(__t2))
                    throw __t2;
            }
            finally {
                if (!__t3)
                    __t1.exit(null);
            }
        }
        return null;
    }), "_token_hash": __rt.call(__rt.b["staticmethod"], [__rt.fn("_token_hash", { names: ["token"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (token) {
            if (__rt.truth(__rt.or_(() => __rt.unary("Not", __rt.call(__rt.b["isinstance"], [token, __rt.b["str"]], __rt.kw([]))), () => __rt.unary("Not", __rt.compare(["LtE", "LtE"], [() => 1, () => __rt.call(__rt.b["len"], [token], __rt.kw([])), () => 256]))))) {
                throw __rt.call(ServiceError, ["SESSION_INVALID", "A valid local session is required.", 401], __rt.kw([]));
            }
            return __rt.call(__rt.attr(__rt.call(__rt.attr(hashlib, "sha256"), [__rt.call(__rt.attr(token, "encode"), [], __rt.kw([]))], __rt.kw([])), "hexdigest"), [], __rt.kw([]));
            return null;
        })]), "_player": __rt.fn("_player", { names: ["self", "db", "token"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self, db, token) {
        let row;
        row = __rt.call(__rt.attr(__rt.call(__rt.attr(db, "execute"), ["SELECT p.* FROM sessions s JOIN players p ON p.id=s.player_id\n                            WHERE s.token_hash=? AND s.expires_at>?", __rt.tuple([__rt.call(__rt.attr(self, "_token_hash"), [token], __rt.kw([])), __rt.call(__rt.b["int"], [__rt.call(__rt.attr(time, "time"), [], __rt.kw([]))], __rt.kw([]))])], __rt.kw([])), "fetchone"), [], __rt.kw([]));
        if (__rt.truth(__rt.compare(["Is"], [() => row, () => null]))) {
            throw __rt.call(ServiceError, ["SESSION_INVALID", "Session is missing or expired.", 401], __rt.kw([]));
        }
        return row;
        return null;
    }), "_create_player": __rt.fn("_create_player", { names: ["self", "db", "player_id"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self, db, player_id) {
        let now;
        now = __rt.call(__rt.b["int"], [__rt.call(__rt.attr(time, "time"), [], __rt.kw([]))], __rt.kw([]));
        __rt.call(__rt.attr(db, "execute"), ["INSERT INTO players VALUES (?,?,?)", __rt.tuple([player_id, __rt.attr(self, "initial_credit"), now])], __rt.kw([]));
        __rt.call(__rt.attr(db, "execute"), ["INSERT INTO ledger(player_id,kind,debit_minor,credit_minor,balance_before,balance_after,created_at)\n                      VALUES (?,'initial_credit',0,?,0,?,?)", __rt.tuple([player_id, __rt.attr(self, "initial_credit"), __rt.attr(self, "initial_credit"), now])], __rt.kw([]));
        return null;
    }), "create_session": __rt.fn("create_session", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) {
        let db, expiry, player_id, token;
        {
            const __t4 = Array.from(__rt.iter(__rt.tuple([__rt.attr(__rt.call(__rt.attr(uuid, "uuid4"), [], __rt.kw([])), "hex"), __rt.call(__rt.attr(secrets, "token_urlsafe"), [32], __rt.kw([]))])));
            player_id = __t4[0];
            token = __t4[1];
        }
        expiry = __rt.bin("Add", __rt.call(__rt.b["int"], [__rt.call(__rt.attr(time, "time"), [], __rt.kw([]))], __rt.kw([])), 86400);
        {
            const __t5 = __rt.context(__rt.call(__rt.attr(__rt.attr(self, "store"), "connection"), [true], __rt.kw([])));
            let __t7 = false;
            db = __t5.value;
            try {
                __rt.call(__rt.attr(self, "_create_player"), [db, player_id], __rt.kw([]));
                __rt.call(__rt.attr(db, "execute"), ["INSERT INTO sessions VALUES (?,?,?)", __rt.tuple([__rt.call(__rt.attr(self, "_token_hash"), [token], __rt.kw([])), player_id, expiry])], __rt.kw([]));
            }
            catch (__t6) {
                __t7 = true;
                if (!__t5.exit(__t6))
                    throw __t6;
            }
            finally {
                if (!__t7)
                    __t5.exit(null);
            }
        }
        return __rt.dict([["player_id", player_id], ["token", token], ["expires_at", expiry], ["balance_minor", __rt.attr(self, "initial_credit")], ["currency", "DEMO"], ["minor_unit", __rt.attr(self, "minor_unit")]]);
        return null;
    }), "ensure_local_demo": __rt.fn("ensure_local_demo", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) {
        let db;
        {
            const __t8 = __rt.context(__rt.call(__rt.attr(__rt.attr(self, "store"), "connection"), [true], __rt.kw([])));
            let __t10 = false;
            db = __t8.value;
            try {
                if (__rt.truth(__rt.compare(["Is"], [() => __rt.call(__rt.attr(__rt.call(__rt.attr(db, "execute"), ["SELECT 1 FROM players WHERE id='local-demo'"], __rt.kw([])), "fetchone"), [], __rt.kw([])), () => null]))) {
                    __rt.call(__rt.attr(self, "_create_player"), [db, "local-demo"], __rt.kw([]));
                }
                __rt.call(__rt.attr(db, "execute"), ["INSERT OR REPLACE INTO sessions VALUES (?,?,?)", __rt.tuple([__rt.call(__rt.attr(self, "_token_hash"), ["local-demo-session"], __rt.kw([])), "local-demo", 253402300799])], __rt.kw([]));
            }
            catch (__t9) {
                __t10 = true;
                if (!__t8.exit(__t9))
                    throw __t9;
            }
            finally {
                if (!__t10)
                    __t8.exit(null);
            }
        }
        return null;
    }) });
