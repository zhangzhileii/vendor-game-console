CREATE INDEX receipt_spin_round ON receipts(player_name,game_id,parent_bet_id) WHERE bet_units>0;
