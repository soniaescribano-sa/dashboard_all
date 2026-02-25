# tabs/tab_metrics.py
# -----------------------------------------------------------------------------
# FIX for KeyError 'ground_truth_code':
#   After reset_index(), the index column name is NOT always "index".
#   We now:
#     - reset_index() WITHOUT assuming the name
#     - rename the first column to "ground_truth_code" safely
#
# Also:
#   - Quarter selector is UNIQUE (RadioItems): only one can be selected.
#   - Keep printing to terminal (flush=True).
#   - Includes collapse/expand for TP/FP/TN/FN table.
#
# Visual styling of perf-table:
#   - When "Histology Only" is empty for a row, that cell is visually hidden
#     so the "Dates" value appears to span both columns (pseudo-merge).
#     True cell merging is not supported by Dash DataTable, so we simulate it
#     by making the Histology Only cell borderless/white and centering Dates.
#   - Cells containing "N/A" are coloured grey.
#   - Empty cells in "Target" or "Min. Target" columns are coloured grey.
# -----------------------------------------------------------------------------

import re
from typing import Optional, List
from configparser import ConfigParser

import pandas as pd
import mysql.connector
from datetime import datetime

from dash import html, dcc, Input, Output, State, dash_table, no_update


# =============================================================================
# Tab public API (what app.py imports)
# =============================================================================
METRICS_TAB_VALUE = "metrics_tab"

PFX = "perf"
def _id(suffix: str) -> str:
    return f"{PFX}-{suffix}"


# =============================================================================
# Config
# =============================================================================
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/local_credentials.ini"
LOCAL_DB_NAME = "db_local"
LOCAL_TABLE_NAME = "new_table"

# --- Report-like colours ---
HEADER_GREY = "#E6E6E6"
GRID_GREY = "#BFBFBF"
BAND_GREY = "#D9D9D9"
WHITE = "#FFFFFF"

# Grey used for "N/A", empty Target/Min.Target cells, and the hidden pseudo-merge cells
CELL_GREY = "#D9D9D9"

# Targets: are these constant??
TARGETS = {
    "Melanoma": ("95%", "-"),
    "Melanoma, invasive": ("95%", "-"),
    "SCC": ("95%", "-"),
    "SCC, ex. KA": ("95%", "-"),
    "BCC": ("90%", "-"),
    "Bowen's disease (IEC)": ("90%", "-"),
    "Actinic Keratosis": ("90%", "-"),
}

# Which rows are "section summary" rows (grey band + underline label)
BAND_ROWS = {"All skin cancer", "All pre-malignant"}

# Optional: italic emphasis rows like screenshot
ITALIC_ROWS = {"Non-cancer Specificity", "Benign Specificity"}

ALLOWED_DERM_PRODUCT_VERSIONS = ["4.0.0", "4.0.1", "4.0.2", "4.1.0"]

DERM_ASSESSMENT_STATUS = "Assesed"   # keep exactly as DB stores it
EXCLUDED_CASE_STATUS = "CASE_ABANDONED"

DERM_LABEL_ORDER = ["MM", "SCC", "BCC", "IEC", "AK", "AN", "any_benign"]

# Split any_benign into histology / non-histology rows
DIAGM_LABEL_ORDER = [
    "MM_inv", "MM_non_inv", "SCC_no_KA", "KA", "BCC", "mal_other",
    "IEC", "AK", "AN", "ref_other", "non_cancer",
    "any_benign_histology", "any_benign_non_histology"
]

MAPPING_CSV_PATH = "/Users/sonia.rodriguez/Documents/mapping/care_settings/care_settings - care_settings_2.csv"
CSV_PATH = "/Users/sonia.rodriguez/Documents/Clinical_dashboard/quarter_dates.csv"

ALL_FACILITIES_VALUE = "__ALL_FACILITIES__"
ALL_FACILITIES_LABEL = "ALL FACILITIES"

EXCLUDED_ORGANISATIONS = {
    "Default Cloned Org - REMOTE",
    "Ashford and St Peter's Hospitals NHS Foundati",
    "University Hospitals Bristol and Weston NHS F",
    "SA Tech Test Org",
    "SA Test - PDS",
    "SA Test - UHB PAS",
}


