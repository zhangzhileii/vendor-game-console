CREATE TABLE launch_rejections (
  window_id TEXT PRIMARY KEY REFERENCES wallets(window_id),
  vendor_code INTEGER NOT NULL CHECK (typeof(vendor_code) = 'integer' AND vendor_code <> 0),
  category TEXT NOT NULL CHECK (category IN (
    'unspecified', 'source_ip', 'api_whitelist', 'callback',
    'balance', 'merchant_balance', 'player_session', 'credentials'
  ))
);
