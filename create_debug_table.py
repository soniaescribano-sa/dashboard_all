import os
import configparser
import mysql.connector
from mysql.connector import Error
from typing import Optional
import pandas as pd


# ------------------ CONFIG (edit) ------------------
SAVANA_INI = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"
LOCAL_INI  = "/Users/sonia.rodriguez/Documents/local_credentials.ini"

SAVANA_SCHEMA = "elephant"
LESIONS_TABLE = "lesions"

LOCAL_SCHEMA = "db_local"
LOCAL_TABLE  = "new_table"

BATCH_SIZE = 50000
DROP_AND_RECREATE = True

SUSPDIAGJACKNET_MAPPING_CSV = "../mapping/outcome_mappings/suspDiagJacknet_mapping.csv"

DESIRED_COLUMNS = [
    "caseId","dateCreated","caseStatus","organisation","uuid","parentOrganisation","lesionCount",
    "lesionIndex","bodyPart","description","dermAssessmentStatus","dateAssessedDERM","dermCaseId",
    "dermLesionId","suspDiagJacknet","suspDiagDERM","dateAssessedSADermatologist",
    "suspDiagClient_granular","mgmtOutcomeClient_simple","mgmtOutcomeSADermatologist_simple",
    "mgmtOutcome_SADermatologist_or_client","final_diagnosis_not_gt","final_diagnosis",
    "is_ground_truth_diagnosis","diagnosis_source",
]

PRIMARY_KEY = ["caseId", "lesionIndex"]

LESION_ORDER_DERM = ["MM", "SCC", "BCC", "IEC", "AK", "AN", "any_benign"]
SEVERITY_RANK = {diag: i for i, diag in enumerate(LESION_ORDER_DERM)}  # lower = worse


# ------------------ HELPERS ------------------
def q(name: str) -> str:
    return f"`{name.replace('`', '``')}`"

def load_ini(path: str) -> dict:
    cfg = configparser.ConfigParser()
    ok = cfg.read(path)
    if not ok:
        raise FileNotFoundError(f"Could not read ini file: {path}")
    if "mysql" not in cfg:
        raise KeyError(f"Missing [mysql] section in {path}")
    return {
        "host": cfg["mysql"].get("host"),
        "user": cfg["mysql"].get("user"),
        "password": cfg["mysql"].get("password"),
        "database": cfg["mysql"].get("database"),
        "port": cfg["mysql"].getint("port", fallback=3306),
    }

def drop_local_table(conn):
    cur = conn.cursor()
    cur.execute(f"DROP TABLE IF EXISTS {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)};")
    conn.commit()
    cur.close()
    print(f"Dropped table {LOCAL_SCHEMA}.{LOCAL_TABLE}")

def ensure_local_schema(conn):
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS {q(LOCAL_SCHEMA)};")
    conn.commit()
    cur.close()

def get_source_table_meta(conn, schema: str, table: str) -> dict:
    sql = """
        SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s;
    """
    cur = conn.cursor(dictionary=True)
    cur.execute(sql, [schema, table])
    rows = cur.fetchall()
    cur.close()
    return {r["COLUMN_NAME"]: r for r in rows}

def create_local_table(local_conn, lesions_meta: dict):
    ensure_local_schema(local_conn)

    col_lines = []
    for col in DESIRED_COLUMNS:
        if col in lesions_meta:
            r = lesions_meta[col]
            col_type = r["COLUMN_TYPE"]
            nullable = (r["IS_NULLABLE"] == "YES")
            default = r["COLUMN_DEFAULT"]

            line = f"{q(col)} {col_type} {'NULL' if nullable else 'NOT NULL'}"
            if default is not None:
                if isinstance(default, str) and default.upper() in {"CURRENT_TIMESTAMP", "CURRENT_TIMESTAMP()"}:
                    line += f" DEFAULT {default}"
                elif isinstance(default, (int, float)):
                    line += f" DEFAULT {default}"
                else:
                    esc = str(default).replace("\\", "\\\\").replace("'", "''")
                    line += f" DEFAULT '{esc}'"
            col_lines.append(line)
        else:
            if col == "is_ground_truth_diagnosis":
                col_lines.append(f"{q(col)} TINYINT(1) NULL")
            elif col.lower().startswith("date") or col.lower().endswith("date") or col.lower().endswith("_date"):
                col_lines.append(f"{q(col)} DATETIME NULL")
            else:
                col_lines.append(f"{q(col)} TEXT NULL")

    pk = ", ".join(q(c) for c in PRIMARY_KEY)
    create_sql = f"""
        CREATE TABLE IF NOT EXISTS {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} (
            {", ".join(col_lines)},
            PRIMARY KEY ({pk})
        );
    """
    cur = local_conn.cursor()
    cur.execute(create_sql)
    local_conn.commit()
    cur.close()
    print(f"Created {LOCAL_SCHEMA}.{LOCAL_TABLE} with PK({PRIMARY_KEY})")

def load_jacknet_mapping(path: str) -> dict:
    # ✅ make this robust
    if not path or not os.path.exists(path):
        print(f"⚠️ Mapping file not found: {path}. Will rank using raw values.")
        return {}

    df_map = pd.read_csv(path)
    df_map = df_map.iloc[:, :2].dropna(subset=[df_map.columns[0]])
    df_map.iloc[:, 0] = df_map.iloc[:, 0].astype("string").str.strip()
    df_map.iloc[:, 1] = df_map.iloc[:, 1].astype("string").str.strip()

    mapping = {}
    for _, row in df_map.iterrows():
        raw = row.iloc[0]
        mapped = row.iloc[1]
        if pd.notna(raw) and pd.notna(mapped):
            mapping[str(raw).strip()] = str(mapped).strip()
    print(f"Loaded {len(mapping)} mappings.")
    return mapping