# =============================================================================
# DB connection
# =============================================================================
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

conn = get_db_conn(CREDENTIALS_INI_PATH)


# =============================================================================
# Organisations (for dropdown)
# =============================================================================
def get_organisations_local() -> List[str]:
    query = f"""
        SELECT DISTINCT organisation
        FROM {LOCAL_TABLE_NAME}
        WHERE organisation IS NOT NULL
          AND organisation <> ''
        ORDER BY organisation;
    """
    cur = conn.cursor()
    cur.execute(query)
    rows = cur.fetchall()
    cur.close()
    return [row[0] for row in rows]

def organisation_dropdown_local() -> List[dict]:
    opts = [{"label": ALL_FACILITIES_LABEL, "value": ALL_FACILITIES_VALUE}]
    opts += [
        {"label": o, "value": o}
        for o in get_organisations_local()
        if o not in EXCLUDED_ORGANISATIONS
    ]
    return opts


# =============================================================================
# Quarter helpers
# =============================================================================
def get_quarter_columns(csv_path: str) -> List[str]:
    try:
        df_headers = pd.read_csv(csv_path, nrows=0)
        pattern = re.compile(r'^(Q[1-4]_20\d{2})_(start|end)$', re.IGNORECASE)

        quarters = []
        for col in df_headers.columns:
            m = pattern.match(col.strip())
            if m:
                quarters.append(m.group(1).upper())

        return sorted(set(quarters), reverse=True)
    except Exception as e:
        print(f"Could not read quarter CSV: {e}", flush=True)
        return []

def quarter_has_dates_for_org(csv_path: str, org: Optional[str], quarter: str) -> bool:
    try:
        df_q = pd.read_csv(csv_path)
        facility_col = df_q.columns[0]

        if org and org != ALL_FACILITIES_VALUE:
            row = df_q[df_q[facility_col] == org]
            if row.empty:
                row = df_q.iloc[[0]]
        else:
            row = df_q.iloc[[0]]

        start_col = f"{quarter}_start"
        end_col   = f"{quarter}_end"
        if start_col not in df_q.columns or end_col not in df_q.columns:
            return False

        s = row[start_col].values[0]
        e = row[end_col].values[0]
        return pd.notna(s) and pd.notna(e)
    except Exception:
        return False

def get_quarter_dates_for_org(csv_path: str, org: Optional[str], quarter: str):
    if not quarter:
        return None, None

    try:
        df_q = pd.read_csv(csv_path)
        facility_col = df_q.columns[0]

        if org and org != ALL_FACILITIES_VALUE:
            row = df_q[df_q[facility_col] == org]
            if row.empty:
                row = df_q.iloc[[0]]
        else:
            row = df_q.iloc[[0]]

        start_col = f"{quarter}_start"
        end_col   = f"{quarter}_end"
        if start_col not in df_q.columns or end_col not in df_q.columns:
            return None, None

        s = row[start_col].values[0]
        e = row[end_col].values[0]
        if pd.isna(s) or pd.isna(e):
            return None, None

        start = pd.to_datetime(s, dayfirst=True, errors="coerce")
        end   = pd.to_datetime(e, dayfirst=True, errors="coerce")
        if pd.isna(start) or pd.isna(end):
            return None, None

        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    except Exception as ex:
        print(f"get_quarter_dates_for_org error: {ex}", flush=True)
        return None, None

QUARTER_COLS = get_quarter_columns(CSV_PATH)


