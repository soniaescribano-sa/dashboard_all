import configparser
import mysql.connector
from mysql.connector import Error

import pandas as pd
import numpy as np
import time

# ------ Configuration files and DB names and columns ------
SAVANA_INI = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"
LOCAL_INI  = "/Users/sonia.rodriguez/Documents/local_credentials.ini"

CARE_SETTINGS_FILE = "../mapping/care_settings/care_settings - care_setting_by_deployment_q4_2025.csv"

# Savana db and tables names
SAVANA_SCHEMA = "elephant"
LESIONS_TABLE  = "lesions"
HISTOLOGY_OUTCOMES_TABLE = "histology_outcomes"
FDS_OUTCOMES_TABLE = "fds_outcomes"
CASES_TABLE = "cases"

# Names for local DB (in the future this will be an extra table in Savana)
LOCAL_SCHEMA  = "db_local"
LOCAL_TABLE   = "new_table"

BATCH_SIZE = 50000

# Final columns for the db
FINAL_COLUMNS = [
    "caseId", "lesionIndex", "lesion_number",
    "organisation", "dateCreated", "uuid", "caseStatus", "bodyPart",
    "dermAssessmentStatus", "suspDiagJacknet", "suspDiagSADermatologist",
    "suspDiagothertextSA", "mgmtOutcomeSADermatologist", "suspDiagClient",
    "mgmtOutcomeClient", "exclusionDetails", "errorDetails",
    "consentAdditionalUseSA", "dermProductVersion", "lastSynced",
    "histo_location_freetext", "histo_location_suggested",
    "histo_diagnosis_freetext", "histo_diagnosis_suggested",
    "histo_diagnosis_suggested_derm", "staging", "histology_report_date",
    "date_added", "DERM_diagnosis", "QC_fail", "exclusion",
    "referral_date", "diagnosis_cancer_date", "diagnosis_not_cancer_date", "diagnosis_date",
    "ICD_10_code", "mgmtOutcomeDERM", "mgmtOutcomeLatest", "gender",
    "fitzpatrickSkinType", "dateOfBirth",
    "suspDiagClient_original", "suspDiagSADermatologist_original",
    "mgmtOutcomeClient_simple", "mgmtOutcomeSADermatologist_simple",
    "mgmtOutcome_SADermatologist_or_client",
    "final_diagnosis_not_gt", "ground_truth_diagnosis",
    "is_ground_truth_diagnosis", "diagnosis_source", "final_diagnosis"]

# Relevant columns in lesions table
LESIONS_COLUMNS = [
    "caseId",
    "lesionIndex",
    "organisation",
    "dateCreated",
    "uuid",
    "caseStatus",
    "bodyPart",
    "dermAssessmentStatus",
    "suspDiagJacknet",
    "suspDiagClient",
    "suspDiagSADermatologist",
    "mgmtOutcomeClient",
    "mgmtOutcomeSADermatologist",
    "exclusionDetails",
    "errorDetails",
    "consentAdditionalUseSA",
    "dermProductVersion",
    "lastSynced",
    "suspDiagothertextSA"]

# Relevant columns in fds table
FDS_OUTCOMES_COLUMNS = [
    "referral_date",
    "diagnosis_cancer_date",
    "diagnosis_not_cancer_date",
    "ICD_10_code"]

# Relevant columns in cases table
CASES_COLUMNS = [
    "mgmtOutcomeDERM",
    "mgmtOutcomeLatest",
    "gender",
    "fitzpatrickSkinType",
    "dateOfBirth"]

# Key identifiers of a lesion
PRIMARY_KEY = ["caseId", "lesionIndex"]

# Columns derived from SQL db directly
DERIVED_SQL = {
    "lesion_number": "CONCAT(`caseId`, '-', `lesionIndex`)",
    "suspDiagClient_original": "`suspDiagClient`",
    "suspDiagSADermatologist_original": "`suspDiagSADermatologist`",}

# Diagnosis hierarchy (more severe to less)
LESION_ORDER_DERM = ["MM", "SCC", "BCC", "IEC", "AK", "AN", "any_benign"]

# ------ Necessary functions and helpers for the code ------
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

# Drop local table: everytime we run the code new table is created
DROP_TABLE = True
def drop_local_table(conn):
    cur = conn.cursor()
    cur.execute(f"DROP TABLE IF EXISTS {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)};")
    conn.commit()
    cur.close()
    print(f"Dropped table {LOCAL_SCHEMA}.{LOCAL_TABLE}")


# Obtain all columns fom a certain database
def get_table_column_meta(conn, schema: str, table: str, columns: list[str]):
    placeholders = ",".join(["%s"] * len(columns))
    order = ",".join(["%s"] * len(columns))
    sql = f"""
        SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME IN ({placeholders})
        ORDER BY FIELD(COLUMN_NAME, {order});
    """
    params = [schema, table] + columns + columns

    cur = conn.cursor(dictionary=True)
    cur.execute(sql, params)
    rows = cur.fetchall()
    cur.close()

    found = {r["COLUMN_NAME"] for r in rows}
    missing = [c for c in columns if c not in found]
    if missing:
        raise RuntimeError(f"Missing columns in source {schema}.{table}: {missing}")
    return rows

# Make sure db we are gonna write to exists
def ensure_local_schema(conn):
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS {q(LOCAL_SCHEMA)};")
    conn.commit()
    cur.close()

# Create final table
def create_final_table(local_conn, source_meta_rows):
    ensure_local_schema(local_conn) #Check that db exists
    source_meta = {r["COLUMN_NAME"]: r for r in source_meta_rows}

    col_lines = []
    for col in FINAL_COLUMNS: #Add column names and respect types
        if col in source_meta:
            r = source_meta[col]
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
            if col in ("lesion_number", "ICD_10_code", "diagnosis_source", "DERM_diagnosis", "final_diagnosis_not_gt", "ground_truth_diagnosis"):
                col_lines.append(f"{q(col)} VARCHAR(255) NULL")
            elif col in ("QC_fail", "exclusion", "is_ground_truth_diagnosis"):
                col_lines.append(f"{q(col)} TINYINT(1) NULL")
            elif col.endswith("_date") or col in ("histology_report_date", "date_added"):
                col_lines.append(f"{q(col)} DATETIME NULL")
            else:
                col_lines.append(f"{q(col)} TEXT NULL")

    pk = ", ".join(q(c) for c in PRIMARY_KEY)
    columns_sql = ",\n            ".join(col_lines)

    create_sql = f"""
        CREATE TABLE IF NOT EXISTS {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} (
            {columns_sql},
            PRIMARY KEY ({pk})
        );
    """
    cur = local_conn.cursor()
    cur.execute(create_sql)
    local_conn.commit()
    cur.close()

# Handle diplicates for same caseID and lesionIndex
def check_for_duplicates_in_source(source_conn):
    cur = source_conn.cursor(dictionary=True)

    # Count total duplicates
    count_sql = f"""
        SELECT COUNT(*) as total_duplicate_groups
        FROM (
            SELECT caseId, lesionIndex
            FROM {q(SAVANA_SCHEMA)}.{q(LESIONS_TABLE)}
            GROUP BY caseId, lesionIndex
            HAVING COUNT(*) > 1
        ) as dup_groups;
    """
    cur.execute(count_sql)
    result = cur.fetchone()
    total_duplicate_groups = result['total_duplicate_groups']

    if total_duplicate_groups == 0:
        print("No duplicate (caseId, lesionIndex) combinations found in source.")
        cur.close()
        return False

    # Get all duplicates
    sql = f"""
        SELECT caseId, lesionIndex, COUNT(*) as count
        FROM {q(SAVANA_SCHEMA)}.{q(LESIONS_TABLE)}
        GROUP BY caseId, lesionIndex
        HAVING COUNT(*) > 1
        ORDER BY count DESC, caseId, lesionIndex;
    """

    cur.execute(sql)
    duplicates = cur.fetchall()
    cur.close()

    #print(f"Found {total_duplicate_groups} duplicate entries (caseId, lesionIndex)")
    # for idx, dup in enumerate(duplicates, 1):
    #     print(f"{idx:4d}. caseId={dup['caseId']}, lesionIndex={dup['lesionIndex']}, count={dup['count']}")
    # print(f"{'='*80}\n")
    return True

