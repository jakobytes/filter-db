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


## Requirements

GNU Make, GNU sed (the `sed` of macOS does not work; install `gnu-sed` and
put it first in `PATH`) and Python 3 with the packages in
`requirements.txt` (csvkit for preparing the tables; pandas, pyarrow and
shapely for the Parquet export):
```
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```
The MariaDB export also needs the `mysql` client.


## Parquet export (without MariaDB)

Instead of loading the tables into MariaDB, they can be written as Parquet
files (one `<table>.parquet` per table), e.g. for running Runoregi and
Visualizations on [DuckDB](https://duckdb.org/). This needs no database.

With the requirements installed, run:
```
DATA_DIR=/path/to/filter-data PARQUET_DIR=/path/to/output make parquet
```
* `DATA_DIR` -- the input data (as for `make all`)
* `PARQUET_DIR` -- where the Parquet files are written (default `parquet/`)
* `python` -- the Python interpreter for the export (default `python3`).
  Activating the virtual environment is simpler, since the csvkit commands
  (`csvformat`, `csvcut`) need to be in `PATH` as well.

The target first builds the prepared tables in `data/` that are missing or
out of date (so a separate `make all` is not needed), then converts them
with `scripts/export_parquet.py`. A second run only rebuilds what changed
in `DATA_DIR`, but always rewrites the Parquet files. To also add the
embedding similarities, run `make parquet-emb` afterwards (see below).
The result is one file per table, plus `dbmeta.parquet` listing the
exported tables:
```
parquet/
  collectors.parquet  p_sim.parquet  verses.parquet  ...  dbmeta.parquet
```
Runoregi on DuckDB reads the tables from the directory or URL given in
its setting `PARQUET_BASE`.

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