# =============================================================================
# SQL fetch
# =============================================================================
def fetch_filtered_data(
    org: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
) -> pd.DataFrame:
    if not ALLOWED_DERM_PRODUCT_VERSIONS:
        raise ValueError("ALLOWED_DERM_PRODUCT_VERSIONS cannot be empty")

    where_clauses: List[str] = []
    params: List = []

    where_clauses.append("dermAssessmentStatus = %s")
    params.append(DERM_ASSESSMENT_STATUS)

    where_clauses.append("caseStatus != %s")
    params.append(EXCLUDED_CASE_STATUS)

    where_clauses.append(
        f"dermProductVersion IN ({', '.join(['%s'] * len(ALLOWED_DERM_PRODUCT_VERSIONS))})"
    )
    params.extend(ALLOWED_DERM_PRODUCT_VERSIONS)

    if org and org != ALL_FACILITIES_VALUE:
        where_clauses.append("organisation = %s")
        params.append(org)

    if start_date:
        where_clauses.append("DATE(dateCreated) >= %s")
        params.append(start_date)

    if end_date:
        where_clauses.append("DATE(dateCreated) <= %s")
        params.append(end_date)

    # Histology required for everything EXCEPT non_cancer and any_benign
    where_clauses.append("(diagnosis_source = %s OR ground_truth_diagnosis IN (%s, %s))")
    params.extend(["histology", "non_cancer", "any_benign"])

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    query = f"""
        SELECT *
        FROM {LOCAL_TABLE_NAME}
        {where_sql}
    """

    cur = conn.cursor()
    cur.execute(query, params)
    rows = cur.fetchall()
    col_names = [desc[0] for desc in cur.description]
    cur.close()

    df = pd.DataFrame(rows, columns=col_names)
    if "dateCreated" in df.columns:
        df["dateCreated"] = pd.to_datetime(df["dateCreated"], errors="coerce")

    return df


# =============================================================================
# Calculations
# =============================================================================
def split_any_benign_ground_truth(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    gt = df["ground_truth_diagnosis"].astype(str).str.strip()
    src = df["diagnosis_source"].astype(str).str.strip().str.lower()

    gt2 = gt.copy()
    is_any_benign = gt2.eq("any_benign")
    gt2[is_any_benign & src.eq("histology")] = "any_benign_histology"
    gt2[is_any_benign & ~src.eq("histology")] = "any_benign_non_histology"

    df["ground_truth_diagnosis_split"] = gt2
    return df

def build_cm(df: pd.DataFrame) -> pd.DataFrame:
    cm = pd.crosstab(df["ground_truth_diagnosis_split"], df["DERM_diagnosis"])
    return cm.reindex(index=DIAGM_LABEL_ORDER, columns=DERM_LABEL_ORDER, fill_value=0)

def find_mapping_header_row(path: str, derm_cols: List[str]) -> int:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        for i, line in enumerate(f):
            if all(col in line for col in derm_cols):
                return i
    raise ValueError("Could not find mapping CSV header row containing the DERM columns.")

def load_mapping(path: str) -> pd.DataFrame:
    header_row = find_mapping_header_row(path, DERM_LABEL_ORDER)
    mapping = pd.read_csv(path, header=header_row, index_col=0, encoding="utf-8-sig")
    mapping.index = mapping.index.astype(str).str.strip()
    mapping.columns = mapping.columns.astype(str).str.strip()

    mapping = mapping.reindex(columns=DERM_LABEL_ORDER)
    if "any_benign" not in mapping.index:
        raise ValueError("Mapping CSV must contain a row for 'any_benign' to duplicate for split rows.")

    mapping.loc["any_benign_histology"] = mapping.loc["any_benign"]
    mapping.loc["any_benign_non_histology"] = mapping.loc["any_benign"]
    mapping = mapping.reindex(index=DIAGM_LABEL_ORDER, columns=DERM_LABEL_ORDER)
    return mapping

def compute_metrics(cm: pd.DataFrame, mapping: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=cm.index)
    for label in ["TP", "FP", "TN", "FN"]:
        mask = (mapping == label).astype(int)
        out[label] = (cm * mask).sum(axis=1)

    def add_group_row(name: str, members: List[str]):
        present = [m for m in members if m in out.index]
        if not present:
            return
        out.loc[name] = out.loc[present].sum(axis=0)

    add_group_row("MM", ["MM_inv", "MM_non_inv"])
    add_group_row("SCC", ["SCC_no_KA", "KA"])
    add_group_row("ALL", ["MM", "SCC", "BCC", "mal_other"])
    add_group_row("any_benign_all", ["any_benign_histology", "any_benign_non_histology"])
    add_group_row("pre_mal", ["IEC", "AK"])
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
    "pre_mal": "All pre-malignant ",
    "non_cancer": "Non-Cancer",
    "any_benign_histology": "Any Benign (histology)",
    #"any_benign_non_histology": "Any Benign (non-histology)",
    "any_benign_all": "Any Benign (all)",
}

