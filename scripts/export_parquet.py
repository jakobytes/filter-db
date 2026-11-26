#!/usr/bin/env python3
"""Convert the prepared tables (data/*.tbl.csv) to Parquet files, as an
alternative to loading them into MariaDB.

The tables are read the way the scripts in tables/ load them into MariaDB:
the column types, primary key and LOAD DATA options (file, field separator,
quoting, header, column list, SET expressions) come from tables/<name>.sql,
so the two exports share one definition of each table. The result mimics
the database:

- types: TINYINT(1) -> bool, TINYINT/SMALLINT/INTEGER/BIGINT -> int8..int64
  (uint with UNSIGNED), FLOAT -> float32, DOUBLE -> float64,
  CHAR/VARCHAR/TEXT/ENUM -> string, BLOB -> binary, DATETIME -> timestamp;
- empty numeric fields become 0, non-numeric ones their leading number (or
  0), out-of-range integers are clamped (as LOAD DATA does);
- columns missing from the file get their DEFAULT (NULL if none);
- ENUM values not in the list become '' (matched case-insensitively);
- rows with a duplicate primary key are dropped, keeping the first one;
  string keys are compared case-insensitively and without trailing spaces,
  as with MariaDB's default collations;
- rows are sorted by the primary key;
- UPDATE t SET a = b WHERE a IS NULL statements are applied;
- the tables computed in SQL (INSERT INTO ... SELECT) are computed here,
  and dbmeta lists the exported tables (keeping the entries of earlier
  runs into the same directory).

Unlike MariaDB, over-long strings are not truncated to CHAR(n)/VARCHAR(n),
and backslashes in CSV files are kept as they are (csvkit does not escape
them; MariaDB would merge rows at a field ending in a backslash). In TSV
files (written by jq @tsv, with backslash escapes) the escapes are decoded.
"""

import argparse
import csv
from datetime import datetime
import json
import logging
import os
import re

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq


STR = pa.string()

TSV_ESCAPES = {'0': '\0', 'b': '\b', 'n': '\n', 'r': '\r', 't': '\t',
               'Z': '\x1a'}


###################################################################
# READING THE TABLE DEFINITIONS
###################################################################

class Column:
    def __init__(self, name, typ, enum=None, default=None, nullable=True,
                 ci=True, auto_increment=False):
        self.name = name
        self.type = typ
        self.enum = enum
        self.default = default
        self.nullable = nullable
        self.ci = ci            # compared case-insensitively
        self.auto_increment = auto_increment


class Table:
    def __init__(self, name):
        self.name = name
        self.columns = []
        self.key = []
        self.load = None        # LOAD DATA options (dict), if loaded from a file
        self.derived = False    # computed in SQL (INSERT INTO ... SELECT)
        self.fill_null = []     # (column, from_column): UPDATE ... IS NULL

    def column(self, name):
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError('{}: no column {}'.format(self.name, name))

    def schema(self):
        return pa.schema([(c.name, c.type) for c in self.columns])


def _unquote(s):
    return s.strip().strip('`')


def _split_top(s, sep=','):
    'Split at the separators outside of parentheses and quotes.'
    parts, depth, quote, cur = [], 0, None, ''
    for ch in s:
        if quote:
            if ch == quote:
                quote = None
        elif ch in '\'"`':
            quote = ch
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(cur)
            cur = ''
            continue
        cur += ch
    if cur.strip():
        parts.append(cur)
    return [p.strip() for p in parts]


