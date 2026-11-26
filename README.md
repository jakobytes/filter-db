# FILTER SQL database

This repository contains scripts for converting the FILTER corpus in
CSV format (provided in [filter-data](https://github.com/hsci-r/filter-data))
to a MariaDB database, which is needed by tools such as Runoregi and
Visualizations.

The computation is done in two stages. First, prepare the tables as text
files in the `data/` subdirectory by running:
```
DATA_DIR=/path/to/filter-data make all
```

Then, export the tables to the database. For exporting all tables,
you can run:
```
DB_NAME=... make dbexport
```
The MySQL access needs to be configured using environment variables:
* `DB_NAME` -- name of the database (must already exist)
* `MYSQL_GROUP_SUFFIX` -- the section in `my.cnf` containing database access data (preferred way of passing them)

Alternatively, you can run the export manually table by table by executing
the SQL files in the directory `tables/` using your SQL client.

Note that the frequency tables `v_clust_freq`, `p_clust_freq` and `word_freq`
need to be calculated at the end, i.e. after the respective source tables
`v_clust`, `p_clust`, `word_occ` and `verse_poem` have been exported.


## Parquet export (without MariaDB)

Instead of loading the tables into MariaDB, they can be written as Parquet
files (one `<table>.parquet` per table), e.g. for running Runoregi and
Visualizations on [DuckDB](https://duckdb.org/). After preparing the tables
as above, run:
```
DATA_DIR=/path/to/filter-data PARQUET_DIR=/path/to/output make parquet
```
(`PARQUET_DIR` defaults to `parquet/`). This needs no database: the target
builds the files in `data/` if necessary and converts them with
`scripts/export_parquet.py`, which requires `pyarrow`, `pandas` and
`shapely` (for the polygons).

The conversion follows the table definitions in `tables/`: the column
types, primary keys and `LOAD DATA` options are read from the SQL files,
so both exports share one definition of each table. The result mimics the
database: duplicate primary keys are dropped (keeping the first row) and
rows are sorted by the key, empty numeric fields become 0, ENUM values not
in the list become empty, and the frequency and statistics tables
(`p_clust_freq`, `v_clust_freq`, `word_freq`, `place_stats`) and `dbmeta`
are computed by the script. Unlike MariaDB, long texts are not truncated to
the column length.


## Embedding similarities (optional)

The verse similarities and clusterings of embedding models are added in a
separate step, after `make parquet` (or `make dbexport`). For each model,
put its `v_sim.tsv`, `v_clust.tsv` and `v_clusterings.csv` (with clustering
IDs not used by the other clusterings) in `$EMB_DIR/<model>/` (by default
`$DATA_DIR/emb/<model>/`), and run:
```
DATA_DIR=... PARQUET_DIR=... EMB_MODELS="model1 model2" make parquet-emb
```
or `DB_NAME=... EMB_MODELS=... make dbexport-emb` for MariaDB. This adds the
tables `v_sim_emb` (the verse similarities of each model, numbered by
`sim_id` from 1 in the order of `EMB_MODELS`) and `v_clust_sim` (the
`sim_id` of each embedding clustering), and rewrites `v_clusterings`,
`v_clust` and `v_clust_freq` with the embedding clusterings added. Runoregi
uses these tables when they are present.

Keep `EMB_MODELS` set in later runs: `v_clust` and `v_clusterings` are
rebuilt whenever its value changes, so a run without it removes the
embedding clusterings from them again.
