export const events=(game_id,window_id,batch_id,kinds=['rules','paytable'])=>kinds.map(kind=>({
  kind,game_id,window_id,batch_id,observed_at:'2026-11-28T10:30:00Z',content_sha256:'d'.repeat(64)
}));
