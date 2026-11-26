DATA_DIR := $(if $(DATA_DIR),$(DATA_DIR),input)
tmp_dir = data

python = python3
trk = $(python) scripts/translate_keys.py
mysql = mysql -D $(DB_NAME)

# Embedding models (space-separated, in the order of their clustering IDs)
# whose verse similarities and clusterings are added by the targets
# `parquet-emb` and `dbexport-emb`. The files of each model are read from
# $(EMB_DIR)/<model>/: v_sim.tsv, v_clust.tsv and v_clusterings.csv.
EMB_MODELS ?=
EMB_DIR := $(if $(EMB_DIR),$(EMB_DIR),$(DATA_DIR)/emb)

###################################################################
# RUNOREGI DATABASE
# (generating unique numeric keys for the combined dataset)
###################################################################

all: \
  $(tmp_dir) \
  $(tmp_dir)/poems.tbl.csv \
  $(tmp_dir)/collectors.tbl.csv \
  $(tmp_dir)/maps.tbl.csv \
  $(tmp_dir)/map_pol.tbl.csv \
  $(tmp_dir)/places.tbl.csv \
  $(tmp_dir)/pol_pl.tbl.csv \
  $(tmp_dir)/p_col.tbl.csv \
  $(tmp_dir)/p_dupl.tbl.csv \
  $(tmp_dir)/p_pl.tbl.csv \
  $(tmp_dir)/p_year.tbl.csv \
  $(tmp_dir)/p_typ.tbl.csv \
  $(tmp_dir)/p_sim.tbl.csv \
  $(tmp_dir)/p_clust.tbl.csv \
  $(tmp_dir)/polygons.tbl.csv \
  $(tmp_dir)/raw_meta.tbl.csv \
  $(tmp_dir)/refs.tbl.csv \
  $(tmp_dir)/runoregi_pages.tbl.tsv \
  $(tmp_dir)/verse_poem.tbl.csv \
  $(tmp_dir)/verses.tbl.csv \
  $(tmp_dir)/verses_cl.tbl.csv \
  $(tmp_dir)/v_sim.tbl.csv \
  $(tmp_dir)/v_clust.tbl.csv \
  $(tmp_dir)/word_occ.tbl.csv \
  $(tmp_dir)/words.tbl.csv

$(tmp_dir):
	mkdir -p $(tmp_dir)

$(tmp_dir)/collectors.tbl.csv: $(DATA_DIR)/collectors.csv
	$(trk) -i $< \
	       -o /dev/null \
	       -d collector_id,collector_name:col_id:$@

$(tmp_dir)/maps.tbl.csv:
	echo 'map_id,name' > $@
	echo '0,"parishes (all)"' >> $@
	echo '1,"counties (all)"' >> $@
	echo '2,"parishes (Northern)"' >> $@
	echo '3,"counties (Northern)"' >> $@
	echo '4,"parishes (Southern)"' >> $@
	echo '5,"counties (Southern)"' >> $@

$(tmp_dir)/map_pol.tbl.csv: \
  $(DATA_DIR)/areas.geojson \
  $(DATA_DIR)/counties.geojson
	echo 'map_id,pol_id' > $@
	jq -r '.features[] | [.properties.id ] | @csv' \
	  $(DATA_DIR)/areas.geojson \
	| sed 's/^/0,/' >> $@
	jq -r '.features[] | [.properties.id ] | @csv' \
	  $(DATA_DIR)/counties.geojson \
	| sed 's/^/1,/' >> $@
	jq -r '.features[] | select(.properties.parish_name == "Setumaa") '\
	'      | [.properties.id] | @tsv' $(DATA_DIR)/areas.geojson \
	| sed 's/^/1,/' >> $@
	jq -r '.features[] | select(.properties.parish_language != null) '\
	'      | select(.properties.parish_language | test("kaA|su|ru|kaV|ka|in|ve|suI|ly"; ""))'\
	'      | [ .properties.id ] | @csv' $(DATA_DIR)/areas.geojson \
	| sed 's/^/2,/' >> $@
	jq -r '.features[] | select(.properties.county_language != null) '\
	'      | select(.properties.county_language | test("kaA|su|ru|kaV|ka|in|ve|suI|ly"; ""))'\
	'      | [ .properties.id ] | @csv' $(DATA_DIR)/counties.geojson \
	| sed 's/^/3,/' >> $@
	jq -r '.features[] | select(.properties.parish_language != null) '\
	'      | select(.properties.parish_language | test("viP|viE"; ""))'\
	'      | [ .properties.id ] | @csv' $(DATA_DIR)/areas.geojson \
	| sed 's/^/4,/' >> $@
	jq -r '.features[] | select(.properties.county_language != null) '\
	'      | select(.properties.county_language | test("viP|viE"; ""))'\
	'      | [ .properties.id ] | @csv' $(DATA_DIR)/counties.geojson \
	| sed 's/^/5,/' >> $@
	jq -r '.features[] | select(.properties.parish_name == "Setumaa") '\
	'      | [.properties.id] | @tsv' $(DATA_DIR)/areas.geojson \
	| sed 's/^/5,/' >> $@