#Ingest lesions data into local table, keepign the worst case only per caseId-lesionIndex (using suspDiagJacknet)
def ingest_lesions_into_local(source_conn, local_conn):
    src_cur = source_conn.cursor(dictionary=True)
    dst_cur = local_conn.cursor()

    # Load suspDiagJacknet mapping to eliminate SKIN_LESION_
    DERM_mapping_file = "../mapping/outcome_mappings/suspDiagJacknet_mapping.csv"
    df_map = pd.read_csv(DERM_mapping_file)

    df_map = df_map.iloc[:, :2].dropna(subset=[df_map.columns[0]])
    df_map.iloc[:, 0] = df_map.iloc[:, 0].astype("string").str.strip()
    df_map.iloc[:, 1] = df_map.iloc[:, 1].astype("string").str.strip()

    # Create mapping dictionary
    jacknet_mapping = {}
    for idx, row in df_map.iterrows():
        raw_val = row.iloc[0]
        mapped_val = row.iloc[1]
        if pd.notna(raw_val) and pd.notna(mapped_val):
            jacknet_mapping[str(raw_val).strip()] = str(mapped_val).strip()

    # Create severity ranking
    hierarchy_rank = {diag: idx for idx, diag in enumerate(LESION_ORDER_DERM)}

    # Select all lesion columns from lesion table
    select_cols_sql = ", ".join(q(c) for c in LESIONS_COLUMNS)
    select_sql = f"SELECT {select_cols_sql} FROM {q(SAVANA_SCHEMA)}.{q(LESIONS_TABLE)};"

    src_cur.execute(select_sql)

    insert_cols_sql = ", ".join(q(c) for c in LESIONS_COLUMNS)
    values_sql = ", ".join(f"%({c})s" for c in LESIONS_COLUMNS)

    non_pk_cols = [c for c in LESIONS_COLUMNS if c not in PRIMARY_KEY]
    updates_sql = ", ".join(f"{q(c)} = VALUES({q(c)})" for c in non_pk_cols)

    insert_sql = f"""
        INSERT INTO {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} ({insert_cols_sql})
        VALUES ({values_sql})
        ON DUPLICATE KEY UPDATE {updates_sql};
    """

    total_fetched = 0
    total_inserted = 0

    # Define datetime columns that need validation
    datetime_columns = ['dateCreated', 'lastSynced', 'consentAdditionalUseSA']

    while True:
        batch = src_cur.fetchmany(BATCH_SIZE)
        if not batch:
            break

        total_fetched += len(batch)

        df_batch = pd.DataFrame(batch)

        # Fix invalid datetime values
        for col in datetime_columns:
            if col in df_batch.columns:
                # Replace invalid dates with None
                df_batch[col] = df_batch[col].apply(
                    lambda x: None if isinstance(x, str) and x.startswith('0001-') else x
                )
                # Also handle datetime objects with year < 2000
                df_batch[col] = df_batch[col].apply(
                    lambda x: None if hasattr(x, 'year') and x.year < 1900 else x
                )

        # Apply mapping to suspDiagJacknet
        df_batch['suspDiagJacknet_mapped'] = df_batch['suspDiagJacknet'].apply(
            lambda x: jacknet_mapping.get(str(x).strip() if pd.notna(x) else None, x)
        )

        # Add severity rank
        df_batch['severity'] = df_batch['suspDiagJacknet_mapped'].apply(
            lambda x: hierarchy_rank.get(x, 999999)  # 999999 for unmapped values
        )

        # Group by (caseId, lesionIndex) and keep only the row with worst outcome (minimum severity)
        df_filtered = df_batch.loc[df_batch.groupby(['caseId', 'lesionIndex'])['severity'].idxmin()]

        # Remove helper columns
        df_filtered = df_filtered.drop(columns=['suspDiagJacknet_mapped', 'severity'])

        # Convert back to list of dicts, handling NaN values
        filtered_batch = []
        for _, row in df_filtered.iterrows():
            row_dict = {}
            for col in LESIONS_COLUMNS:
                val = row[col]
                # Convert pandas NA/NaN to None for MySQL
                if pd.isna(val):
                    row_dict[col] = None
                else:
                    row_dict[col] = val
            filtered_batch.append(row_dict)

        # Insert the filtered batch
        if filtered_batch:
            dst_cur.executemany(insert_sql, filtered_batch)
            local_conn.commit()
            total_inserted += len(filtered_batch)

        #print(f"Processed {total_fetched} rows, inserted {total_inserted} rows (filtered {total_fetched - total_inserted} duplicates)...")

    src_cur.close()
    dst_cur.close()
    print(f" ✅ Lesions ingest done. Total rows inserted: {total_inserted} (out of {total_fetched} fetched) ")

# ?????
def compute_derived_sql(local_conn):
    cur = local_conn.cursor()
    for col, expr in DERIVED_SQL.items():
        sql = f"""
            UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
            SET {q(col)} = {expr}
            WHERE {q(col)} IS NULL OR {q(col)} = '';
        """
        cur.execute(sql)
        local_conn.commit()
        print(f"Computed derived column: {col}")
    cur.close()

# ------------------ HISTOLOGY DATA ------------------
SAVANA_HISTOLOGY_TABLE = "histology_outcomes"

HISTOLOGY_OUTCOMES_COLUMNS = [
    "histo_location_freetext",
    "histo_location_suggested",
    "histo_diagnosis_freetext",
    "histo_diagnosis_suggested",
    "histo_diagnosis_suggested_derm",
    "staging",
    "histology_report_date",
    "date_added"]

def ingest_histology_outcomes_into_final(source_conn, local_conn):
    src_cur = source_conn.cursor(dictionary=True)

    cols_sql = ", ".join(
        f"DATE({q(c)}) AS {q(c)}" if c == "histology_report_date" else q(c)
        for c in HISTOLOGY_OUTCOMES_COLUMNS
    )
    select_sql = f"""
        SELECT
            ov2_case_id AS caseId,
            ov2_lesion_number AS lesionIndex,
            {cols_sql}
        FROM {q(SAVANA_SCHEMA)}.{q(SAVANA_HISTOLOGY_TABLE)}
        WHERE ov2_case_id IS NOT NULL
          AND ov2_lesion_number IS NOT NULL;
    """
    src_cur.execute(select_sql)

    dst_cur = local_conn.cursor()

    insert_columns = ["caseId", "lesionIndex"] + HISTOLOGY_OUTCOMES_COLUMNS
    insert_cols_sql = ", ".join(q(c) for c in insert_columns)
    values_sql = ", ".join(f"%({c})s" for c in insert_columns)
    updates_sql = ", ".join(f"{q(c)} = VALUES({q(c)})" for c in HISTOLOGY_OUTCOMES_COLUMNS)

    upsert_sql = f"""
        INSERT INTO {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} ({insert_cols_sql})
        VALUES ({values_sql})
        ON DUPLICATE KEY UPDATE {updates_sql};
    """

    total = 0
    while True:
        batch = src_cur.fetchmany(BATCH_SIZE)
        if not batch:
            break

        # Normalize NaN to None
        for row in batch:
            for k, v in list(row.items()):
                if isinstance(v, float) and np.isnan(v):
                    row[k] = None

        dst_cur.executemany(upsert_sql, batch)
        local_conn.commit()
        total += len(batch)
        #print(f"Added/updated histology outcomes for {total} rows...")

    src_cur.close()
    dst_cur.close()
    print(f" ✅ Histology outcomes ingest done. Total rows processed: {total}")

