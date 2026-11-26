INSERT INTO dbmeta VALUES ('v_sim_emb', current_timestamp(), 0)
  ON DUPLICATE KEY UPDATE last_modified = current_timestamp(), ready = 0;

DROP TABLE IF EXISTS v_sim_emb;
CREATE TABLE v_sim_emb(
  sim_id TINYINT UNSIGNED NOT NULL,
  v1_id INTEGER NOT NULL,
  v2_id INTEGER NOT NULL,
  sim_cos FLOAT DEFAULT NULL,
  PRIMARY KEY(sim_id, v1_id, v2_id)
) ENGINE=Aria PAGE_CHECKSUM=0 TRANSACTIONAL=0;

ALTER TABLE v_sim_emb DISABLE KEYS;
LOAD DATA LOCAL INFILE 'data/v_sim_emb.tbl.csv' INTO TABLE v_sim_emb
  FIELDS TERMINATED BY ',' IGNORE 1 ROWS;
ALTER TABLE v_sim_emb ENABLE KEYS;

UPDATE dbmeta SET last_modified = current_timestamp(), ready = 1
  WHERE table_name = 'v_sim_emb';