PRINT_ORDER = [
    "MM", "MM_inv", "MM_non_inv",
    "SCC", "SCC_no_KA", "KA",
    "BCC", "mal_other", "ALL",
    "IEC", "AK", "AN", "ref_other", "pre_mal",
    "non_cancer", "any_benign_all", "any_benign_histology", #"any_benign_non_histology",
]

def print_metric(metrics: pd.DataFrame):
    print("\nPerformance by ground truth:\n", flush=True)
    for gt in PRINT_ORDER:
        if gt not in metrics.index:
            continue
        row = metrics.loc[gt]
        label = DISPLAY_LABEL_MAP.get(gt, gt)
        TP, FP, TN, FN = row["TP"], row["FP"], row["TN"], row["FN"]

        if gt in ["non_cancer", "any_benign_histology", "any_benign_non_histology", "any_benign_all"]:
            denom = TN + FP
            if denom == 0:
                print(f"{label}: -% (0/0)", flush=True)
            else:
                print(f"{label} (Specificity): {TN/denom:.1%} ({int(TN)}/{int(denom)})", flush=True)
        else:
            denom = TP + FN
            if denom == 0:
                print(f"{label}: -% (0/0)", flush=True)
            else:
                print(f"{label}: {TP/denom:.1%} ({int(TP)}/{int(denom)})", flush=True)


def build_performance_table(metrics_by_gt: pd.DataFrame) -> pd.DataFrame:
    """
    Builds a Performance table with two value columns:
      - Dates: uses standard calculation (Sensitivity / Specificity)
      - Histology: for benign/non-cancer specificity special handling:
          * Benign Specificity row:
              Dates     <- any_benign_all specificity
              Histology <- any_benign_histology specificity
          * Non-cancer Specificity row:
              Dates     <- non_cancer specificity
              Histology <- "N/A"

    Visual note:
      When "Histology Only" is empty for a row, the UI renders that cell as
      invisible so the "Dates" value appears centred across both columns.
      This is achieved in the DataTable style_data_conditional (see callback).
    """

    def _value_str_for(gt_code: str) -> str:
        """Return formatted value string for a single gt_code row."""
        if gt_code not in metrics_by_gt.index:
            return ""

        r = metrics_by_gt.loc[gt_code]
        TP, FP, TN, FN = r["TP"], r["FP"], r["TN"], r["FN"]

        is_specificity = gt_code in [
            "non_cancer",
            "any_benign_histology",
            "any_benign_non_histology",
            "any_benign_all",
        ]

        if is_specificity:
            denom = TN + FP
            numerator = TN
        else:
            denom = TP + FN
            numerator = TP

        if denom == 0:
            return "-% (0/0)"
        return f"{float(numerator)/float(denom):.1%} ({int(numerator)}/{int(denom)})"

    rows = []

    # --- 1) Build normal rows (everything except the benign/non-cancer specificity rows we want to combine) ---
    SKIP_GT_CODES = {
        "any_benign_all",
        "any_benign_histology",
        "any_benign_non_histology",
        "non_cancer",
    }

    for gt in PRINT_ORDER:
        if gt not in metrics_by_gt.index:
            continue
        if gt in SKIP_GT_CODES:
            continue

        label = DISPLAY_LABEL_MAP.get(gt, gt)

        # Sensitivity rows use the label as-is
        value_dates = _value_str_for(gt)

        # Targets keyed by label (or adjust if you key by something else)
        target_val, target_lim = TARGETS.get(label, ("", ""))

        rows.append({
            "Ground truth": label,
            "Target": target_val,
            "Min. Target": target_lim,
            "Value": value_dates,
            "Dates": value_dates,
            # Empty string signals the UI to "hide" this cell (pseudo-merge with Dates)
            "Histology Only": "",
        })

    # --- 2) Add Non-cancer Specificity row ---
    non_cancer_label = "Non-cancer Specificity"
    non_cancer_dates = _value_str_for("non_cancer")
    nc_target_val, nc_target_lim = TARGETS.get(non_cancer_label, ("", ""))

    rows.append({
        "Ground truth": non_cancer_label,
        "Target": nc_target_val,
        "Min. Target": nc_target_lim,
        "Value": non_cancer_dates,
        "Dates": non_cancer_dates,
        # "N/A" → will be coloured grey in the UI
        "Histology Only": "N/A",
    })

    # --- 3) Add Benign Specificity row (combined) ---
    benign_label = "Benign Specificity"
    benign_dates = _value_str_for("any_benign_all")         # Dates column uses (all)
    benign_hist  = _value_str_for("any_benign_histology")   # Histology column uses histology-only
    b_target_val, b_target_lim = TARGETS.get(benign_label, ("", ""))

    rows.append({
        "Ground truth": benign_label,
        "Target": b_target_val,
        "Min. Target": b_target_lim,
        "Value": benign_dates,
        "Dates": benign_dates,
        "Histology Only": benign_hist,
    })

    return pd.DataFrame(rows)