$(tmp_dir)/places.tbl.csv: $(DATA_DIR)/places.csv
	$(trk) -i $< -o $(tmp_dir)/places.tmp1.csv \
	       -d place_id:pl_id:$(tmp_dir)/places.idmap.csv
	$(trk) -i $(tmp_dir)/places.tmp1.csv \
	       -o $(tmp_dir)/places.tmp2.csv \
	       -d place_parent_id:par_id:$(tmp_dir)/places.idmap.csv:par_id,place_parent_id
	sed -i '1s/par_id,place_parent_id/pl_id,place_id/' $(tmp_dir)/places.idmap.csv
	ROOT_PLACE_ID=$$(tail -n 1 $(tmp_dir)/places.idmap.csv | cut -d, -f 1) \
	&& sed -i "s/,$$ROOT_PLACE_ID\$$/,/" $(tmp_dir)/places.tmp2.csv
	csvjoin -c pl_id $(tmp_dir)/places.idmap.csv \
                     $(tmp_dir)/places.tmp2.csv > $@
	rm -f $(tmp_dir)/places.tmp*

$(tmp_dir)/polygons.tbl.csv: \
  $(DATA_DIR)/areas.geojson \
  $(DATA_DIR)/counties.geojson
	jq -r '.features[] | [.properties.id, .properties.parish_scripts,'\
	'                     .properties.parish_language, .properties.parish_name,'\
	'                     .geometry | tostring] | @tsv' \
	  $(DATA_DIR)/areas.geojson > $@
	jq -r '.features[] | [.properties.id, null,'\
	'                     .properties.county_language, .properties.county_name,'\
	'                     .geometry | tostring] | @tsv' \
	  $(DATA_DIR)/counties.geojson >> $@

$(tmp_dir)/pol_pl.tbl.csv: \
  $(DATA_DIR)/polygon_to_place.csv \
  $(DATA_DIR)/counties.geojson \
  $(tmp_dir)/places.tbl.csv
	$(trk) -i $(DATA_DIR)/polygon_to_place.csv -O \
	  -d place_id:pl_id:$(tmp_dir)/places.idmap.csv > $@

$(tmp_dir)/types.tbl.csv: $(DATA_DIR)/types.csv
	mkdir -p $(tmp_dir)
	$(trk) -i $< -o $(tmp_dir)/types.tmp1.csv \
	       -d type_id:t_id:$(tmp_dir)/types.idmap.csv
	$(trk) -i $(tmp_dir)/types.tmp1.csv \
	       -o $(tmp_dir)/types.tmp2.csv \
	       -d type_parent_id:par_id:$(tmp_dir)/types.idmap.csv:par_id,type_parent_id
	sed -i '1s/par_id,type_parent_id/t_id,type_id/' $(tmp_dir)/types.idmap.csv
	ROOT_TYPE_ID=$$(tail -n 1 $(tmp_dir)/types.idmap.csv | cut -d, -f 1) \
	&& sed -i "s/,$$ROOT_TYPE_ID\$$/,/" $(tmp_dir)/types.tmp2.csv
	csvjoin -c t_id $(tmp_dir)/types.idmap.csv \
                    $(tmp_dir)/types.tmp2.csv > $@
	rm -f $(tmp_dir)/types.tmp*

