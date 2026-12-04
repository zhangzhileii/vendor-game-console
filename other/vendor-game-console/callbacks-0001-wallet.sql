CREATE TABLE merchant (
  id INTEGER PRIMARY KEY CHECK (id=1), operator_hash TEXT NOT NULL, currency TEXT NOT NULL
);
CREATE TABLE wallets (
  window_id TEXT PRIMARY KEY, game_id TEXT NOT NULL, player_name TEXT NOT NULL UNIQUE,
  salt TEXT NOT NULL, session_hash TEXT NOT NULL UNIQUE, balance_units INTEGER NOT NULL CHECK (balance_units >= 0),
  expires_at INTEGER NOT NULL, closed_at INTEGER
);
CREATE TABLE receipts (
  bet_id TEXT PRIMARY KEY, parent_bet_id TEXT NOT NULL, game_id TEXT NOT NULL,
  player_name TEXT NOT NULL REFERENCES wallets(player_name), bet_units INTEGER NOT NULL,
  win_units INTEGER NOT NULL, balance_after INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE INDEX receipt_parent ON receipts(parent_bet_id);