# =============================================================================
# Conditional styling helpers for perf-table
# =============================================================================

def build_perf_table_style_conditions(perf_data: list) -> list:
    """
    Returns a list of style_data_conditional rules for the performance table.

    Three kinds of rules are generated dynamically per-row:

    1. PSEUDO-MERGE: When "Histology Only" is empty, we hide that cell
       (transparent background, no border, no text) and horizontally centre
       the "Dates" cell so the value reads as spanning both columns visually.
       NOTE: Dash DataTable does not support true cell merging; this is the
       closest approximation using CSS tricks on individual cells.

    2. N/A GREY: Any cell whose value is exactly "N/A" gets a grey background.

    3. EMPTY TARGET GREY: Cells in "Target" or "Min. Target" that are empty
       ("", "None", or actually None) get a grey background.
    """
    conditions = []

    for i, row in enumerate(perf_data):
        # ------------------------------------------------------------------ #
        # 1. Pseudo-merge: when "Histology Only" is empty, we want the value  #
        #    in "Dates" to appear centred across both columns visually.       #
        #                                                                      #
        #    Strategy:                                                         #
        #      • Remove the RIGHT border of the "Dates" cell so there is no   #
        #        dividing line between the two columns.                        #
        #      • Keep the Histology Only cell's top/right/bottom borders so   #
        #        the outer table edge is intact, but remove its LEFT border   #
        #        (which is the shared wall with Dates) and make its text       #
        #        invisible.  Its background matches the row so it is seamless. #
        #      • The Dates cell gets a wide right-padding push so its text    #
        #        sits roughly in the visual centre of both columns combined.   #
        #                                                                      #
        #    Dash DataTable does not support colspan, so this CSS trick is    #
        #    the closest approximation to a merged cell.                      #
        # ------------------------------------------------------------------ #
        hist_val = row.get("Histology Only", "")
        if hist_val in ("", None, "None"):
            # To centre text across both Dates + Histology Only columns:
            #
            #   Default textAlign=center places text at: left_of_Dates + (dates_width / 2)
            #   We want it at:                           left_of_Dates + (dates_width / 2)
            #                                                           + (histology_width / 2)
            #
            #   Adding paddingLeft = histology_width / 2  shifts the centre
            #   point rightward by exactly half the Histology Only column,
            #   landing it at the midpoint of the two combined columns.
            #
            #   ┌─────────────── Dates ───────────────┬──── Histology Only ────┐
            #   │                        ↑ old centre  │  ↑ target centre       │
            #   │              <──── paddingLeft ────> │                        │
            #   └─────────────────────────────────────┴────────────────────────┘
            #
            #   HISTOLOGY_COL_WIDTH_PX should match the rendered width of the
            #   "Histology Only" column — adjust if you change column widths.
            HISTOLOGY_COL_WIDTH_PX = 150   # ← set to match your Histology Only column width
            conditions.append({
                "if": {"row_index": i, "column_id": "Dates"},
                "borderRight": "none",
                "textAlign": "center",
                "paddingLeft": f"{HISTOLOGY_COL_WIDTH_PX // 2}px",
            })
            # Keep outer borders; only suppress the left (shared) border.
            # Make text invisible so the empty cell is truly blank.
            conditions.append({
                "if": {"row_index": i, "column_id": "Histology Only"},
                "borderLeft": "none",
                "color": "transparent",   # hide any residual text without changing bg
            })

        # ------------------------------------------------------------------ #
        # 2. N/A cells → grey background                                      #
        # ------------------------------------------------------------------ #
        for col_id in ["Dates", "Histology Only", "Target", "Min. Target"]:
            if row.get(col_id) == "N/A":
                conditions.append({
                    "if": {"row_index": i, "column_id": col_id},
                    "backgroundColor": CELL_GREY,
                    "color": "#555555",
                })

        # ------------------------------------------------------------------ #
        # 3. Empty Target / Min. Target → grey background                     #
        # ------------------------------------------------------------------ #
        for col_id in ["Target", "Min. Target"]:
            cell_val = row.get(col_id, "")
            if cell_val in ("", None, "None"):
                conditions.append({
                    "if": {"row_index": i, "column_id": col_id},
                    "backgroundColor": CELL_GREY,
                })

    return conditions