$(tmp_dir)/verses.tbl.csv: $(tmp_dir)/verse_poem.tbl.csv

$(tmp_dir)/poems.tbl.csv: $(DATA_DIR)/poems.csv
	mkdir -p $(tmp_dir)
	$(trk) -a -i $< -o $@ -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv

$(tmp_dir)/verse_poem.tbl.csv: \
  $(DATA_DIR)/verses.csv \
  $(tmp_dir)/poems.tbl.csv
	mkdir -p $(tmp_dir)
	$(trk) -i $< -o $@ \
	       -d verse_type,text:v_id:$(tmp_dir)/verses.tbl.csv \
	          poem_id:p_id:$(tmp_dir)/poems.idmap.csv

$(tmp_dir)/verses_cl.tbl.csv: \
  $(DATA_DIR)/verses_cl.csv \
  $(tmp_dir)/verse_poem.tbl.csv
	$(trk) -i $< -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv \
	| $(python) scripts/map_columns.py -u -f p_id,pos -t v_id \
        $(tmp_dir)/verse_poem.tbl.csv > $@

$(tmp_dir)/word_occ.tbl.csv: \
  $(DATA_DIR)/word_occ.csv \
  $(tmp_dir)/verse_poem.tbl.csv
	$(trk) -i $< -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv \
	                text:w_id:$(tmp_dir)/words.tbl.csv \
	| $(python) scripts/map_columns.py -u -f p_id,pos -t v_id \
	    $(tmp_dir)/verse_poem.tbl.csv > $@

$(tmp_dir)/words.tbl.csv: $(tmp_dir)/word_occ.tbl.csv

# Files do not exist -- dummy targets for computing the tables in SQL.
$(tmp_dir)/p_clust_freq.tbl.csv:
$(tmp_dir)/v_clust_freq.tbl.csv:
$(tmp_dir)/word_freq.tbl.csv:
$(tmp_dir)/place_stats.tbl.csv:

$(tmp_dir)/raw_meta.tbl.csv: \
  $(DATA_DIR)/raw_meta.csv \
  $(tmp_dir)/poems.tbl.csv
	$(trk) -i $< -o $@ -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv

$(tmp_dir)/p_col.tbl.csv: \
  $(DATA_DIR)/poem_collector.csv \
  $(tmp_dir)/poems.tbl.csv \
  $(tmp_dir)/collectors.tbl.csv
	csvcut -c col_id,collector_id $(tmp_dir)/collectors.tbl.csv \
	  > $(tmp_dir)/collectors.idmap.csv
	$(trk) -O -i $< -o $@ \
	       -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv \
	          collector_id:col_id:$(tmp_dir)/collectors.idmap.csv

$(tmp_dir)/runoregi_pages.tbl.tsv: \
  $(DATA_DIR)/runoregi_pages.tsv
	cp $< $@

$(tmp_dir)/p_dupl.tbl.csv: \
  $(DATA_DIR)/poem_duplicates.csv \
  $(tmp_dir)/poems.tbl.csv
	$(trk) -O -i $(DATA_DIR)/poem_duplicates.csv -o $@ \
	       -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv \
	          master_poem_id:master_p_id:$(tmp_dir)/poems.idmap.csv:master_p_id,master_poem_id

$(tmp_dir)/p_pl.tbl.csv: \
  $(DATA_DIR)/poem_place.csv \
  $(tmp_dir)/poems.tbl.csv \
  $(tmp_dir)/places.tbl.csv
	$(trk) -O -i $< -o $@ \
	       -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv \
	          place_id:pl_id:$(tmp_dir)/places.idmap.csv

$(tmp_dir)/p_year.tbl.csv: \
  $(DATA_DIR)/poem_year.csv \
  $(tmp_dir)/poems.tbl.csv
	$(trk) -O -i $< -o $@ -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv

$(tmp_dir)/p_typ.tbl.csv: \
  $(DATA_DIR)/poem_types.csv \
  $(tmp_dir)/poems.tbl.csv \
  $(tmp_dir)/types.tbl.csv
	$(trk) -O -i $< -o $@ \
	       -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv \
	          type_id:t_id:$(tmp_dir)/types.idmap.csv

$(tmp_dir)/refs.tbl.csv: \
  $(DATA_DIR)/refs.csv \
  $(tmp_dir)/poems.tbl.csv
	$(trk) -i $< -o $@ -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv

$(tmp_dir)/p_sim.tbl.csv: \
  $(DATA_DIR)/p_sim.csv \
  $(tmp_dir)/poems.tbl.csv
	$(trk) -O -i $< -o $@ \
	  -d poem_id_1:p1_id:$(tmp_dir)/poems.idmap.csv:p1_id,poem_id_1 \
	     poem_id_2:p2_id:$(tmp_dir)/poems.idmap.csv:p2_id,poem_id_2

$(tmp_dir)/p_clust.tbl.csv: \
  $(DATA_DIR)/p_clust.tsv \
  $(tmp_dir)/poems.tbl.csv
	csvformat -t $< | sed '1ipoem_id,clust_id' \
	| $(trk) -i - -o $@ -d poem_id:p_id:$(tmp_dir)/poems.idmap.csv

# With EMB_MODELS, v_clusterings and v_clust also contain the clusterings
# of the embedding models. emb_models.txt records the models they were
# built with, so that they are rebuilt when EMB_MODELS changes.
v_clusterings_in = $(DATA_DIR)/v_clusterings.csv \
  $(foreach m,$(EMB_MODELS),$(EMB_DIR)/$(m)/v_clusterings.csv)
v_clust_in = $(DATA_DIR)/v_clust.tsv \
  $(foreach m,$(EMB_MODELS),$(EMB_DIR)/$(m)/v_clust.tsv)

$(tmp_dir)/emb_models.txt: FORCE
	mkdir -p $(tmp_dir)
	echo '$(EMB_MODELS)' | cmp -s - $@ || echo '$(EMB_MODELS)' > $@

FORCE:
.PHONY: FORCE

$(tmp_dir)/v_clusterings.tbl.csv: \
  $(v_clusterings_in) \
  $(tmp_dir)/emb_models.txt
	head -n 1 $< > $@
	for f in $(v_clusterings_in); do tail -n +2 $$f; done >> $@

$(tmp_dir)/v_sim.tbl.csv: \
  $(DATA_DIR)/v_sim.tsv \
  $(tmp_dir)/verses_cl.tbl.csv
	csvformat -t $< | sed '1itext_1,text_2,sim' \
	| python3 scripts/map_columns.py -m -f text_1 -t v1_id -H v1_id,text_1 \
	                                 $(tmp_dir)/verses_cl.tbl.csv \
	| python3 scripts/map_columns.py -m -f text_2 -t v2_id -H v2_id,text_2 \
	                                 $(tmp_dir)/verses_cl.tbl.csv > $@

$(tmp_dir)/v_clust.tbl.csv: \
  $(v_clust_in) \
  $(tmp_dir)/emb_models.txt \
  $(tmp_dir)/verses_cl.tbl.csv
	cat $(v_clust_in) | csvformat -t | sed '1iclustering_id,text,clust_id' \
	| python3 scripts/map_columns.py -m -f text -t v_id \
	                                 $(tmp_dir)/verses_cl.tbl.csv > $@

# The verse similarities of the embedding models, numbered by sim_id from 1
# in the order of EMB_MODELS, and the sim_id of each embedding clustering,
# so that Runoregi can use them instead of the n-gram similarities (v_sim)
# for these clusterings.
$(tmp_dir)/v_sim_emb.tbl.csv: \
  $(foreach m,$(EMB_MODELS),$(EMB_DIR)/$(m)/v_sim.tsv) \
  $(tmp_dir)/emb_models.txt \
  $(tmp_dir)/verses_cl.tbl.csv
	echo 'sim_id,v1_id,v2_id,sim' > $@
	i=1; for m in $(EMB_MODELS); do \
	  csvformat -t $(EMB_DIR)/$$m/v_sim.tsv | sed '1itext_1,text_2,sim' \
	  | python3 scripts/map_columns.py -m -f text_1 -t v1_id -H v1_id,text_1 \
	                                   $(tmp_dir)/verses_cl.tbl.csv \
	  | python3 scripts/map_columns.py -m -f text_2 -t v2_id -H v2_id,text_2 \
	                                   $(tmp_dir)/verses_cl.tbl.csv \
	  | tail -n +2 | sed "s/^/$$i,/" >> $@; \
	  i=$$((i+1)); \
	done

