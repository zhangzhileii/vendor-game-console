-- 保留尚未解决问题的最近核验结论，供下一次领取接续。
ALTER TABLE game_messages ADD COLUMN repair_note TEXT NOT NULL DEFAULT '';