# Apply mapping for histo_diagnosis_suggested_derm
def apply_histo_diagnosis_suggested_derm_mapping(local_conn_read, local_cfg, batch_size=BATCH_SIZE):
    mapping_file = "../mapping/outcome_mappings/histo_diagnosis_suggested_derm_mapping.csv"
    df_map = pd.read_csv(mapping_file)

    col_a = df_map.columns[0]
    col_b = df_map.columns[1]

    df_map[col_a] = df_map[col_a].astype("string").str.strip().str.lower()
    df_map[col_b] = df_map[col_b].astype("string").str.strip()

    df_map = df_map.dropna(subset=[col_a])
    map_a_to_c = dict(zip(df_map[col_a].astype(str), df_map[col_b]))

    select_sql = f"""
        SELECT caseId, lesionIndex, histo_diagnosis_suggested_derm
        FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        ORDER BY caseId, lesionIndex;
    """
    src_cur = local_conn_read.cursor(dictionary=True)
    src_cur.execute(select_sql)

    write_conn = mysql.connector.connect(**local_cfg)
    upd_cur = write_conn.cursor()

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET histo_diagnosis_suggested_derm = %(histo_diagnosis_suggested_derm)s
        WHERE caseId = %(caseId)s AND lesionIndex = %(lesionIndex)s;
    """

    total = 0
    try:
        while True:
            rows = src_cur.fetchmany(batch_size)
            if not rows:
                break

            df = pd.DataFrame(rows)
            src = df["histo_diagnosis_suggested_derm"].astype("string").str.strip().str.lower()
            mapped = src.map(map_a_to_c).fillna(src)
            mapped = mapped.replace(r"^\s*$", np.nan, regex=True)

            payload = []
            for (caseId, lesionIndex, val) in zip(df["caseId"], df["lesionIndex"], mapped):
                if pd.isna(val):
                    val = None
                payload.append({
                    "caseId": caseId,
                    "lesionIndex": lesionIndex,
                    "histo_diagnosis_suggested_derm": val
                })

            upd_cur.executemany(update_sql, payload)
            write_conn.commit()

            total += len(payload)
            print(f"  - Applied histo_diagnosis_suggested_derm mapping for {total} rows...")

    finally:
        src_cur.close()
        upd_cur.close()
        write_conn.close()

# ------------------ FDS DATA ------------------
def ingest_fds_outcomes_into_final(source_conn, local_conn, care_settings_file=CARE_SETTINGS_FILE):
    """
    Ingest FDS outcomes with proper date-based matching logic.
    Determines care setting per case based on organisation.
    Optimized to process by organisation first, then by cases.

    Args:
        source_conn: Source database connection (for FDS table)
        local_conn: Local database connection (for lesions table)
        care_settings_file: Path to care settings CSV file
    """

    # Load care settings master file
    df_care_master = pd.read_csv(care_settings_file)

    # Create lookup dictionaries for quick access
    care_setting_lookup = dict(zip(df_care_master['organisation'], df_care_master['CS']))
    autonomous_lookup = dict(zip(df_care_master['organisation'], df_care_master['Autonomous']))

    # Use LOCAL connection to read lesions
    local_cur = local_conn.cursor(dictionary=True)

    # Step 1: Get all lesions with their dates and organisation FROM LOCAL TABLE
    lesion_sql = f"""
        SELECT caseId, lesionIndex, dateCreated, organisation
        FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        ORDER BY organisation, caseId, dateCreated
    """
    local_cur.execute(lesion_sql)
    lesions = local_cur.fetchall()


    df_lesions = pd.DataFrame(lesions)
    df_lesions['dateCreated'] = pd.to_datetime(df_lesions['dateCreated'])

    # Add care setting info to lesions ONCE for all rows
    df_lesions['care_setting'] = df_lesions['organisation'].map(care_setting_lookup)
    df_lesions['autonomous'] = df_lesions['organisation'].map(autonomous_lookup)
    df_lesions['primary_care'] = df_lesions['care_setting'].apply(lambda x: "Yes" if x == 1 else "No")

    # Organisations not found in care settings
    missing_orgs = df_lesions[df_lesions['care_setting'].isna()]['organisation'].unique()
    if len(missing_orgs) > 0:
        print(f"⚠️  WARNING: {len(missing_orgs)} organisations not found in care settings file")
        #print(f"WARNING: The following organisations not found in care settings file: {missing_orgs}")
        # Remove rows with missing care settings
        df_lesions = df_lesions[df_lesions['care_setting'].notna()]


    # Step 2: Get ALL FDS records for cases in our lesions table FROM SOURCE
    case_ids = df_lesions['caseId'].unique().tolist()

    # Now use SOURCE connection to read FDS table
    src_cur = source_conn.cursor(dictionary=True)

    cols_sql = ", ".join(q(c) for c in FDS_OUTCOMES_COLUMNS)

    # Create placeholders for IN clause
    placeholders = ','.join(['%s'] * len(case_ids))

    # fds_sql = f"""
    #     SELECT
    #         ov2_case_id AS caseId,
    #         {cols_sql}
    #     FROM {q(SAVANA_SCHEMA)}.{q(FDS_OUTCOMES_TABLE)}
    #     WHERE ov2_case_id IN ({placeholders})
    #       AND (diagnosis_cancer_date IS NOT NULL
    #            OR diagnosis_not_cancer_date IS NOT NULL)
    # """
    fds_sql = f"""
        SELECT
            ov2_case_id AS caseId,
            {cols_sql}
        FROM {q(SAVANA_SCHEMA)}.{q(FDS_OUTCOMES_TABLE)}
        WHERE ov2_case_id IN ({placeholders})
          AND (
                (diagnosis_cancer_date IS NOT NULL AND diagnosis_cancer_date != '0000-00-00')
                OR
                (diagnosis_not_cancer_date IS NOT NULL AND diagnosis_not_cancer_date != '0000-00-00')
              )
    """
    src_cur.execute(fds_sql, case_ids)
    fds_records = src_cur.fetchall()

    src_cur.close()
    local_cur.close()

    if not fds_records:
        print("No FDS records found for matching")
        return

    df_fds = pd.DataFrame(fds_records)

    # Remove duplicates
    df_fds = df_fds.drop_duplicates()

    # Convert dates
    # In ingest_fds_outcomes_into_final, after building df_fds and converting dates:

    df_fds['referral_date'] = pd.to_datetime(df_fds['referral_date'], errors='coerce')
    df_fds['diagnosis_cancer_date'] = pd.to_datetime(df_fds['diagnosis_cancer_date'], errors='coerce')
    df_fds['diagnosis_not_cancer_date'] = pd.to_datetime(df_fds['diagnosis_not_cancer_date'], errors='coerce')

    # ADD: nullify 0000-00-00 sentinel values the connector converts to 0001-01-01
    SENTINEL = pd.Timestamp('0001-01-01')
    for col in ['referral_date', 'diagnosis_cancer_date', 'diagnosis_not_cancer_date']:
        df_fds[col] = df_fds[col].where(df_fds[col] > SENTINEL, other=pd.NaT)

    # Create combined diagnosis date (prioritise cancer date)
    df_fds['diagnosis_date'] = df_fds['diagnosis_cancer_date'].fillna(df_fds['diagnosis_not_cancer_date'])
    df_fds['diagnosis_type'] = df_fds['diagnosis_cancer_date'].notna().map({True: 'cancer', False: 'not_cancer'})

    # Step 3: Match FDS records to lesions - OPTIMIZED BY ORGANISATION
    matched_records = []

    # Group by organisation first to minimize lookups
    orgs = df_lesions['organisation'].unique()
    print(f"Processing {len(orgs)} organisations with {df_lesions['care_setting'].nunique()} different care settings...")

    for org_idx, organisation in enumerate(orgs, 1):
        # Get all lesions for this organisation
        org_lesions = df_lesions[df_lesions['organisation'] == organisation].copy()

        # Get care setting for this organisation (same for all cases in this org)
        primary_care = org_lesions['primary_care'].iloc[0]
        care_setting = org_lesions['care_setting'].iloc[0]

        print(f"  [{org_idx}/{len(orgs)}] Processing {organisation} (Care Setting {care_setting}, Primary: {primary_care})...")

        # Get all case IDs for this organisation
        org_case_ids = org_lesions['caseId'].unique()

        # Get FDS records for these cases
        org_fds = df_fds[df_fds['caseId'].isin(org_case_ids)].copy()

        # if org_fds.empty:
        #     print(f"      No FDS records found for {organisation}")
        #     continue

        # Process each case within this organisation
        cases_processed = 0
        for case_id, case_lesions in org_lesions.groupby('caseId'):
            lesion_dates = case_lesions['dateCreated'].values
            fds_for_case = org_fds[org_fds['caseId'] == case_id].copy()

            if fds_for_case.empty:
                continue

            # Prioritize cancer diagnoses over non-cancer (R code lines 305-311)
            if fds_for_case['diagnosis_cancer_date'].notna().any():
                fds_for_case = fds_for_case[fds_for_case['diagnosis_cancer_date'].notna()]

            # For each lesion date, find closest FDS match
            for lesion_date in lesion_dates:
                lesion_date_dt = pd.Timestamp(lesion_date)

                if primary_care == "Yes":
                    # PRIMARY CARE: diagnosis date must be AFTER lesion creation (or within 30 days before)
                    # R code line 318: filtered_rows <- matched_rows[diagnosis_date > (dateCreated_OV2 - 30)]
                    valid_fds = fds_for_case[
                        fds_for_case['diagnosis_date'] > (lesion_date_dt - pd.Timedelta(days=30))
                    ].copy()
                else:
                    # SECONDARY CARE: referral date must be BEFORE lesion creation (or within 7 days after)
                    # R code line 368: valid_matches <- referral_rows[referral_date <= (date_val+7)]
                    valid_fds = fds_for_case[
                        fds_for_case['referral_date'] <= (lesion_date_dt + pd.Timedelta(days=7))
                    ].copy()

                if not valid_fds.empty:
                    # Find closest match by date difference (R code lines 322-324 or 369-371)
                    valid_fds['date_diff'] = (valid_fds['diagnosis_date'] - lesion_date_dt).abs()
                    closest_idx = valid_fds['date_diff'].idxmin()
                    closest = valid_fds.loc[closest_idx]

                    matched_records.append({
                        'caseId': case_id,
                        'referral_date': closest['referral_date'],
                        'diagnosis_cancer_date': closest['diagnosis_cancer_date'],
                        'diagnosis_not_cancer_date': closest['diagnosis_not_cancer_date'],
                        'diagnosis_date': closest['diagnosis_date'],
                        'ICD_10_code': closest['ICD_10_code']
                    })
                    cases_processed += 1
                    break

        # print(f"      Matched {cases_processed} cases for {organisation}")

    # Step 4: Update database with matched records
    if not matched_records:
        print("No FDS matches found after date filtering")
        return

    print(f"\nTotal FDS records matched: {len(matched_records)}")

    # Remove duplicates by caseId (R code line 379)
    df_matched = pd.DataFrame(matched_records)
    df_matched = df_matched.drop_duplicates(subset=['caseId'])

    print(f"After deduplication: {len(df_matched)} unique cases")

    # Convert None to proper NULL for database
    df_matched = df_matched.where(pd.notna(df_matched), None)

    dst_cur = local_conn.cursor()  # Write cursor for local table
    set_sql = ", ".join(f"{q(c)} = %({c})s" for c in FDS_OUTCOMES_COLUMNS)

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET {set_sql}
        WHERE {q('caseId')} = %(caseId)s;
    """

    payload = df_matched.to_dict('records')

    total = 0
    for i in range(0, len(payload), BATCH_SIZE):
        batch = payload[i:i+BATCH_SIZE]
        dst_cur.executemany(update_sql, batch)
        local_conn.commit()
        total += len(batch)
        print(f"Updated FDS outcomes for {total} cases...")

    dst_cur.close()
    print(f"FDS outcomes ingest done. Total matched records: {len(matched_records)}")


# ------------------ MAPPINGS ------------------
def apply_suspDiagClient_mapping_from_csv_python(local_conn_read, local_cfg, batch_size=BATCH_SIZE):
    mapping_file = "../mapping/outcome_mappings/suspDiagClient_mapping.csv"
    df_map = pd.read_csv(mapping_file)

    col_a = df_map.columns[0]
    col_c = df_map.columns[2]

    df_map[col_a] = df_map[col_a].astype("string").str.strip().str.lower()
    df_map[col_c] = df_map[col_c].astype("string").str.strip()

    df_map = df_map.dropna(subset=[col_a])
    map_a_to_c = dict(zip(df_map[col_a].astype(str), df_map[col_c]))

    select_sql = f"""
        SELECT caseId, lesionIndex, suspDiagClient_original
        FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        ORDER BY caseId, lesionIndex;
    """
    src_cur = local_conn_read.cursor(dictionary=True)
    src_cur.execute(select_sql)

    write_conn = mysql.connector.connect(**local_cfg)
    upd_cur = write_conn.cursor()

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET suspDiagClient = %(suspDiagClient)s
        WHERE caseId = %(caseId)s AND lesionIndex = %(lesionIndex)s;
    """

    total = 0
    try:
        while True:
            rows = src_cur.fetchmany(batch_size)
            if not rows:
                break

            df = pd.DataFrame(rows)
            src = df["suspDiagClient_original"].astype("string").str.strip().str.lower()
            mapped = src.map(map_a_to_c) #.fillna(src)
            mapped = mapped.replace(r"^\s*$", np.nan, regex=True)

            payload = []
            for (caseId, lesionIndex, val) in zip(df["caseId"], df["lesionIndex"], mapped):
                if pd.isna(val):
                    val = None
                payload.append(
                    {"caseId": caseId, "lesionIndex": lesionIndex, "suspDiagClient": val}
                )

            upd_cur.executemany(update_sql, payload)
            write_conn.commit()

            total += len(payload)
            print(f"Applied suspDiagClient mapping for {total} rows...")

    finally:
        src_cur.close()
        upd_cur.close()
        write_conn.close()

    print("Applied suspDiagClient mapping from CSV (A->C) using Python")

