// Migrated from py/core/storage.py. Runtime is Node.js only.
import * as __rt from "../../../compat/runtime.js";
import * as __m0 from "./encoding.js";
const __file__ = __rt.sourcePath("py/core/storage.py");
export let Path, Storage, contextmanager, encode, sqlite3;
sqlite3 = __rt.modules["sqlite3"];
Path = __rt.attr(__rt.modules["pathlib"], "Path");
contextmanager = __rt.attr(__rt.modules["contextlib"], "contextmanager");
encode = __rt.attr(__m0, "encode");
Storage = __rt.cls("Storage", [], { "__init__": __rt.fn("__init__", { names: ["self", "database", "registry"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self, database, registry) {
        let db, game, version;
        __rt.setattr(self, "database", __rt.call(__rt.b["str"], [__rt.call(__rt.attr(__rt.call(Path, [database], __rt.kw([])), "resolve"), [], __rt.kw([]))], __rt.kw([])));
        __rt.call(__rt.attr(__rt.attr(__rt.call(Path, [__rt.attr(self, "database")], __rt.kw([])), "parent"), "mkdir"), [], __rt.kw([["parents", true], ["exist_ok", true]]));
        __rt.setattr(self, "registry", registry);
        {
            const __t1 = __rt.context(__rt.call(__rt.attr(self, "connection"), [], __rt.kw([])));
            let __t3 = false;
            db = __t1.value;
            try {
                __rt.call(__rt.attr(db, "execute"), ["PRAGMA journal_mode=WAL"], __rt.kw([]));
                version = __rt.item(__rt.call(__rt.attr(__rt.call(__rt.attr(db, "execute"), ["PRAGMA user_version"], __rt.kw([])), "fetchone"), [], __rt.kw([])), 0);
                if (__rt.truth(__rt.compare(["NotIn"], [() => version, () => __rt.tuple([0, 1])]))) {
                    throw __rt.call(__rt.b["RuntimeError"], [("Unsupported database version: " + __rt.format(version, "", -1))], __rt.kw([]));
                }
                __rt.call(__rt.attr(db, "executescript"), ["\n                CREATE TABLE IF NOT EXISTS players (\n                    id TEXT PRIMARY KEY, balance_minor INTEGER NOT NULL CHECK(balance_minor >= 0),\n                    created_at INTEGER NOT NULL);\n                CREATE TABLE IF NOT EXISTS sessions (\n                    token_hash TEXT PRIMARY KEY, player_id TEXT NOT NULL REFERENCES players(id),\n                    expires_at INTEGER NOT NULL);\n                CREATE TABLE IF NOT EXISTS game_states (\n                    player_id TEXT NOT NULL REFERENCES players(id), game_id TEXT NOT NULL,\n                    state_json TEXT NOT NULL, PRIMARY KEY(player_id,game_id));\n                CREATE TABLE IF NOT EXISTS rulesets (\n                    game_id TEXT NOT NULL, ruleset_id TEXT NOT NULL, config_json TEXT NOT NULL,\n                    PRIMARY KEY(game_id,ruleset_id));\n                CREATE TABLE IF NOT EXISTS spins (\n                    id INTEGER PRIMARY KEY AUTOINCREMENT, player_id TEXT NOT NULL REFERENCES players(id),\n                    game_id TEXT NOT NULL, round_id TEXT NOT NULL, request_key TEXT NOT NULL,\n                    request_json TEXT NOT NULL, response_json TEXT NOT NULL, state_json TEXT NOT NULL,\n                    ruleset_id TEXT NOT NULL, created_at INTEGER NOT NULL,\n                    UNIQUE(player_id,game_id,request_key));\n                CREATE TABLE IF NOT EXISTS ledger (\n                    id INTEGER PRIMARY KEY AUTOINCREMENT, player_id TEXT NOT NULL REFERENCES players(id),\n                    spin_id INTEGER UNIQUE REFERENCES spins(id), kind TEXT NOT NULL,\n                    debit_minor INTEGER NOT NULL CHECK(debit_minor >= 0),\n                    credit_minor INTEGER NOT NULL CHECK(credit_minor >= 0),\n                    balance_before INTEGER NOT NULL, balance_after INTEGER NOT NULL CHECK(balance_after >= 0),\n                    created_at INTEGER NOT NULL,\n                    CHECK(balance_after = balance_before - debit_minor + credit_minor));\n                CREATE INDEX IF NOT EXISTS ledger_player ON ledger(player_id,id);\n                CREATE INDEX IF NOT EXISTS spins_player ON spins(player_id,id);\n                PRAGMA user_version=1;\n            "], __rt.kw([]));
                for (const __t4 of __rt.iter(__rt.call(__rt.attr(__rt.attr(self, "registry"), "games"), [], __rt.kw([])))) {
                    game = __t4;
                    __rt.call(__rt.attr(db, "execute"), ["INSERT OR IGNORE INTO rulesets VALUES (?,?,?)", __rt.tuple([__rt.attr(game, "game_id"), __rt.attr(game, "ruleset_id"), __rt.call(encode, [__rt.attr(game, "config")], __rt.kw([]))])], __rt.kw([]));
                }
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
    }), "connection": __rt.call(contextmanager, [__rt.fn("connection", { names: ["self", "transaction"], kwonly: [], defaults: { "transaction": false }, vararg: null, kwarg: null }, function* (self, transaction) {
            let db;
            db = __rt.call(__rt.attr(sqlite3, "connect"), [__rt.attr(self, "database")], __rt.kw([["isolation_level", null], ["timeout", 15]]));
            __rt.setattr(db, "row_factory", __rt.attr(sqlite3, "Row"));
            __rt.call(__rt.attr(db, "execute"), ["PRAGMA foreign_keys=ON"], __rt.kw([]));
            __rt.call(__rt.attr(db, "execute"), ["PRAGMA synchronous=FULL"], __rt.kw([]));
            try {
                if (__rt.truth(transaction)) {
                    __rt.call(__rt.attr(db, "execute"), ["BEGIN IMMEDIATE"], __rt.kw([]));
                }
                (yield db);
                if (__rt.truth(transaction)) {
                    __rt.call(__rt.attr(db, "commit"), [], __rt.kw([]));
                }
            }
            catch (__t5) {
                if (__rt.matches(__t5, __rt.b["BaseException"])) {
                    if (__rt.truth(transaction)) {
                        __rt.call(__rt.attr(db, "rollback"), [], __rt.kw([]));
                    }
                    throw __t5;
                }
                else {
                    throw __t5;
                }
            }
            finally {
                __rt.call(__rt.attr(db, "close"), [], __rt.kw([]));
            }
            return null;
        })]) });