def _json_safe_records(df: pd.DataFrame) -> list:
    out = []
    for rec in df.to_dict("records"):
        clean = {}
        for k, v in rec.items():
            if pd.isna(v):
                clean[k] = None
            elif isinstance(v, pd.Timestamp):
                clean[k] = v.isoformat()
            else:
                try:
                    clean[k] = v.item()
                except Exception:
                    clean[k] = v
        out.append(clean)
    return out


# =============================================================================
# Layout
# =============================================================================
def layout():
    return html.Div(
        style={"padding": "12px"},
        children=[
            html.Div(
                style={"display": "flex", "gap": "12px", "alignItems": "center", "flexWrap": "wrap"},
                children=[
                    dcc.Dropdown(
                        id=_id("org"),
                        options=organisation_dropdown_local(),
                        placeholder="Select an organisation…",
                        style={"minWidth": "420px"},
                    ),
                    dcc.DatePickerRange(
                        id=_id("dates"),
                        start_date=None,
                        end_date=None,
                        clearable=True,
                        display_format="DD/MM/YY",
                    ),
                    # ✅ Unique selector: only one quarter can be selected
                    dcc.RadioItems(
                        id=_id("quarter-radio"),
                        options=[{"label": q, "value": q} for q in QUARTER_COLS],
                        value=None,
                        inline=True,
                        style={"display": "flex", "gap": "14px", "flexWrap": "wrap"},
                        inputStyle={"marginRight": "6px", "transform": "scale(1.2)", "cursor": "pointer"},
                    ),
                ],
            ),

            dcc.Store(id=_id("quarter-dates"), data={"start": None, "end": None}),

            html.Div(id=_id("status"), style={"marginTop": "10px", "fontFamily": "system-ui"}),

            html.Div(
                style={"marginTop": "14px"},
                children=[
                    html.Div(
                        style={"display": "flex", "alignItems": "center", "gap": "10px"},
                        children=[
                            html.H4("TP/FP/TN/FN TABLE", style={"margin": 0, "fontFamily": "system-ui"}),
                            html.Button(
                                "Collapse",
                                id=_id("metrics-toggle"),
                                n_clicks=0,
                                style={
                                    "padding": "4px 10px",
                                    "fontFamily": "system-ui",
                                    "fontSize": "12px",
                                    "cursor": "pointer",
                                },
                            ),
                        ],
                    ),
                    html.Div(
                        id=_id("metrics-container"),
                        style={"marginTop": "8px"},
                        children=[
                            dash_table.DataTable(
                                id=_id("metrics-table"),
                                page_size=15,
                                style_table={
                                    "maxHeight": "500px",
                                    "overflowX": "auto",
                                    "overflowY": "auto",
                                    "maxWidth": "500px",
                                    "border": "1px solid #ddd",
                                },
                                style_cell={
                                    "textAlign": "center",
                                    "padding": "4px 6px",
                                    "fontFamily": "system-ui",
                                    "fontSize": "12px",
                                    "whiteSpace": "normal",
                                    "height": "auto",
                                },
                                style_header={
                                    "fontWeight": "700",
                                    "fontFamily": "system-ui",
                                    "fontSize": "12px",
                                    "padding": "4px 6px",
                                },
                            ),
                        ],
                    ),
                ],
            ),

            html.H4("Pathway sensitivity & Benign specificity", style={"marginTop": "18px", "fontFamily": "system-ui"}),
            dash_table.DataTable(
                id=_id("perf-table"),
                page_size=50,
                style_table={"maxWidth": "1000px","overflowX": "auto"},
                style_cell={"textAlign": "center", "padding": "8px", "fontFamily": "system-ui"},
                style_header={"fontWeight": "700", "fontFamily": "system-ui"},
                # style_data_conditional is set dynamically in the callback
                # so we initialise it to an empty list here
                style_data_conditional=[],
            ),
        ],
    )