def apply_suspDiagJacknet_mapping_from_csv(local_conn):
    DERM_mapping_file = "../mapping/outcome_mappings/suspDiagJacknet_mapping.csv"
    df_map = pd.read_csv(DERM_mapping_file)

    df_map = df_map.iloc[:, :2].dropna(subset=[df_map.columns[0]])
    df_map.iloc[:, 0] = df_map.iloc[:, 0].astype("string").str.strip()
    df_map.iloc[:, 1] = df_map.iloc[:, 1].astype("string").str.strip()
    df_map = df_map.astype(object).where(pd.notna(df_map), None)

    mapping_rows = list(df_map.itertuples(index=False, name=None))

    cur = local_conn.cursor()
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_suspDiagJacknet_map (
            raw_value VARCHAR(255) PRIMARY KEY,
            mapped_value VARCHAR(255)
        );
    """)
    cur.executemany(
        "INSERT INTO tmp_suspDiagJacknet_map (raw_value, mapped_value) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE mapped_value = VALUES(mapped_value)",
        mapping_rows
    )

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} t
        LEFT JOIN tmp_suspDiagJacknet_map m
            ON TRIM(t.suspDiagJacknet) = TRIM(m.raw_value)
        SET t.suspDiagJacknet = COALESCE(NULLIF(m.mapped_value,''), t.suspDiagJacknet);
    """
    cur.execute(update_sql)
    local_conn.commit()
    cur.close()
    print("Applied suspDiagJacknet mapping from CSV")


