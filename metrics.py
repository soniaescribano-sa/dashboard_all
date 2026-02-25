from configparser import ConfigParser
import pandas as pd
import mysql.connector

# ==============================
# Config
# ==============================
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/local_credentials.ini"
LOCAL_DB_NAME = "db_local"
LOCAL_TABLE_NAME = "new_table"

START_DATE = "2025-01-21"
END_DATE = "2025-06-14"
ORGANISATION = "Countess of Chester Hospital NHS Foundation Trust"
ALLOWED_DERM_PRODUCT_VERSIONS = ["4.0.0", "4.0.1", "4.0.2", "4.1.0"]

DERM_ASSESSMENT_STATUS = "Assesed"   # keep as-is if that's what DB stores; otherwise "Assessed"
EXCLUDED_CASE_STATUS = "CASE_ABANDONED"

DERM_LABEL_ORDER = ["MM", "SCC", "BCC", "IEC", "AK", "AN", "any_benign"]

# Split any_benign into two rows (histology vs not)
DIAGM_LABEL_ORDER = [
    "MM_inv", "MM_non_inv", "SCC_no_KA", "KA", "BCC", "mal_other",
    "IEC", "AK", "AN", "ref_other", "non_cancer",
    "any_benign_histology", "any_benign_non_histology"
]

MAPPING_CSV_PATH = "/Users/sonia.rodriguez/Documents/mapping/care_settings/care_settings - care_settings_2.csv"


# ==============================
# Helpers
# ==============================
def get_db_conn(ini_path: str):
    config = ConfigParser()
    config.read(ini_path)
    if "mysql" not in config:
        raise ValueError(f"Missing [mysql] section in {ini_path}")

    db_config = {
        "host": config["mysql"].get("host", "localhost"),
        "user": config["mysql"].get("user", ""),
        "password": config["mysql"].get("password", ""),
        "database": config["mysql"].get("database", LOCAL_DB_NAME),
        "port": config["mysql"].getint("port", 3306),
    }
    return mysql.connector.connect(**db_config)


def fetch_df(conn) -> pd.DataFrame:
    if not ALLOWED_DERM_PRODUCT_VERSIONS:
        raise ValueError("ALLOWED_DERM_PRODUCT_VERSIONS cannot be empty")

    version_placeholders = ", ".join(["%s"] * len(ALLOWED_DERM_PRODUCT_VERSIONS))

    # Histology required for everything EXCEPT non_cancer and any_benign (both sources allowed)
    query = f"""
        SELECT *
        FROM {LOCAL_TABLE_NAME}
        WHERE dateCreated > %s
          AND dateCreated < %s
          AND organisation = %s
          AND dermProductVersion IN ({version_placeholders})
          AND dermAssessmentStatus = %s
          AND caseStatus != %s
          AND (
                diagnosis_source = %s
                OR ground_truth_diagnosis IN (%s, %s)
              )
    """

    params = (
        START_DATE,
        END_DATE,
        ORGANISATION,
        *ALLOWED_DERM_PRODUCT_VERSIONS,
        DERM_ASSESSMENT_STATUS,
        EXCLUDED_CASE_STATUS,
        "histology",
        "non_cancer",
        "any_benign",
    )

    cur = conn.cursor()
    try:
        cur.execute(query, params)
        rows = cur.fetchall()
        col_names = [desc[0] for desc in cur.description]
    finally:
        cur.close()

    return pd.DataFrame(rows, columns=col_names)


def split_any_benign_ground_truth(df: pd.DataFrame) -> pd.DataFrame:
    """
    Create two GT buckets:
      - any_benign_histology
      - any_benign_non_histology
    Everything else unchanged.
    """
    df = df.copy()

    gt = df["ground_truth_diagnosis"].astype(str).str.strip()
    src = df["diagnosis_source"].astype(str).str.strip().str.lower()

    gt2 = gt.copy()
    is_any_benign = gt2.eq("any_benign")

    gt2[is_any_benign & src.eq("histology")] = "any_benign_histology"
    gt2[is_any_benign & ~src.eq("histology")] = "any_benign_non_histology"

    df["ground_truth_diagnosis_split"] = gt2

    # Helpful debug
    print("\nCounts for any_benign split (debug):")
    print(df.loc[gt.eq("any_benign"), "ground_truth_diagnosis_split"].value_counts(dropna=False))

    return df


def build_cm(df: pd.DataFrame) -> pd.DataFrame:
    cm = pd.crosstab(df["ground_truth_diagnosis_split"], df["DERM_diagnosis"])
    return cm.reindex(index=DIAGM_LABEL_ORDER, columns=DERM_LABEL_ORDER, fill_value=0)


def print_cm_with_totals(cm: pd.DataFrame, title: str):
    cm_tot = cm.copy()
    cm_tot["Row_Total"] = cm_tot.sum(axis=1)
    cm_tot.loc["Column_Total"] = cm_tot.sum(axis=0)
    print(f"\n{title}\n")
    print(cm_tot)