# =============================================================================
# Callbacks
# =============================================================================
def register_callbacks(app):

    # Quarter radio (+ org change) -> validate -> write to Store + DatePicker
    @app.callback(
        Output(_id("quarter-radio"), "value"),
        Output(_id("quarter-dates"), "data"),
        Output(_id("dates"), "start_date"),
        Output(_id("dates"), "end_date"),
        Input(_id("quarter-radio"), "value"),
        Input(_id("org"), "value"),
    )
    def update_dates_from_quarter(selected_quarter, org):
        print(f"[Metrics tab] update_dates_from_quarter fired | quarter={selected_quarter} org={org}", flush=True)

        if not selected_quarter:
            return None, {"start": None, "end": None}, None, None

        if not quarter_has_dates_for_org(CSV_PATH, org, selected_quarter):
            return None, {"start": None, "end": None}, None, None

        start, end = get_quarter_dates_for_org(CSV_PATH, org, selected_quarter)
        if not start or not end:
            return None, {"start": None, "end": None}, None, None

        return selected_quarter, {"start": start, "end": end}, start, end

    # -------------------------------------------------------------------------
    # Main callback: recompute metrics whenever org / dates / quarter changes.
    # Now also returns style_data_conditional so the perf-table can apply
    # pseudo-merge, N/A grey, and empty-target grey styling dynamically.
    # -------------------------------------------------------------------------
    @app.callback(
        Output(_id("status"), "children"),
        Output(_id("metrics-table"), "columns"),
        Output(_id("metrics-table"), "data"),
        Output(_id("perf-table"), "columns"),
        Output(_id("perf-table"), "data"),
        Output(_id("perf-table"), "style_data_conditional"),   # ← NEW output
        Input(_id("org"), "value"),
        Input(_id("dates"), "start_date"),
        Input(_id("dates"), "end_date"),
        Input(_id("quarter-dates"), "data"),
    )
    def update_outputs(org, picker_start, picker_end, quarter_dates):
        print(
            f"[Metrics tab] update_outputs fired | org={org} "
            f"picker=({picker_start},{picker_end}) quarter_dates={quarter_dates}",
            flush=True
        )

        # Return empty/default styling when no org is selected
        if not org:
            return "Select an organisation to calculate metrics.", [], [], [], [], []

        q_start = (quarter_dates or {}).get("start")
        q_end   = (quarter_dates or {}).get("end")
        start_date = q_start or picker_start
        end_date   = q_end   or picker_end

        df = fetch_filtered_data(org=org, start_date=start_date, end_date=end_date)

        org_label = ALL_FACILITIES_LABEL if org == ALL_FACILITIES_VALUE else org
        date_info = f"{start_date} → {end_date}" if (start_date or end_date) else "no date filter"
        status = f"Loaded {len(df):,} rows | org={org_label} | {date_info}"

        print("\n" + "=" * 110, flush=True)
        print(f"[Metrics tab] org={org_label} | dates={date_info} | rows={len(df):,}", flush=True)
        print("=" * 110, flush=True)

        if df.empty:
            print("[Metrics tab] No data after filters.", flush=True)
            return status, [], [], [], [], []

        # Calculations
        df = split_any_benign_ground_truth(df)
        cm = build_cm(df)
        mapping = load_mapping(MAPPING_CSV_PATH)
        metrics_by_gt = compute_metrics(cm, mapping)

        # Terminal prints (kept)
        print("\nCalculated TP/FP/TN/FN for each final_diagnosis:\n", flush=True)
        print(metrics_by_gt, flush=True)
        print_metric(metrics_by_gt)

        # ------------------------------
        # UI Table 1: TP/FP/TN/FN
        # ------------------------------
        metrics_df = metrics_by_gt.reset_index()
        first_col = metrics_df.columns[0]  # robust: whatever pandas called the index column
        metrics_df = metrics_df.rename(columns={first_col: "ground_truth_code"})

        metrics_df["ground_truth"] = (
            metrics_df["ground_truth_code"].astype(str).map(DISPLAY_LABEL_MAP).fillna(metrics_df["ground_truth_code"])
        )

        metrics_df = metrics_df[["ground_truth", "TP", "FP", "TN", "FN"]].copy()
        for c in ["TP", "FP", "TN", "FN"]:
            metrics_df[c] = pd.to_numeric(metrics_df[c], errors="coerce").fillna(0).astype(int)

        metrics_cols = [{"name": c, "id": c} for c in metrics_df.columns]
        metrics_data = _json_safe_records(metrics_df)

        # ------------------------------
        # UI Table 2: Performance
        # ------------------------------
        perf_df = build_performance_table(metrics_by_gt).copy()
        for c in ["Ground truth", "Target", "Min. Target", "Value", "Dates", "Histology Only"]:
            perf_df[c] = perf_df[c].astype(str).fillna("")

        def format_date(date_str):
            return datetime.strptime(date_str, "%Y-%m-%d").strftime("%d %b %Y") if date_str else ""

        if start_date and end_date:
            date_interval = f"{format_date(start_date)} - {format_date(end_date)}"
        else:
            date_interval = ""

        dates_header = f"{date_interval}"   # e.g. "01 Jan 2025 - 31 Mar 2025"

        perf_cols = [
            {"name": "Ground truth", "id": "Ground truth"},
            {"name": "Target", "id": "Target"},
            {"name": "Min. Target", "id": "Min. Target"},
            {"name": dates_header, "id": "Dates"},           # ✅ display-friendly header
            {"name": "Histology Only", "id": "Histology Only"},
        ]

        # Build the serialisable records (only include columns shown in the table)
        perf_data = _json_safe_records(
            perf_df[["Ground truth", "Target", "Min. Target", "Value", "Dates", "Histology Only"]]
        )

        # ------------------------------------------------------------------ #
        # Build per-row conditional styles for the performance table.         #
        # This handles:                                                        #
        #   • pseudo-merging Dates + Histology Only when Histology is empty   #
        #   • grey background for "N/A" cells                                 #
        #   • grey background for empty Target / Min. Target cells            #
        # ------------------------------------------------------------------ #
        perf_style_conditions = build_perf_table_style_conditions(perf_data)

        return status, metrics_cols, metrics_data, perf_cols, perf_data, perf_style_conditions

    # Collapse / Expand table
    @app.callback(
        Output(_id("metrics-container"), "style"),
        Output(_id("metrics-toggle"), "children"),
        Input(_id("metrics-toggle"), "n_clicks"),
        State(_id("metrics-container"), "style"),
    )

    def toggle_metrics_table(n_clicks, current_style):
        # Default state → collapsed
        if not n_clicks:
            return {"display": "none"}, "▶"
        # Odd clicks → expand
        if n_clicks % 2 == 1:
            return {"marginTop": "8px"}, "▼"
        # Even clicks → collapse
        return {"display": "none"}, "▶"