$(tmp_dir)/v_clust_sim.tbl.csv: \
  $(foreach m,$(EMB_MODELS),$(EMB_DIR)/$(m)/v_clusterings.csv) \
  $(tmp_dir)/emb_models.txt
	echo 'clustering_id,sim_id' > $@
	i=1; for m in $(EMB_MODELS); do \
	  tail -n +2 $(EMB_DIR)/$$m/v_clusterings.csv | cut -d, -f1 \
	  | sed "s/$$/,$$i/" >> $@; \
	  i=$$((i+1)); \
	done

###################################################################
# DATABASE EXPORT
###################################################################

dbexport: \
  collectors.tbl \
  places.tbl \
  p_col.tbl \
  p_pl.tbl \
  p_year.tbl \
  p_typ.tbl \
  pol_pl.tbl \
  polygons.tbl \
  raw_meta.tbl \
  poems.tbl \
  refs.tbl \
  types.tbl \
  verse_poem.tbl \
  verses.tbl \
  verses_cl.tbl \
  words.tbl \
  word_occ.tbl \
  p_clust_freq.tbl \
  v_clust_freq.tbl \
  word_freq.tbl \
  place_stats.tbl

# the embedding similarities (see EMB_MODELS), after dbexport
dbexport-emb: \
  check-emb \
  v_clusterings.tbl \
  v_clust.tbl \
  v_sim_emb.tbl \
  v_clust_sim.tbl \
  v_clust_freq.tbl

%.tbl: $(tmp_dir)/%.tbl.csv
	$(mysql) < tables/$*.sql

check-emb:
	$(if $(EMB_MODELS),,$(error EMB_MODELS is not set))

.PHONY: dbexport dbexport-emb check-emb


###################################################################
# PARQUET EXPORT
# (an alternative to dbexport: the same tables as Parquet files,
# without MariaDB)
###################################################################

PARQUET_DIR := $(if $(PARQUET_DIR),$(PARQUET_DIR),parquet)

# the tables read by Runoregi and Visualizations
parquet_tables = \
  collectors maps map_pol places polygons pol_pl poems p_col p_dupl \
  p_pl p_sim p_clust p_typ p_year raw_meta refs runoregi_pages types \
  verses verse_poem verses_cl words word_occ v_clusterings v_clust v_sim
# computed from the tables above
parquet_computed = p_clust_freq v_clust_freq word_freq place_stats

parquet: $(tmp_dir) \
  $(patsubst %,$(tmp_dir)/%.tbl.csv,$(filter-out runoregi_pages,$(parquet_tables))) \
  $(tmp_dir)/runoregi_pages.tbl.tsv
	$(python) scripts/export_parquet.py -i $(tmp_dir) -s tables \
	  -o $(PARQUET_DIR) $(parquet_tables) $(parquet_computed)

# The embedding similarities (see EMB_MODELS), after `make parquet`: adds
# v_sim_emb and v_clust_sim, and rewrites the tables that change with the
# embedding clusterings.
parquet_emb_tables = v_clusterings v_clust v_sim_emb v_clust_sim

parquet-emb: check-emb $(tmp_dir) \
  $(patsubst %,$(tmp_dir)/%.tbl.csv,$(parquet_emb_tables)) \
  $(tmp_dir)/verse_poem.tbl.csv
	$(python) scripts/export_parquet.py -i $(tmp_dir) -s tables \
	  -o $(PARQUET_DIR) $(parquet_emb_tables) v_clust_freq

.PHONY: parquet parquet-emb