def filter_worst_suspDiagJacknet(local_conn):
    """
    Filter to keep only the worst suspDiagJacknet diagnosis per (caseId, lesionIndex).

    Order from worst to best: MM, SCC, BCC, IEC, AK, AN, any_benign

    If there are multiple rows with the same (caseId, lesionIndex) and different
    suspDiagJacknet values, this keeps only the row with the worst diagnosis.
    """
    cur = local_conn.cursor()

    # Create temporary table with severity rankings
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_diagnosis_severity (
            diagnosis VARCHAR(255) PRIMARY KEY,
            hierarchy_rank INT
        );
    """)

    # Insert severity rankings (lower number = worse diagnosis)
    severity_data = [(diag, idx + 1) for idx, diag in enumerate(LESION_ORDER_DERM)]
    cur.executemany(
        "INSERT INTO tmp_diagnosis_severity (diagnosis, hierarchy_rank) VALUES (%s, %s)",
        severity_data
    )

    # Create a table with the rows to DELETE (not keep)
    # First, create a staging table with all rows and their severity
    cur.execute(f"""
        CREATE TEMPORARY TABLE tmp_all_rows_with_severity AS
        SELECT
            t.caseId,
            t.lesionIndex,
            t.uuid,
            COALESCE(s.hierarchy_rank, 999999) as hierarchy_rank
        FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} t
        LEFT JOIN tmp_diagnosis_severity s
            ON t.suspDiagJacknet = s.diagnosis;
    """)

    # Find the minimum (worst) severity per group
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_min_severity_per_group AS
        SELECT
            caseId,
            lesionIndex,
            MIN(hierarchy_rank) as min_severity
        FROM tmp_all_rows_with_severity
        GROUP BY caseId, lesionIndex;
    """)

    # Identify rows to DELETE (those that don't have the worst diagnosis)
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_rows_to_delete AS
        SELECT a.caseId, a.lesionIndex, a.uuid
        FROM tmp_all_rows_with_severity a
        INNER JOIN tmp_min_severity_per_group m
            ON a.caseId = m.caseId
            AND a.lesionIndex = m.lesionIndex
        WHERE a.hierarchy_rank > m.min_severity;
    """)

    # Delete the rows that are NOT the worst
    delete_sql = f"""
        DELETE t
        FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} t
        INNER JOIN tmp_rows_to_delete d
            ON t.caseId = d.caseId
            AND t.lesionIndex = d.lesionIndex
            AND t.uuid = d.uuid;
    """
    cur.execute(delete_sql)
    rows_deleted = cur.rowcount

    # Clean up temporary tables
    cur.execute("DROP TEMPORARY TABLE IF EXISTS tmp_diagnosis_severity;")
    cur.execute("DROP TEMPORARY TABLE IF EXISTS tmp_all_rows_with_severity;")
    cur.execute("DROP TEMPORARY TABLE IF EXISTS tmp_min_severity_per_group;")
    cur.execute("DROP TEMPORARY TABLE IF EXISTS tmp_rows_to_delete;")

    local_conn.commit()
    cur.close()

    print(f"Filtered suspDiagJacknet: kept worst diagnosis per (caseId, lesionIndex). Deleted {rows_deleted} rows.")


def apply_mgmtOutcomeClient_simple_mapping_from_csv(local_conn):
    mapping_file = "../mapping/outcome_mappings/mgm_SA_dermatologist_Client_dermatologist - QuickSightMaster.csv"
    df = pd.read_csv(mapping_file)

    df.iloc[:, 0] = df.iloc[:, 0].astype("string").str.strip()
    df.iloc[:, 1] = (
        df.iloc[:, 1].astype("string").str.strip()
        .str.replace(r"^CLIENT\s*", "", regex=True)
        .str.replace(r"^SAFETY NET\s*", "", regex=True)
    )
    df.iloc[:, 2] = df.iloc[:, 2].astype("string").str.strip()

    df = df.iloc[:, :3].astype(object).where(pd.notna(df), None)

    df_c = df[[df.columns[2], df.columns[0]]].dropna(subset=[df.columns[2], df.columns[0]])
    rows_c = list(df_c.itertuples(index=False, name=None))

    df_b = df[[df.columns[1], df.columns[0]]].dropna(subset=[df.columns[1], df.columns[0]])
    rows_b = list(df_b.itertuples(index=False, name=None))

    cur = local_conn.cursor()
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_mgmt_c (
            raw_value VARCHAR(255) PRIMARY KEY,
            mapped_value VARCHAR(255)
        );
    """)
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_mgmt_b (
            raw_value VARCHAR(255) PRIMARY KEY,
            mapped_value VARCHAR(255)
        );
    """)

    cur.executemany(
        "INSERT INTO tmp_mgmt_c (raw_value, mapped_value) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE mapped_value = VALUES(mapped_value)",
        rows_c
    )
    cur.executemany(
        "INSERT INTO tmp_mgmt_b (raw_value, mapped_value) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE mapped_value = VALUES(mapped_value)",
        rows_b
    )

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} t
        LEFT JOIN tmp_mgmt_c mc
            ON TRIM(t.mgmtOutcomeClient) = TRIM(mc.raw_value)
        LEFT JOIN tmp_mgmt_b mb
            ON TRIM(t.mgmtOutcomeClient) = TRIM(mb.raw_value)
        SET t.mgmtOutcomeClient_simple =
            CASE
                WHEN t.mgmtOutcomeClient IS NULL OR TRIM(t.mgmtOutcomeClient) = '' THEN 'no_outcome'
                ELSE COALESCE(NULLIF(mc.mapped_value,''), NULLIF(mb.mapped_value,''), TRIM(t.mgmtOutcomeClient))
            END;
    """
    cur.execute(update_sql)
    local_conn.commit()
    cur.close()
    print("Applied mgmtOutcomeClient -> mgmtOutcomeClient_simple mapping (C first, then B, last-wins)")

def apply_mgmtOutcomeSADermatologist_simple_mapping_from_csv(local_conn):
    mapping_file = "../mapping/outcome_mappings/mgm_SA_dermatologist_Client_dermatologist - QuickSightMaster.csv"
    df = pd.read_csv(mapping_file)

    df.iloc[:, 0] = df.iloc[:, 0].astype("string").str.strip()
    df.iloc[:, 1] = (
        df.iloc[:, 1].astype("string").str.strip()
        .str.replace(r"^CLIENT\s*", "", regex=True)
        .str.replace(r"^SAFETY NET\s*", "", regex=True)
    )
    df.iloc[:, 2] = df.iloc[:, 2].astype("string").str.strip()

    df = df.iloc[:, :3].astype(object).where(pd.notna(df), None)

    df_c = df[[df.columns[2], df.columns[0]]].dropna(subset=[df.columns[2], df.columns[0]])
    rows_c = list(df_c.itertuples(index=False, name=None))

    df_b = df[[df.columns[1], df.columns[0]]].dropna(subset=[df.columns[1], df.columns[0]])
    rows_b = list(df_b.itertuples(index=False, name=None))

    cur = local_conn.cursor()
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_mgmt_c2 (
            raw_value VARCHAR(255) PRIMARY KEY,
            mapped_value VARCHAR(255)
        );
    """)
    cur.execute("""
        CREATE TEMPORARY TABLE tmp_mgmt_b2 (
            raw_value VARCHAR(255) PRIMARY KEY,
            mapped_value VARCHAR(255)
        );
    """)

    cur.executemany(
        "INSERT INTO tmp_mgmt_c2 (raw_value, mapped_value) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE mapped_value = VALUES(mapped_value)",
        rows_c
    )
    cur.executemany(
        "INSERT INTO tmp_mgmt_b2 (raw_value, mapped_value) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE mapped_value = VALUES(mapped_value)",
        rows_b
    )

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)} t
        LEFT JOIN tmp_mgmt_c2 mc
            ON TRIM(t.mgmtOutcomeSADermatologist) = TRIM(mc.raw_value)
        LEFT JOIN tmp_mgmt_b2 mb
            ON TRIM(t.mgmtOutcomeSADermatologist) = TRIM(mb.raw_value)
        SET t.mgmtOutcomeSADermatologist_simple =
            CASE
                WHEN t.mgmtOutcomeSADermatologist IS NULL OR TRIM(t.mgmtOutcomeSADermatologist) = '' THEN 'no_outcome'
                ELSE COALESCE(NULLIF(mc.mapped_value,''), NULLIF(mb.mapped_value,''), TRIM(t.mgmtOutcomeSADermatologist))
            END;
    """
    cur.execute(update_sql)
    local_conn.commit()
    cur.close()
    print("Applied mgmtOutcomeSADermatologist → mgmtOutcomeSADermatologist_simple mapping")

def compute_mgmtOutcome_SADermatologist_or_client(local_conn):
    cur = local_conn.cursor()
    sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET mgmtOutcome_SADermatologist_or_client =
            CASE
                WHEN mgmtOutcomeClient_simple IS NOT NULL
                     AND TRIM(mgmtOutcomeClient_simple) <> ''
                     AND mgmtOutcomeClient_simple <> 'no_outcome'
                THEN mgmtOutcomeClient_simple
                ELSE mgmtOutcomeSADermatologist_simple
            END;
    """
    cur.execute(sql)
    local_conn.commit()
    cur.close()
    print("Computed mgmtOutcome_SADermatologist_or_client")

def set_DERM_diagnosis_after_jacknet_mapping(local_conn):
    cur = local_conn.cursor()
    sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET {q("DERM_diagnosis")} = {q("suspDiagJacknet")}
        WHERE {q("suspDiagJacknet")} IS NOT NULL
          AND TRIM({q("suspDiagJacknet")}) <> '';
    """
    cur.execute(sql)
    local_conn.commit()
    cur.close()
    print("Set DERM_diagnosis from mapped suspDiagJacknet")






#