def find_mapping_header_row(path: str, derm_cols: list[str]) -> int:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        for i, line in enumerate(f):
            if all(col in line for col in derm_cols):
                return i
    raise ValueError("Could not find the header row containing the DERM columns in the mapping CSV.")


def load_mapping(path: str) -> pd.DataFrame:
    header_row = find_mapping_header_row(path, DERM_LABEL_ORDER)
    mapping = pd.read_csv(path, header=header_row, index_col=0, encoding="utf-8-sig")
    mapping.index = mapping.index.astype(str).str.strip()
    mapping.columns = mapping.columns.astype(str).str.strip()

    # Start from the original mapping rows that exist in the CSV
    mapping = mapping.reindex(columns=DERM_LABEL_ORDER)

    # Duplicate any_benign mapping onto the two split rows
    if "any_benign" not in mapping.index:
        raise ValueError("Mapping CSV must contain a row for 'any_benign' to duplicate for split rows.")

    mapping.loc["any_benign_histology"] = mapping.loc["any_benign"]
    mapping.loc["any_benign_non_histology"] = mapping.loc["any_benign"]

    # Now reindex to our target order (includes split labels)
    mapping = mapping.reindex(index=DIAGM_LABEL_ORDER, columns=DERM_LABEL_ORDER)

    return mapping


def compute_metrics(cm: pd.DataFrame, mapping: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=cm.index)

    for label in ["TP", "FP", "TN", "FN"]:
        mask = (mapping == label).astype(int)
        out[label] = (cm * mask).sum(axis=1)

    # ---------------------------
    # Add aggregated "cases"
    # ---------------------------
    def add_group_row(name: str, members: list[str]):
        present = [m for m in members if m in out.index]
        if not present:
            return
        out.loc[name] = out.loc[present].sum(axis=0)

    add_group_row("MM", ["MM_inv", "MM_non_inv"])
    add_group_row("SCC", ["SCC_no_KA", "KA"])
    add_group_row("ALL", ["MM", "SCC", "BCC", "mal_other"])

    # Optional: total any_benign across both sources
    add_group_row("any_benign_all", ["any_benign_histology", "any_benign_non_histology"])

    return out


DISPLAY_LABEL_MAP = {
    "MM": "Melanoma",
    "MM_inv": "Melanoma, invasive",
    "MM_non_inv": "Melanoma, non-invasive",
    "SCC": "SCC",
    "SCC_no_KA": "SCC, ex. KA",
    "KA": "Keratoacanthoma",
    "BCC": "BCC",
    "mal_other": "Malignant 'Other'",
    "ALL": "All Skin Cancer",
    "IEC": "Bowen's Disease (IEC)",
    "AK": "Actinic Keratosis",
    "AN": "Atypical Naevus",
    "ref_other": "Refer 'Other'",
    "non_cancer": "Non-Cancer",
    "any_benign_histology": "Any Benign (histology)",
    #"any_benign_non_histology": "Any Benign (non-histology)",
    "any_benign_all": "Any Benign (all)",
}

PRINT_ORDER = [
    "MM",
    "MM_inv",
    "MM_non_inv",
    "SCC",
    "SCC_no_KA",
    "KA",
    "BCC",
    "mal_other",
    "ALL",
    "IEC",
    "AK",
    "AN",
    "ref_other",
    "non_cancer",
    "any_benign_all",
    "any_benign_histology"
    #"any_benign_non_histology",
]


def print_metric(metrics: pd.DataFrame):
    print("\nPerformance by ground truth:\n")

    for gt in PRINT_ORDER:
        if gt not in metrics.index:
            continue

        row = metrics.loc[gt]
        label = DISPLAY_LABEL_MAP.get(gt, gt)

        TP, FP, TN, FN = row["TP"], row["FP"], row["TN"], row["FN"]

        # For non_cancer / any_benign* you wanted specificity-style measure
        if gt in ["non_cancer", "any_benign_histology", "any_benign_non_histology", "any_benign_all"]:
            denom = TN + FP
            if denom == 0:
                print(f"{label}: -% (0/0)")
            else:
                print(f"{label} (Specificity): {TN/denom:.1%} ({int(TN)}/{int(denom)})")
        else:
            denom = TP + FN
            if denom == 0:
                print(f"{label}: -% (0/0)")
            else:
                print(f"{label}: {TP/denom:.1%} ({int(TP)}/{int(denom)})")


# ==============================
# Run
# ==============================
conn = get_db_conn(CREDENTIALS_INI_PATH)
df = fetch_df(conn)

df = split_any_benign_ground_truth(df)

cm = build_cm(df)
print_cm_with_totals(cm, "Confusion Matrix with Totals (any_benign split):")

mapping_filtered = load_mapping(MAPPING_CSV_PATH)
print("\nMapping (TP/FP/TN/FN) submatrix (with any_benign split rows):\n")
print(mapping_filtered)

metrics_by_gt = compute_metrics(cm, mapping_filtered)
print("\nCalculate metrics for each final_diagnosis:\n")
print(metrics_by_gt)

print_metric(metrics_by_gt)