def mapped_label(raw_val, mapping: dict) -> Optional[str]:
    if raw_val is None:
        return None
    s = str(raw_val).strip()
    if s == "" or s.upper() == "NULL":
        return None
    return mapping.get(s, s)

def severity_of(label: Optional[str]) -> int:
    if label is None:
        return 10**9
    return SEVERITY_RANK.get(label, 10**9)

def upsert_rows(local_conn, present_cols_in_lesions, rows):
    if not rows:
        return 0

    dst_cur = local_conn.cursor()

    insert_cols_sql = ", ".join(q(c) for c in DESIRED_COLUMNS)

    values_parts = []
    for c in DESIRED_COLUMNS:
        values_parts.append(f"%({c})s" if c in present_cols_in_lesions else "NULL")
    values_sql = ", ".join(values_parts)

    non_pk_present = [c for c in present_cols_in_lesions if c not in PRIMARY_KEY]
    updates_sql = ", ".join(f"{q(c)} = VALUES({q(c)})" for c in non_pk_present) if non_pk_present else ""

    upsert_sql = f"""
        INSERT INTO {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} ({insert_cols_sql})
        VALUES ({values_sql})
        ON DUPLICATE KEY UPDATE {updates_sql};
    """

    dst_cur.executemany(upsert_sql, rows)
    local_conn.commit()
    dst_cur.close()
    return len(rows)


def ingest_lesions_keep_worst(source_conn, local_conn, lesions_meta: dict, jacknet_map: dict):
    present_cols = [c for c in DESIRED_COLUMNS if c in lesions_meta]
    missing_cols = [c for c in DESIRED_COLUMNS if c not in lesions_meta]

    print("Columns filled from lesions:", present_cols)
    print("Columns left empty (NULL for now):", missing_cols)

    if any(pk not in present_cols for pk in PRIMARY_KEY):
        raise RuntimeError(f"Source lesions table must contain primary key columns: {PRIMARY_KEY}")

    select_cols_sql = ", ".join(q(c) for c in present_cols)
    select_sql = f"""
        SELECT {select_cols_sql}
        FROM {q(SAVANA_SCHEMA)}.{q(LESIONS_TABLE)}
        ORDER BY {q("caseId")}, {q("lesionIndex")};
    """

    src_cur = source_conn.cursor(dictionary=True)
    src_cur.execute(select_sql)

    total_fetched = 0
    total_written = 0
    total_filtered_out = 0

    current_key = None
    best_row = None
    best_sev = None

    to_write = []

    def flush_write_buffer():
        nonlocal total_written, to_write
        if to_write:
            total_written += upsert_rows(local_conn, present_cols, to_write)
            to_write = []

    while True:
        batch = src_cur.fetchmany(BATCH_SIZE)
        if not batch:
            break

        total_fetched += len(batch)

        for row in batch:
            key = (row.get("caseId"), row.get("lesionIndex"))

            # ✅ MAP FIRST, then rank, and store mapped value back into the row
            mapped_diag = mapped_label(row.get("suspDiagJacknet"), jacknet_map)
            row["suspDiagJacknet"] = mapped_diag  # <-- THIS is the key change
            sev = severity_of(mapped_diag)

            if current_key is None:
                current_key = key
                best_row = row
                best_sev = sev
                continue

            if key != current_key:
                to_write.append(best_row)
                if len(to_write) >= 5000:
                    flush_write_buffer()

                current_key = key
                best_row = row
                best_sev = sev
                continue

            # same key -> keep the WORST (lowest severity index)
            if sev < best_sev:
                total_filtered_out += 1
                best_row = row
                best_sev = sev
            else:
                total_filtered_out += 1

        print(f"Fetched {total_fetched} rows... (buffered best rows: {len(to_write)})")

    if best_row is not None:
        to_write.append(best_row)

    flush_write_buffer()
    src_cur.close()

    print(
        f"✅ Done lesions ingest with mapping+worst-filter.\n"
        f"   Total fetched from source: {total_fetched}\n"
        f"   Total written to local (unique keys): {total_written}\n"
        f"   Total filtered out (duplicates): {total_filtered_out}"
    )


# ------------------ RUN STEP 1 ------------------
if __name__ == "__main__":
    savana_cfg = load_ini(SAVANA_INI)
    local_cfg  = load_ini(LOCAL_INI)

    try:
        savana_conn = mysql.connector.connect(**savana_cfg)
        local_conn  = mysql.connector.connect(**local_cfg)

        try:
            if DROP_AND_RECREATE:
                drop_local_table(local_conn)

            lesions_meta = get_source_table_meta(savana_conn, SAVANA_SCHEMA, LESIONS_TABLE)
            create_local_table(local_conn, lesions_meta)

            jacknet_map = load_jacknet_mapping(SUSPDIAGJACKNET_MAPPING_CSV)

            ingest_lesions_keep_worst(savana_conn, local_conn, lesions_meta, jacknet_map)

        finally:
            savana_conn.close()
            local_conn.close()

    except Error as e:
        raise SystemExit(f"MySQL error: {e}")