def ingest_cases_into_final(source_conn, local_conn):
    src_cur = source_conn.cursor(dictionary=True)
    cols_sql = ", ".join(q(c) for c in CASES_COLUMNS)

    select_sql = f"""
        SELECT
            caseId,
            {cols_sql}
        FROM {q(SAVANA_SCHEMA)}.{q(CASES_TABLE)}
        WHERE caseId IS NOT NULL
    """
    src_cur.execute(select_sql)

    dst_cur = local_conn.cursor()
    set_sql = ", ".join(f"{q(c)} = %({c})s" for c in CASES_COLUMNS)

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET {set_sql}
        WHERE {q('caseId')} = %(caseId)s;
    """

    total = 0
    while True:
        batch = src_cur.fetchmany(BATCH_SIZE)
        if not batch:
            break
        dst_cur.executemany(update_sql, batch)
        local_conn.commit()
        total += len(batch)
        print(f"Added/updated cases outcomes for {total} rows...")

    src_cur.close()
    dst_cur.close()
    print(f"cases outcomes ingest done. Total rows processed: {total}")



def mapping_fitzpatrick(local_conn_read, local_cfg, batch_size=BATCH_SIZE):
    mapping_file = "../mapping/outcome_mappings/fitzpatrickSkinType_mapping.csv"
    df_map = pd.read_csv(mapping_file)

    # Column A = source value, Column B = mapped integer
    col_a = df_map.columns[0]
    col_b = df_map.columns[1]

    # Normalize A for matching; ensure B is integer (or nullable int)
    df_map[col_a] = df_map[col_a].astype("string").str.strip().str.lower()
    df_map[col_b] = pd.to_numeric(df_map[col_b], errors="coerce").astype("Int64")

    df_map = df_map.dropna(subset=[col_a])
    map_a_to_b = dict(zip(df_map[col_a].astype(str), df_map[col_b]))

    select_sql = f"""
        SELECT caseId, lesionIndex, fitzpatrickSkinType
        FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        ORDER BY caseId, lesionIndex;
    """
    src_cur = local_conn_read.cursor(dictionary=True)
    src_cur.execute(select_sql)

    write_conn = mysql.connector.connect(**local_cfg)
    upd_cur = write_conn.cursor()

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET fitzpatrickSkinType = %(fitzpatrickSkinType)s
        WHERE caseId = %(caseId)s AND lesionIndex = %(lesionIndex)s;
    """

    total = 0
    try:
        while True:
            rows = src_cur.fetchmany(batch_size)
            if not rows:
                break

            df = pd.DataFrame(rows)

            # Normalize source column same way as mapping keys
            src = df["fitzpatrickSkinType"].astype("string").str.strip().str.lower()

            mapped = src.map(map_a_to_b)
            # Treat blanks as NULL
            mapped = mapped.replace(r"^\s*$", np.nan, regex=True)

            payload = []
            for (caseId, lesionIndex, val) in zip(df["caseId"], df["lesionIndex"], mapped):
                # pandas nullable Int64 -> python int / None
                if pd.isna(val):
                    val = None
                else:
                    val = int(val)
                payload.append(
                    {"caseId": caseId, "lesionIndex": lesionIndex, "fitzpatrickSkinType": val}
                )

            upd_cur.executemany(update_sql, payload)
            write_conn.commit()

            total += len(payload)
            print(f"Applied fitzpatrickSkinType mapping for {total} rows...")

    finally:
        src_cur.close()
        upd_cur.close()
        write_conn.close()

    print("Applied fitzpatrickSkinType mapping from CSV (A->B)")




