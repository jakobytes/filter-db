INSERT INTO dbmeta VALUES ('v_clust_sim', current_timestamp(), 0)
  ON DUPLICATE KEY UPDATE last_modified = current_timestamp(), ready = 0;

DROP TABLE IF EXISTS v_clust_sim;
CREATE TABLE v_clust_sim(
  clustering_id TINYINT NOT NULL,
  sim_id TINYINT UNSIGNED NOT NULL,
  PRIMARY KEY(clustering_id)
);

LOAD DATA LOCAL INFILE 'data/v_clust_sim.tbl.csv' INTO TABLE v_clust_sim
  FIELDS TERMINATED BY ',' IGNORE 1 ROWS;

UPDATE dbmeta SET last_modified = current_timestamp(), ready = 1
  WHERE table_name = 'v_clust_sim';