def _parens(s, start):
    'The content of the parentheses opening at s[start].'
    depth, quote = 0, None
    for i in range(start, len(s)):
        ch = s[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in '\'"':
            quote = ch
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return s[start+1:i], i
    raise ValueError('Unbalanced parentheses')


INT_TYPES = {'TINYINT': 8, 'SMALLINT': 16, 'MEDIUMINT': 32, 'INT': 32,
             'INTEGER': 32, 'BIGINT': 64}


def _parse_type(name, spec, default_ci):
    m = re.match(r'(\w+)\s*(?:\(([^)]*)\))?\s*(UNSIGNED)?', spec, re.I)
    base, arg, unsigned = m.group(1).upper(), m.group(2), bool(m.group(3))
    enum = None
    if base == 'TINYINT' and arg == '1':
        typ = pa.bool_()
    elif base in INT_TYPES:
        bits = INT_TYPES[base]
        typ = getattr(pa, ('uint' if unsigned else 'int') + str(bits))()
    elif base in ('FLOAT', 'REAL'):
        typ = pa.float32()
    elif base == 'DOUBLE':
        typ = pa.float64()
    elif base in ('CHAR', 'VARCHAR', 'TINYTEXT', 'TEXT', 'MEDIUMTEXT',
                  'LONGTEXT'):
        typ = STR
    elif base == 'ENUM':
        typ = STR
        enum = [v.strip()[1:-1] for v in _split_top(arg)]
    elif base in ('BLOB', 'MEDIUMBLOB', 'LONGBLOB', 'BINARY', 'VARBINARY'):
        typ = pa.binary()
    elif base in ('DATETIME', 'TIMESTAMP'):
        typ = pa.timestamp('us')
    else:
        raise ValueError('{}: unsupported type {}'.format(name, base))
    rest = spec[m.end():]
    nullable = not re.search(r'\bNOT\s+NULL\b', rest, re.I)
    default = None
    d = re.search(r"\bDEFAULT\s+('[^']*'|\"[^\"]*\"|[^\s,]+)", rest, re.I)
    lit = d.group(1) if d else 'NULL'
    if lit.upper() != 'NULL':
        if lit[0] in '\'"':
            lit = lit[1:-1]
        try:
            if pa.types.is_boolean(typ):
                default = float(lit) != 0
            elif pa.types.is_integer(typ):
                default = int(lit)
            elif pa.types.is_floating(typ):
                default = float(lit)
            elif typ == STR:
                default = lit
        except ValueError:
            pass        # e.g. current_timestamp()
    coll = re.search(r'\bCOLLATE\s+\'?(\w+)', rest, re.I)
    ci = ('_bin' not in coll.group(1)) if coll else default_ci
    return Column(name, typ, enum=enum, default=default, nullable=nullable,
                  ci=ci, auto_increment=bool(re.search(r'auto_increment',
                                                      rest, re.I)))


def _parse_set(expr):
    'The SET expressions of LOAD DATA that the tables use.'
    e = expr.strip()
    m = re.fullmatch(r'ST_GeomFromGeoJSON\(\s*@(\w+)\s*\)', e, re.I)
    if m:
        return ('geojson', m.group(1))
    m = re.fullmatch(r"IF\(\s*@(\w+)\s*=\s*'([^']*)'\s*,\s*NULL\s*,"
                     r"\s*@(\w+)\s*\)", e, re.I)
    if m and m.group(1) == m.group(3):
        return ('nullif', m.group(1), m.group(2))
    m = re.fullmatch(r'@(\w+)', e)
    if m:
        return ('copy', m.group(1))
    raise ValueError('Unsupported SET expression: {}'.format(expr))


def _sql_string(s):
    return s.replace('\\t', '\t').replace('\\n', '\n').replace('\\\\', '\\')


def parse_sql(path):
    with open(path) as fp:
        sql = '\n'.join(l for l in fp.read().split('\n')
                        if not l.lstrip().startswith('--'))
    m = re.search(r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*',
                  sql, re.I)
    if m is None:
        return None
    table = Table(m.group(1))
    body, end = _parens(sql, m.end())
    options = sql[end+1:sql.index(';', end)]
    coll = re.search(r'\bCOLLATE\s*=?\s*\'?(\w+)', options, re.I)
    default_ci = '_bin' not in coll.group(1) if coll else True
    for part in _split_top(body):
        first = re.match(r'`?(\w+)', part).group(1).upper()
        if first == 'PRIMARY':
            table.key = [_unquote(c) for c in
                         _split_top(re.search(r'\(([^)]*)\)', part).group(1))]
        elif first in ('KEY', 'INDEX', 'FULLTEXT', 'UNIQUE', 'CONSTRAINT',
                       'FOREIGN', 'SPATIAL') and not part.startswith('`'):
            continue
        else:
            name = _unquote(part.split()[0])
            table.columns.append(
                _parse_type(name, part[len(part.split()[0]):].strip(),
                            default_ci))

    load = re.search(r"LOAD\s+DATA\s+(?:LOCAL\s+)?INFILE\s+'([^']+)'\s+"
                     r"INTO\s+TABLE\s+`?(\w+)`?(.*?);", sql, re.I | re.S)
    if load:
        rest = load.group(3)
        set_m = re.search(r'\bSET\b', rest, re.I)
        before = rest[:set_m.start()] if set_m else rest
        sep = re.search(r"FIELDS\s+TERMINATED\s+BY\s+'((?:\\.|[^'])*)'",
                        before, re.I)
        quote = re.search(r"ENCLOSED\s+BY\s+'((?:\\.|[^'])*)'", before, re.I)
        ignore = re.search(r'IGNORE\s+(\d+)\s+(?:ROWS|LINES)', before, re.I)
        lines = re.search(r"LINES\s+TERMINATED\s+BY\s+'((?:\\.|[^'])*)'",
                          before, re.I)
        if lines and _sql_string(lines.group(1)) != '\n':
            raise ValueError('{}: unsupported LINES TERMINATED BY'
                             .format(table.name))
        cols = re.search(r'\(([^)]*)\)\s*$', before.strip())
        table.load = {
            'file': os.path.basename(load.group(1)),
            'sep': _sql_string(sep.group(1)) if sep else '\t',
            'quote': _sql_string(quote.group(1)) if quote else None,
            'skip': int(ignore.group(1)) if ignore else 0,
            'columns': [_unquote(c) for c in _split_top(cols.group(1))]
                       if cols else None,
            'set': {_unquote(a.split('=', 1)[0]): _parse_set(a.split('=', 1)[1])
                    for a in _split_top(rest[set_m.end():])} if set_m else {},
        }
    if re.search(r'INSERT\s+INTO\s+`?{}`?\s+SELECT'.format(table.name),
                 sql, re.I):
        table.derived = True
    for u in re.finditer(r'UPDATE\s+`?{}`?\s+SET\s+(\w+)\s*=\s*(\w+)\s+'
                         r'WHERE\s+(\w+)\s+IS\s+NULL'.format(table.name),
                         sql, re.I):
        if u.group(1) == u.group(3):
            table.fill_null.append((u.group(1), u.group(2)))
    return table


###################################################################
# READING THE TABLES
###################################################################

def unescape(s):
    # LOAD DATA's default ESCAPED BY '\\'
    return re.sub(r'\\(.)', lambda m: TSV_ESCAPES.get(m.group(1), m.group(1)), s)


def geojson_to_mariadb(s):
    # MariaDB's internal geometry format: 4-byte SRID + WKB
    # (an empty geometry becomes NULL)
    import shapely.geometry
    if s is None or s == '':
        return None
    geom = shapely.geometry.shape(json.loads(s))
    return None if geom.is_empty else b'\0\0\0\0' + geom.wkb


def _count_fields(path, load):
    with open(path, newline='') as fp:
        for i in range(load['skip']):
            fp.readline()
        if load['quote']:
            reader = csv.reader(fp, delimiter=load['sep'],
                                quotechar=load['quote'])
        else:
            reader = csv.reader(fp, delimiter=load['sep'],
                                quoting=csv.QUOTE_NONE)
        for row in reader:
            return len(row)
    return 0


def _is_number(typ):
    return pa.types.is_integer(typ) or pa.types.is_boolean(typ) \
        or pa.types.is_floating(typ)


def read_table(table, input_dir):
    load = table.load
    path = os.path.join(input_dir, load['file'])
    # the columns of the file: the column list of LOAD DATA (with @variables)
    # or all columns of the table
    file_cols = load['columns'] or [c.name for c in table.columns]
    n_fields = _count_fields(path, load)
    if n_fields > len(file_cols):
        # extra fields are ignored by MariaDB
        file_cols = file_cols + ['@_extra{}'.format(i)
                                 for i in range(n_fields - len(file_cols))]
    present = file_cols[:n_fields]
    types = {c.name: c.type for c in table.columns}
    read_types = {}
    for c in present:
        typ = types.get(c, STR)
        read_types[c] = pa.int64() if pa.types.is_integer(typ) \
                        or pa.types.is_boolean(typ) else \
                        pa.float64() if pa.types.is_floating(typ) else STR

    def _read(read_types):
        try:
            return pacsv.read_csv(
                path,
                read_options=pacsv.ReadOptions(
                    column_names=present, skip_rows=load['skip'],
                    block_size=1 << 26),
                parse_options=pacsv.ParseOptions(
                    delimiter=load['sep'], quote_char=load['quote'] or False,
                    newlines_in_values=bool(load['quote'])),
                convert_options=pacsv.ConvertOptions(
                    column_types=read_types, null_values=['', '\\N'],
                    strings_can_be_null=False,
                    quoted_strings_can_be_null=False)).to_pandas()
        except pa.ArrowInvalid as e:
            if 'columns' in str(e) and 'Expected' in str(e):
                raise RuntimeError('{}: rows with different numbers of fields '
                                   '({})'.format(path, e))
            raise
    try:
        df = _read(read_types)
    except pa.ArrowInvalid:
        # Some numeric field is not a number: like MariaDB, take its leading
        # number (e.g. '19xx' -> 19), or 0 if there is none.
        num_cols = [c for c, t in read_types.items() if t != STR]
        df = _read(dict(read_types, **{c: STR for c in num_cols}))
        for c in num_cols:
            pattern = r'^\s*([+-]?\d+)' if read_types[c] == pa.int64() else \
                      r'^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)'
            num = df[c].str.extract(pattern)[0]
            bad = df[c].ne('') & (num.isna() |
                                  num.str.len().ne(df[c].str.strip().str.len()))
            if bad.any():
                logging.warning('{}.{}: {} non-numeric values, e.g. {!r}'
                                .format(table.name, c, bad.sum(),
                                        df.loc[bad, c].iloc[0]))
            df[c] = pd.to_numeric(num)

    if load['sep'] == '\t' and not load['quote']:
        for c in present:
            if read_types[c] == STR:
                has_esc = df[c].str.contains('\\', regex=False)
                if has_esc.any():
                    df.loc[has_esc, c] = df.loc[has_esc, c].map(unescape)

    # SET col = expression of @variables
    for col, expr in load['set'].items():
        var = df['@' + expr[1]] if '@' + expr[1] in df.columns else None
        if var is None:
            df[col] = None
        elif expr[0] == 'geojson':
            df[col] = var.map(geojson_to_mariadb)
        elif expr[0] == 'nullif':
            df[col] = var.where(var != expr[2], None)
        else:
            df[col] = var
    df = df[[c for c in df.columns if not c.startswith('@')]]

    for c in table.columns:
        if c.auto_increment and c.name not in df.columns:
            df[c.name] = np.arange(1, len(df)+1)
        elif c.name not in df.columns:
            df[c.name] = c.default if c.default is not None or c.nullable \
                         else (0 if _is_number(c.type) else '')
        elif _is_number(c.type):
            # LOAD DATA sets empty numeric fields to 0
            df[c.name] = df[c.name].fillna(0)
    return df


###################################################################
# COMPUTED TABLES (the INSERT INTO ... SELECT statements in tables/)
###################################################################

DERIVED_SOURCES = {
  'v_clust_freq': ['verse_poem', 'v_clust'],
  'p_clust_freq': ['p_clust'],
  'word_freq': ['verse_poem', 'word_occ'],
  'place_stats': ['places', 'p_pl', 'poems', 'verse_poem', 'word_occ'],
  'poem_stats': ['verse_poem', 'verses'],
}


def derive(name, t):
    if name == 'v_clust_freq':
        df = t['verse_poem'][['v_id']].merge(
            t['v_clust'][['v_id', 'clust_id', 'clustering_id']], on='v_id')
        return df.groupby(['clustering_id', 'clust_id']).size()\
                 .rename('freq').reset_index()
    if name == 'p_clust_freq':
        return t['p_clust'].groupby('clust_id').size()\
                           .rename('freq').reset_index()
    if name == 'word_freq':
        df = t['verse_poem'][['v_id']].merge(t['word_occ'][['v_id', 'w_id']],
                                            on='v_id')
        return df.groupby('w_id').size().rename('freq').reset_index()
    if name == 'place_stats':
        df = t['places'][['pl_id']]\
            .merge(t['p_pl'], on='pl_id', how='left')\
            .merge(t['poems'][['p_id', 'collection']], on='p_id', how='left')\
            .merge(t['verse_poem'][['p_id', 'pos', 'v_id']], on='p_id',
                   how='left')\
            .merge(t['word_occ'][['v_id', 'w_id']], on='v_id', how='left')
        df['collection'] = df['collection'].fillna('literary')
        # COUNT(DISTINCT vp.p_id): only poems that have verses
        df['vp_p_id'] = df['p_id'].where(df['pos'].notna())
        g = df.groupby(['pl_id', 'collection'])
        return pd.DataFrame({
            'npoems': g['vp_p_id'].nunique(),
            'nverses': g[['p_id', 'pos']].apply(
                lambda x: len(x.dropna().drop_duplicates())),
            'nwords': g['w_id'].count(),
        }).reset_index()
    if name == 'poem_stats':
        df = t['verse_poem'][['p_id', 'v_id']].merge(
            t['verses'][['v_id', 'type']], on='v_id')
        df['is_verse'] = df['type'].str.upper() == 'V'
        g = df.groupby('p_id')
        return pd.DataFrame({'nverses': g['is_verse'].sum(),
                             'n_all_lines': g.size()}).reset_index()
    raise NotImplementedError('{}: computing it is not implemented'
                              .format(name))


###################################################################
# CONVERSION TO PARQUET
###################################################################

def finalize(df, table):
    'Fit the values to the column types, drop duplicate keys, sort.'
    for c in table.columns:
        if c.enum is not None:
            canon = {v.lower(): v for v in c.enum}
            vals = df[c.name]
            mapped = vals.str.lower().map(canon)
            df[c.name] = mapped.where(mapped.notna(),
                                      vals.where(vals.isna(), ''))
        if pa.types.is_boolean(c.type):
            vals = df[c.name]
            df[c.name] = pd.array(vals.ne(0), dtype='boolean')
            df.loc[vals.isna(), c.name] = pd.NA
        elif pa.types.is_integer(c.type):
            # out-of-range values are clamped (non-strict SQL mode)
            vals = pd.to_numeric(df[c.name])
            info = np.iinfo(c.type.to_pandas_dtype())
            out = (vals < info.min) | (vals > info.max)
            if out.any():
                logging.warning('{}.{}: {} values out of range for {}, clamped'
                                .format(table.name, c.name, out.sum(), c.type))
                vals = vals.clip(info.min, info.max)
            df[c.name] = vals
    for col, src in table.fill_null:
        df[col] = df[col].where(df[col].notna(), df[src])
    n_dupl = 0
    if table.key:
        dedup = df[table.key].copy()
        for k in table.key:
            if table.column(k).type == STR and table.column(k).ci:
                dedup[k] = dedup[k].str.lower().str.rstrip(' ')
        keep = ~dedup.duplicated(keep='first')
        n_dupl = int((~keep).sum())
        df = df[keep].sort_values(table.key, kind='stable')
    return df, n_dupl


def write_parquet(df, table, out_dir):
    pq.write_table(
        pa.Table.from_pandas(df[[c.name for c in table.columns]],
                             schema=table.schema(), preserve_index=False),
        os.path.join(out_dir, table.name + '.parquet'), compression='zstd')


def parse_arguments():
    parser = argparse.ArgumentParser(
        description='Convert the prepared tables (*.tbl.csv) to Parquet files.')
    parser.add_argument('tables', nargs='+', help='The tables to export.')
    parser.add_argument('-i', '--input-dir', default='data',
                        help='Directory containing the *.tbl.csv files.')
    parser.add_argument('-s', '--sql-dir',
                        default=os.path.join(os.path.dirname(__file__), '..',
                                             'tables'),
                        help='Directory containing the table definitions.')
    parser.add_argument('-o', '--output-dir', required=True)
    return parser.parse_args()


def main():
    args = parse_arguments()
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    os.makedirs(args.output_dir, exist_ok=True)

    names = [t for t in args.tables if t != 'dbmeta']
    tables = {}
    for name in set(names) | set(s for t in names
                                 for s in DERIVED_SOURCES.get(t, [])):
        table = parse_sql(os.path.join(args.sql_dir, name + '.sql'))
        if table is None or table.name != name:
            raise RuntimeError('{}.sql: no CREATE TABLE {}'.format(name, name))
        if not table.load and not table.derived:
            raise RuntimeError('{}: neither loaded from a file nor computed'
                               .format(name))
        tables[name] = table

    # keep in memory only what the computed tables need
    needed = set(s for t in names if tables[t].derived
                 for s in DERIVED_SOURCES.get(t, []))
    loaded, exported = {}, []
    for name in sorted(tables, key=lambda t: (t not in names, t)):
        table = tables[name]
        if table.derived:
            continue
        df, n_dupl = finalize(read_table(table, args.input_dir), table)
        if name in names:
            write_parquet(df, table, args.output_dir)
            exported.append(name)
            logging.info('{:<16} {:>10} rows ({} duplicate keys dropped)'
                         .format(name, len(df), n_dupl))
        if name in needed:
            loaded[name] = df
    for name in [t for t in names if tables[t].derived]:
        table = tables[name]
        df, _ = finalize(derive(name, loaded), table)
        write_parquet(df, table, args.output_dir)
        exported.append(name)
        logging.info('{:<16} {:>10} rows (computed)'.format(name, len(df)))

    # dbmeta: the tables exported now, plus those of earlier runs into the
    # same directory whose files are still there (e.g. `make parquet`
    # followed by `make parquet-emb`)
    dbmeta = parse_sql(os.path.join(args.sql_dir, 'dbmeta.sql'))
    now = datetime.now().replace(microsecond=0)
    df = pd.DataFrame({'table_name': sorted(['dbmeta'] + exported),
                       'last_modified': now, 'ready': True})
    old_path = os.path.join(args.output_dir, 'dbmeta.parquet')
    if os.path.exists(old_path):
        old = pq.read_table(old_path).to_pandas()
        old = old[~old['table_name'].isin(df['table_name'])
                  & old['table_name'].map(lambda t: os.path.exists(
                      os.path.join(args.output_dir, t + '.parquet')))]
        df = pd.concat([old, df]).sort_values('table_name')
    write_parquet(df, dbmeta, args.output_dir)


if __name__ == '__main__':
    main()