def copy_suspDiagSADermatologist_to_original(local_conn):
    cur = local_conn.cursor()
    sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET suspDiagSADermatologist_original = suspDiagSADermatologist
        WHERE suspDiagSADermatologist_original IS NULL OR suspDiagSADermatologist_original = '';
    """
    cur.execute(sql)
    local_conn.commit()
    cur.close()
    print("Copied suspDiagSADermatologist to suspDiagSADermatologist_original")

def apply_suspDiagSADermatologist_mapping_from_csv_python(local_conn_read, local_cfg, batch_size=BATCH_SIZE):
    mapping_file = "../mapping/outcome_mappings/suspDiagSADermatologist_mapping.csv"
    df_map = pd.read_csv(mapping_file)

    col_a = df_map.columns[0]
    col_c = df_map.columns[2]

    df_map[col_a] = df_map[col_a].astype("string").str.strip().str.lower()
    df_map[col_c] = df_map[col_c].astype("string").str.strip()

    df_map = df_map.dropna(subset=[col_a])
    map_a_to_c = dict(zip(df_map[col_a].astype(str), df_map[col_c]))

    select_sql = f"""
        SELECT caseId, lesionIndex, suspDiagSADermatologist
        FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        ORDER BY caseId, lesionIndex;
    """
    src_cur = local_conn_read.cursor(dictionary=True)
    src_cur.execute(select_sql)

    write_conn = mysql.connector.connect(**local_cfg)
    upd_cur = write_conn.cursor()

    update_sql = f"""
        UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
        SET suspDiagSADermatologist = %(suspDiagSADermatologist)s
        WHERE caseId = %(caseId)s AND lesionIndex = %(lesionIndex)s;
    """

    total = 0
    try:
        while True:
            rows = src_cur.fetchmany(batch_size)
            if not rows:
                break

            df = pd.DataFrame(rows)

            src = df["suspDiagSADermatologist"].astype("string").str.strip().str.lower()
            mapped = src.map(map_a_to_c) #.fillna(src)
            mapped = mapped.replace(r"^\s*$", np.nan, regex=True)

            payload = []
            for (caseId, lesionIndex, val) in zip(df["caseId"], df["lesionIndex"], mapped):
                if pd.isna(val):
                    val = None
                payload.append(
                    {"caseId": caseId, "lesionIndex": lesionIndex, "suspDiagSADermatologist": val}
                )

            upd_cur.executemany(update_sql, payload)
            write_conn.commit()

            total += len(payload)
            print(f"Applied suspDiagSADermatologist mapping for {total} rows...")

    finally:
        src_cur.close()
        upd_cur.close()
        write_conn.close()

    print("Applied suspDiagSADermatologist mapping from CSV (A->C)")

# ------------------ GROUND TRUTH (PYTHON) - FIXED ------------------
def _clean_series(s: pd.Series) -> pd.Series:
    """Clean series: strip strings, treat literal 'NULL' and empty strings as None"""
    out = s.astype("object")
    out = out.where(pd.notna(out), None)
    out = out.apply(lambda x: x.strip() if isinstance(x, str) else x)
    out = out.replace({"": None, "NULL": None})
    return out

def _to_datetime_safe(s: pd.Series) -> pd.Series:
    """Convert to datetime, handling various formats and missing values"""
    return pd.to_datetime(s, errors="coerce")


def _compute_ground_truth_batch(df_full: pd.DataFrame) -> pd.DataFrame:
    """
    Translation of R code - FIXED VERSION matching R logic exactly
    """
    needed = [
        "caseId","lesionIndex", "dermAssessmentStatus",
        "suspDiagJacknet","suspDiagSADermatologist","suspDiagClient",
        "histo_diagnosis_suggested_derm","histo_diagnosis_suggested","staging",
        "diagnosis_not_cancer_date","diagnosis_cancer_date",
        "suspDiagClient_original"  # Make sure this is included
    ]
    for c in needed:
        if c not in df_full.columns:
            df_full[c] = None

    # Clean label columns
    for c in [
        "suspDiagJacknet","suspDiagSADermatologist","suspDiagClient",
        "histo_diagnosis_suggested_derm","histo_diagnosis_suggested","staging"
    ]:
        df_full[c] = _clean_series(df_full[c])

    # Parse dates
    df_full["diagnosis_not_cancer_date"] = _to_datetime_safe(df_full["diagnosis_not_cancer_date"])
    df_full["diagnosis_cancer_date"] = _to_datetime_safe(df_full["diagnosis_cancer_date"])


    # ADD THIS: clean sentinel dates from DB (0000-00-00 stored as 0001-01-01 by connector)
    for col in ["diagnosis_cancer_date", "diagnosis_not_cancer_date"]:
        df_full[col] = df_full[col].apply(
            lambda x: None if pd.notna(x) and hasattr(x, 'year') and x.year < 1900 else x
        )

    # Initialize columns
    df_full["final_diagnosis_not_gt"] = "no_outcome"
    df_full["ground_truth_diagnosis"] = None
    df_full["is_ground_truth_diagnosis"] = False
    df_full["diagnosis_source"] = ""

    ############################################
    # --- DERM diagnosis ------------------------
    ############################################
    idx_filter = df_full["suspDiagJacknet"].notna()
    df_full.loc[idx_filter, "final_diagnosis_not_gt"] = df_full.loc[idx_filter, "suspDiagJacknet"]
    df_full.loc[idx_filter, "diagnosis_source"] = "DERM"

    ############################################
    # --- non_cancer (FDS gate) - THIS IS THE KEY FIX
    ############################################
    mal_label = {"MM", "SCC", "BCC", "mal_other"}

    # R code lines 595-604
    idx_filter = (
        df_full["diagnosis_not_cancer_date"].notna()
        & df_full["diagnosis_cancer_date"].isna()
        & (
            (df_full["suspDiagClient"].isin(mal_label))
            | (df_full["suspDiagSADermatologist"].isin(mal_label))
            | (df_full["suspDiagSADermatologist"].isin({"ref_other"}))
            | (df_full["suspDiagClient"].isin({"ref_other"}))
            | (df_full["suspDiagSADermatologist"].isna() & df_full["suspDiagClient"].isna())
        )
    )

    # CRITICAL: This overwrites DERM diagnosis with non_cancer when FDS says so
    df_full.loc[idx_filter, "final_diagnosis_not_gt"] = "non_cancer"
    df_full.loc[idx_filter, "diagnosis_source"] = "F2F"  # <-- This is what sets F2F!
    df_full.loc[idx_filter, "is_ground_truth_diagnosis"] = True

    ###############################################
    # -- clinical label SR (second read) -----------
    ###############################################
    clinical_gt_labels = {"IEC", "AK", "AN", "any_benign"}

    idx_filter = (
        df_full["suspDiagSADermatologist"].notna()
        & ~(
            (df_full["final_diagnosis_not_gt"] == "non_cancer")
            & (
                df_full["suspDiagSADermatologist"].isin(mal_label)
                | (df_full["suspDiagSADermatologist"] == "ref_other")
            )
        )
    )

    # Apply SR diagnosis to ALL filtered cases
    df_full.loc[idx_filter, "final_diagnosis_not_gt"] = df_full.loc[idx_filter, "suspDiagSADermatologist"]
    df_full.loc[idx_filter, "diagnosis_source"] = "second_read"

    # Then separately mark GT labels as ground truth
    gt_filter_SR = (
        idx_filter
        & df_full["suspDiagSADermatologist"].isin(clinical_gt_labels)
        & df_full["suspDiagSADermatologist"].notna()
    )
    df_full.loc[gt_filter_SR, "is_ground_truth_diagnosis"] = True

    ################################################
    # -- clinical label client ----------------------
    ################################################
    clinical_gt_labels = {"IEC", "AK", "AN", "any_benign"}

    idx_filter = (
        df_full["suspDiagClient"].notna()
        & ~(
            (df_full["final_diagnosis_not_gt"] == "non_cancer")
            & (df_full["suspDiagClient"].isin(mal_label) | (df_full["suspDiagClient"] == "ref_other"))
        )
    )

    # Apply client diagnosis to ALL filtered cases
    df_full.loc[idx_filter, "final_diagnosis_not_gt"] = df_full.loc[idx_filter, "suspDiagClient"]
    df_full.loc[idx_filter, "diagnosis_source"] = "client"

    # For cases where diagnosis_source is "client" and NOT in clinical GT labels, set is_ground_truth to False
    df_full.loc[
        idx_filter
        & (df_full["diagnosis_source"] == "client")
        & (~df_full["suspDiagClient"].isin(clinical_gt_labels)),
        "is_ground_truth_diagnosis",
    ] = False

    # Then separately mark clinical GT labels as ground truth
    gt_filter_clinical = (
        idx_filter
        & df_full["suspDiagClient"].isin(clinical_gt_labels)
        & df_full["suspDiagClient"].notna()
    )
    df_full.loc[gt_filter_clinical, "is_ground_truth_diagnosis"] = True

    # If client is "Other..." and SA derm label is premal/benign -> use SA diagnosis
    client_col = "suspDiagClient_original" if "suspDiagClient_original" in df_full.columns else "suspDiagClient"
    client_other = {"Other", "Other [capture free text]"}
    filter_gt_SA_over_clinical = (
        df_full[client_col].astype(str).str.lower().isin({x.lower() for x in client_other})
        & df_full["suspDiagSADermatologist"].isin(clinical_gt_labels)
    )

    df_full.loc[filter_gt_SA_over_clinical, "final_diagnosis_not_gt"] = df_full.loc[
        filter_gt_SA_over_clinical, "suspDiagSADermatologist"
    ]
    df_full.loc[filter_gt_SA_over_clinical, "diagnosis_source"] = "second_read"
    df_full.loc[filter_gt_SA_over_clinical, "is_ground_truth_diagnosis"] = True

    #################################################
    # --- histology label overrides ------------------
    #################################################
    idx_filter = df_full["histo_diagnosis_suggested_derm"].notna()
    df_full.loc[idx_filter, "final_diagnosis_not_gt"] = df_full.loc[idx_filter, "histo_diagnosis_suggested_derm"]
    df_full.loc[idx_filter, "diagnosis_source"] = "histology"
    df_full.loc[idx_filter, "is_ground_truth_diagnosis"] = True

    ##################################################
    # ---- INVASIVE MELANOMA -------------------------
    ##################################################
    non_invasive_or_not_defined = {"pTX", "pTis", "pTab", "", "No staging information"}
    filter_non_invasive_MM = (
        (df_full["staging"].isin(non_invasive_or_not_defined) | df_full["staging"].isna())
        & (df_full["final_diagnosis_not_gt"] == "MM")
        & (df_full["diagnosis_source"] == "histology")
    )

    df_full.loc[df_full["final_diagnosis_not_gt"] == "MM", "final_diagnosis_not_gt"] = "MM_inv"
    df_full.loc[filter_non_invasive_MM, "final_diagnosis_not_gt"] = "MM_non_inv"

    ##################################################
    # ---- Keratoacanthoma ---------------------------
    ##################################################
    filter_KA = (
        df_full["histo_diagnosis_suggested"].notna()
        & df_full["final_diagnosis_not_gt"].notna()
        & (df_full["histo_diagnosis_suggested"].astype(str).str.lower() == "keratoacanthoma")
        & (df_full["final_diagnosis_not_gt"] == "SCC")
    )
    df_full.loc[filter_KA, "final_diagnosis_not_gt"] = "KA"

    # SCC -> SCC_no_KA when histo_diagnosis_suggested is present
    filter_SCC_no_KA = (
        (df_full["final_diagnosis_not_gt"] == "SCC")
        & df_full["histo_diagnosis_suggested"].notna()
        & df_full["final_diagnosis_not_gt"].notna()
    )
    df_full.loc[filter_SCC_no_KA, "final_diagnosis_not_gt"] = "SCC_no_KA"

    ###############################################
    # -- Create ground_truth_diagnosis (what R calls final_diagnosis)
    ###############################################
    df_full["ground_truth_diagnosis"] = df_full["final_diagnosis_not_gt"]
    df_full.loc[df_full["is_ground_truth_diagnosis"] == False, "ground_truth_diagnosis"] = None

    # Check malignant labels have diagnosis_source == "histology"
    malignant_set = {"MM_inv", "MM_non_inv", "SCC_no_KA", "KA", "BCC", "mal_other"}
    mask_malignant_gt = (
        df_full["final_diagnosis_not_gt"].isin(malignant_set)
        & (df_full["is_ground_truth_diagnosis"] == True)
    )

    check_diagn = df_full.loc[mask_malignant_gt, "diagnosis_source"].dropna().unique()
    if not (len(check_diagn) == 1 and check_diagn[0] == "histology"):
        print("Warning: error with malignant labels")
        print(f"Found diagnosis sources for malignant GTs: {check_diagn}")

    # DERM_diagnosis from suspDiagJacknet, but NA if dermAssessmentStatus != "Assesed"
    df_full["DERM_diagnosis"] = df_full["suspDiagJacknet"]
    df_full.loc[df_full["dermAssessmentStatus"] != "Assesed", "DERM_diagnosis"] = pd.NA

    # Factor levels -> ordered categoricals
    lesion_order_final_diagnosis = [
        "MM_inv",
        "MM_non_inv",
        "SCC_no_KA",
        "KA",
        "BCC",
        "mal_other",
        "IEC",
        "AK",
        "AN",
        "ref_other",
        "non_cancer",
        "any_benign",
    ]

    lesion_order_DERM_lesion_level = ["MM","SCC","BCC", "IEC","AK","AN","any_benign"]

    df_full["ground_truth_diagnosis"] = pd.Categorical(
        df_full["ground_truth_diagnosis"],
        categories=lesion_order_final_diagnosis,
        ordered=True,
    )

    df_full["DERM_diagnosis"] = pd.Categorical(
        df_full["DERM_diagnosis"],
        categories=lesion_order_DERM_lesion_level,
        ordered=True,
    )

    return df_full

def _clean_series(s: pd.Series) -> pd.Series:
    """Clean series: strip strings, treat literal 'NULL' and empty strings as None"""
    out = s.astype("object")
    out = out.where(pd.notna(out), None)
    out = out.apply(lambda x: x.strip() if isinstance(x, str) else x)
    out = out.replace({"": None, "NULL": None})
    return out

def _to_datetime_safe(s: pd.Series) -> pd.Series:
    """Convert to datetime, handling various formats and missing values"""
    return pd.to_datetime(s, errors="coerce")



def final_diagnosis(local_conn_read, local_cfg, batch_size=BATCH_SIZE):
    """
    FIXED VERSION - reads data, computes ground truth using fixed logic, writes back
    """
    write_conn = mysql.connector.connect(**local_cfg)

    try:
        select_cols = [
            "caseId","lesionIndex", "dermAssessmentStatus",
            "suspDiagJacknet","suspDiagSADermatologist","suspDiagClient",
            "histo_diagnosis_suggested_derm","histo_diagnosis_suggested","staging",
            "diagnosis_not_cancer_date","diagnosis_cancer_date",
            "suspDiagClient_original"  # Add this to include the original column
        ]

        select_sql = f"""
            SELECT {", ".join(q(c) for c in select_cols)}
            FROM {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
            ORDER BY {q("caseId")}, {q("lesionIndex")};
        """

        src_cur = local_conn_read.cursor(dictionary=True)
        src_cur.execute(select_sql)

        upd_cur = write_conn.cursor()
        update_sql = f"""
            UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
            SET
                final_diagnosis_not_gt = %(final_diagnosis_not_gt)s,
                ground_truth_diagnosis = %(ground_truth_diagnosis)s,
                is_ground_truth_diagnosis = %(is_ground_truth_diagnosis)s,
                diagnosis_source = %(diagnosis_source)s,
                DERM_diagnosis = %(DERM_diagnosis)s
            WHERE caseId = %(caseId)s AND lesionIndex = %(lesionIndex)s;
        """

        total = 0
        while True:
            rows = src_cur.fetchmany(batch_size)
            if not rows:
                break

            df = pd.DataFrame(rows)
            out = _compute_ground_truth_batch(df)

            # Select only the columns we need for the update
            payload_df = out[[
                "caseId", "lesionIndex",
                "final_diagnosis_not_gt", "ground_truth_diagnosis",
                "is_ground_truth_diagnosis", "diagnosis_source",
                "DERM_diagnosis"
            ]].copy()

            # Convert to list of dicts for executemany
            payload = []
            for _, row in payload_df.iterrows():
                row_dict = {}
                for col in payload_df.columns:
                    val = row[col]
                    # Convert pandas/numpy types to MySQL-friendly types
                    if pd.isna(val) or val is None:
                        row_dict[col] = None
                    elif col == "is_ground_truth_diagnosis":
                        row_dict[col] = int(bool(val))
                    elif isinstance(val, (np.integer, np.floating)):
                        row_dict[col] = val.item()
                    else:
                        row_dict[col] = str(val) if val is not None else None
                payload.append(row_dict)

            upd_cur.executemany(update_sql, payload)
            write_conn.commit()

            total += len(payload)
            print(f"Computed + wrote ground truth for {total} rows...")

        src_cur.close()
        upd_cur.close()
        print(f"Ground truth computation done. Total rows processed: {total}")

    finally:
        write_conn.close()

# Function to convert invalid dates to null in the new db:
def nullify_sentinel_dates(local_conn):
    """
    Replace MySQL '0001-01-01 00:00:00' sentinel datetimes with NULL.
    Temporarily disables SQL_SAFE_UPDATES for this session.
    """
    cur = local_conn.cursor()
    try:
        cur.execute("SET SQL_SAFE_UPDATES = 0;")

        cur.execute(f"""
            UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
            SET diagnosis_cancer_date = NULL
            WHERE diagnosis_cancer_date = '0001-01-01 00:00:00';
        """)

        cur.execute(f"""
            UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
            SET diagnosis_not_cancer_date = NULL
            WHERE diagnosis_not_cancer_date = '0001-01-01 00:00:00';
        """)

        local_conn.commit()
        print("✅ Nullified sentinel diagnosis dates (0001-01-01 00:00:00 -> NULL)")

    finally:
        # Best effort to re-enable safe updates even if something fails
        try:
            cur.execute("SET SQL_SAFE_UPDATES = 1;")
            local_conn.commit()
        except Exception:
            pass
        cur.close()


# ------------------ MAIN ------------------
if __name__ == "__main__":
    t0 = time.perf_counter()

    savana_cfg = load_ini(SAVANA_INI)
    local_cfg  = load_ini(LOCAL_INI)

    try:
        savana_conn = mysql.connector.connect(**savana_cfg)
        local_conn  = mysql.connector.connect(**local_cfg)

        try:
            if DROP_TABLE:
                drop_local_table(local_conn)

            source_meta_rows = get_table_column_meta(
                savana_conn, SAVANA_SCHEMA, LESIONS_TABLE, LESIONS_COLUMNS
            )
            create_final_table(local_conn, source_meta_rows)

            # Check if there are duplicates in source (diagnostic)
            has_duplicates = check_for_duplicates_in_source(savana_conn)
            if has_duplicates:
                print(" ⚠️  Duplicates detected - will filter during ingestion")

            # This now handles filtering during ingestion
            ingest_lesions_into_local(savana_conn, local_conn)

            ingest_histology_outcomes_into_final(savana_conn, local_conn)

            apply_histo_diagnosis_suggested_derm_mapping(local_conn, local_cfg)

            ingest_fds_outcomes_into_final(savana_conn, local_conn, care_settings_file=CARE_SETTINGS_FILE)

            # Replace the existing COALESCE block with this:
            cur = local_conn.cursor()
            cur.execute(f"""
                UPDATE {q(LOCAL_SCHEMA)}.{q(LOCAL_TABLE)}
                SET diagnosis_date = COALESCE(
                    NULLIF(diagnosis_cancer_date, '0001-01-01 00:00:00'),
                    NULLIF(diagnosis_not_cancer_date, '0001-01-01 00:00:00')
                )
                WHERE diagnosis_date IS NULL;
            """)
            local_conn.commit()

            ingest_cases_into_final(savana_conn, local_conn)

            compute_derived_sql(local_conn)

            copy_suspDiagSADermatologist_to_original(local_conn)

            # Mapping is now applied during ingestion, but we still need to update the final column
            apply_suspDiagJacknet_mapping_from_csv(local_conn)

            # No longer needed - filtering happens during ingestion
            # filter_worst_suspDiagJacknet(local_conn)

            apply_suspDiagClient_mapping_from_csv_python(local_conn, local_cfg)
            apply_suspDiagSADermatologist_mapping_from_csv_python(local_conn, local_cfg)

            set_DERM_diagnosis_after_jacknet_mapping(local_conn)

            apply_mgmtOutcomeClient_simple_mapping_from_csv(local_conn)
            apply_mgmtOutcomeSADermatologist_simple_mapping_from_csv(local_conn)
            compute_mgmtOutcome_SADermatologist_or_client(local_conn)

            #normalize_fitzpatrick_skin_type_python(local_conn, local_cfg)
            mapping_fitzpatrick(local_conn, local_cfg, batch_size=BATCH_SIZE)

            final_diagnosis(local_conn, local_cfg, batch_size=BATCH_SIZE)

            nullify_sentinel_dates(local_conn)

            elapsed_s = time.perf_counter() - t0
            print(f"\n⏱️ Total runtime: {elapsed_s:.2f}s ({elapsed_s/60:.2f} min)")





        finally:
            savana_conn.close()
            local_conn.close()

    except Error as e:
        raise SystemExit(f"MySQL error: {e}")
