# ======================================================================================================================
# This tab has the code to create a CM, with the possibility of filtering by date and facility
# When clicking the cells, a pop up appears with lesionId information + button to download this info in CSV format
# Data is extracted from an SQL db (currently local one)
# ======================================================================================================================

import re
from typing import Optional, Dict, List
from configparser import ConfigParser
import pandas as pd
from dash import html, dcc, Input, Output, State, no_update, dash_table
import mysql.connector

CM_SQL_TAB_VALUE = "CM_SQL_tab"
ALL_FACILITIES_VALUE = "__ALL_FACILITIES__"
ALL_FACILITIES_LABEL = "ALL FACILITIES"


# -------- Colours for CM (replicating report style) --------
HEADER_YELLOW = "#FFF200"
HEADER_BEIGE = "#F6E8B1"
TOTAL_BLUE = "#CFE0EA"
GRID_GREY = "#C9C9C9"
FINAL_DIAG_COL_WIDTH = "250px"
CELL_CLICK_GREEN = "rgba(144, 238, 144, 0.3)"
CELL_CLICK_RED = "rgba(255, 99, 71, 0.3)"
HIGHLIGHT_BLUE = "#88c2e3"


# -------- Adding a prefix, so there aren't duplicate errors between CSV tab and this one --------
PFX = "sql"
def _id(suffix: str) -> str:
    return f"{PFX}-{suffix}"


# -------- DB configuration and connection --------
# Credentials + db and table names
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/local_credentials.ini"
LOCAL_DB_NAME = "db_local"
LOCAL_TABLE_NAME = "new_table"  # "filtered_data"

# Read credentials from .ini (NOT JSON)
config = ConfigParser()
config.read(CREDENTIALS_INI_PATH)

db_config = {
    "host": config["mysql"].get("host", "localhost"),
    "user": config["mysql"].get("user", ""),
    "password": config["mysql"].get("password", ""),
    # prefer explicit database in ini; otherwise fall back to LOCAL_DB_NAME
    "database": config["mysql"].get("database", LOCAL_DB_NAME),
    "port": config["mysql"].getint("port", 3306),
}

conn = mysql.connector.connect(**db_config)
cursor = conn.cursor()

# ✅ Allowed dermProductVersion values
ALLOWED_DERM_PRODUCT_VERSIONS = ["4.0.0", "4.0.1", "4.0.2", "4.1.0"]


# -------- Extract unique organisations from db --------
def get_organisations_local() -> List[str]:
    query = f"""
        SELECT DISTINCT
               organisation
        FROM {LOCAL_TABLE_NAME}
        WHERE organisation IS NOT NULL
          AND organisation <> ''
        ORDER BY organisation;
    """
    cursor.execute(query)
    rows = cursor.fetchall()
    return [row[0] for row in rows]


# Optional: keep exclusions if you still want them locally.
EXCLUDED_ORGANISATIONS = {
    "Default Cloned Org - REMOTE",
    "Ashford and St Peter's Hospitals NHS Foundati",
    "University Hospitals Bristol and Weston NHS F",
    "SA Tech Test Org",
    "SA Test - PDS",
    "SA Test - UHB PAS",
}


def organisation_dropdown_local() -> List[dict]:
    opts = [
        {"label": ALL_FACILITIES_LABEL, "value": ALL_FACILITIES_VALUE}  # Manually add an all facilities
    ]
    opts += [
        {"label": o, "value": o}
        for o in get_organisations_local()
        if o not in EXCLUDED_ORGANISATIONS
    ]
    return opts


# =============================================================================
# Diagnosis mapping + ordering (same as CSV tab)
# =============================================================================
DIAGNOSIS_LABEL_MAP = {
    "MM_inv": "Melanoma",
    "MM_non_inv": "Melanoma",
    "AK": "Actinic Keratosis",
    "AN": "Atypical Naevus",
    "IEC": "Bowen's disease (IEC)",
    "any_benign": "Benign",
    "ref_other": "Refer 'Other'",
    "non_cancer": "Non-cancer",
    "SCC_no_KA": "SCC",
    "KA": "SCC",
    "mal_other": "Malignant 'Other'",
}
DERM_LABEL_MAP = {
    "MM": "Melanoma",
    "any_benign": "Benign",
    "AN": "Atypical",
}

DERM_LABEL_ORDER = ["Melanoma", "SCC", "BCC", "IEC", "AK", "Atypical", "Benign"]
DIAGM_LABEL_ORDER = [
    "Melanoma", "SCC", "BCC", "Malignant 'Other'", "Bowen's disease (IEC)",
    "Actinic Keratosis", "Atypical Naevus", "Refer 'Other'", "Non-cancer", "Benign"
]


def build_confusion_matrix(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ground_truth"] = df["ground_truth_diagnosis"].map(DIAGNOSIS_LABEL_MAP).fillna(df["ground_truth_diagnosis"])
    df["derm_result"] = df["DERM_diagnosis"].map(DERM_LABEL_MAP).fillna(df["DERM_diagnosis"])
    cm = pd.crosstab(df["ground_truth"], df["derm_result"])
    cm = cm.reindex(index=DIAGM_LABEL_ORDER, columns=DERM_LABEL_ORDER, fill_value=0)
    return cm


def add_totals(cm: pd.DataFrame) -> pd.DataFrame:
    cm = cm.copy()
    cm["Total"] = cm.sum(axis=1)
    total_row = cm.sum(axis=0).to_frame().T
    total_row.index = ["Total"]
    return pd.concat([cm, total_row])


def build_cell_case_map(df: pd.DataFrame) -> Dict[str, List[dict]]:
    case_col = "caseId"
    lesion_col = "lesionIndex"
    date_col = "dateCreated"
    asses_col = "dermAssessmentStatus"
    if case_col not in df.columns or lesion_col not in df.columns:
        return {}

    df = df.copy()
    df["ground_truth"] = df["ground_truth_diagnosis"].map(DIAGNOSIS_LABEL_MAP).fillna(df["ground_truth_diagnosis"])
    df["derm_result"] = df["DERM_diagnosis"].map(DERM_LABEL_MAP).fillna(df["DERM_diagnosis"])

    out: Dict[str, List[dict]] = {}
    for (r, c), g in df.groupby(["ground_truth", "derm_result"]):
        out[f"{r}|||{c}"] = (
            g[[case_col, lesion_col]]
            .astype({case_col: str})
            .to_dict("records")
        )
    return out


LABEL_MAP = {
    "AK": "AK",
    "Actinic Keratosis": "AK",
    "IEC": "IEC",
    "Bowen's disease (IEC)": "IEC",
    "Atypical": "Atypical",
    "Atypical Naevus": "Atypical",
}


def canonical(label: str) -> str:
    return LABEL_MAP.get(label, label)


# =============================================================================
# SQL data fetch
# =============================================================================
def fetch_filtered_data_sql(org: Optional[str], start_date: Optional[str], end_date: Optional[str]) -> pd.DataFrame:
    where_clauses: List[str] = []
    params: List = []

    # Filter for Assessed only (keeping your existing value)
    where_clauses.append("dermAssessmentStatus = %s")
    params.append("Assesed")

    # Filter out abandoned cases
    where_clauses.append("caseStatus != %s")
    params.append("CASE_ABANDONED")


    # Filter by dermProductVersion
    where_clauses.append(
        f"dermProductVersion IN ({', '.join(['%s'] * len(ALLOWED_DERM_PRODUCT_VERSIONS))})"
    )
    params.extend(ALLOWED_DERM_PRODUCT_VERSIONS)

    # Only add org filter if it's a real organisation (not ALL)
    if org and org != ALL_FACILITIES_VALUE:
        where_clauses.append("organisation = %s")
        params.append(org)

    if start_date:
        where_clauses.append("DATE(dateCreated) >= %s")  # Use DATE() to compare just the date part
        params.append(start_date)

    if end_date:
        where_clauses.append("DATE(dateCreated) <= %s")  # Use DATE() to compare just the date part
        params.append(end_date)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    query = f"""
        SELECT *
        FROM {LOCAL_TABLE_NAME}
        {where_sql}
    """

    cursor.execute(query, params)
    rows = cursor.fetchall()
    col_names = [desc[0] for desc in cursor.description]

    df = pd.DataFrame(rows, columns=col_names)

    if "dateCreated" in df.columns:
        df["dateCreated"] = pd.to_datetime(df["dateCreated"], errors="coerce")

    return df

# =============================================================================
# Extract Q dates from CSV file
# =============================================================================

# =============================================================================
# Layout
# =============================================================================
def layout():
    return html.Div(
        className="cm-container",
        children=[
            html.Div(
                className="cm-controls-row",
                children=[
                    dcc.Dropdown(
                        id=_id("org"),
                        options=organisation_dropdown_local(),
                        placeholder="Select an organisation… (SQL)",
                        className="cm-org-dropdown",
                    ),
                    dcc.DatePickerRange(
                        id=_id("dates"),
                        start_date=None,  # None, "2024-04-18",
                        end_date=None,    # None,
                        clearable=True,
                        display_format="DD/MM/YY",
                        className="cm-date-picker",
                    ),
                ],
            ),

            html.Div(id=_id("file"), className="cm-file-info"),
            dcc.Store(id=_id("cellmap")),
            dcc.Store(id=_id("table-data")),
            dcc.Store(id=_id("labelled-cols")),

            dcc.Store(id=_id("df-store")),
            dcc.Store(id=_id("modal-export-data")),
            dcc.Download(id=_id("download-csv")),

            html.Div(
                id=_id("wrapper"),
                className="cm-wrapper",
                children=[
                    html.Div("DERM Classification ↔", className="cm-derm-banner"),
                    html.Div(
                        className="cm-table-container",
                        children=[
                            dash_table.DataTable(
                                id=_id("table"),
                                page_size=50,
                                cell_selectable=True,
                                active_cell=None,
                                style_table={"overflowY": "hidden", "border": "none"},
                                style_header={
                                    "backgroundColor": HEADER_BEIGE,
                                    "fontWeight": "800",
                                    "textAlign": "center",
                                    "fontFamily": "system-ui",
                                    "whiteSpace": "nowrap",
                                    "padding": "10px 12px",
                                },
                                style_cell={
                                    "textAlign": "center",
                                    "padding": "10px 12px",
                                    "fontFamily": "system-ui",
                                    "backgroundColor": "white",
                                },
                                style_header_conditional=[
                                    {
                                        "if": {"column_id": "Final Diagnosis ↓"},
                                        "backgroundColor": HEADER_YELLOW,
                                        "fontWeight": "800",
                                        "textAlign": "center",
                                    },
                                    {
                                        "if": {"column_id": "Total"},
                                        "backgroundColor": TOTAL_BLUE,
                                        "fontWeight": "800",
                                        "textAlign": "center",
                                    },
                                ],
                            ),
                        ],
                    ),
                ],
            ),

            html.Div(
                id=_id("modal"),
                className="cm-modal",
                children=[
                    html.Div(
                        className="cm-modal-header",
                        children=[
                            html.H4(id=_id("modal-title"), className="cm-modal-title"),
                            html.Button("✕", id=_id("close"), className="cm-modal-close"),
                        ],
                    ),
                    html.Div(
                        id=_id("modal-body"),
                        className="cm-modal-body",
                        children=[
                            html.Div(
                                className="cm-cases-row",
                                style={"display": "flex", "alignItems": "center", "gap": "12px"},
                                children=[
                                    html.P("Cases: 0", id=_id("cases-count"), className="cm-case-count", style={"margin": 0}),
                                    html.Button(
                                        "Download CSV",
                                        id=_id("download-btn"),
                                        className="cm-download-btn",
                                        style={"display": "none"},
                                    ),
                                ],
                            ),
                            html.P("Lesion(s):", id=_id("case-label"), className="cm-case-label"),
                            html.Div(id=_id("case-list-container"), className="cm-case-scroll"),
                        ],
                    ),
                ],
            ),

            html.Div(id=_id("backdrop"), className="cm-backdrop", n_clicks=0),
        ],
    )


# =============================================================================
# Callbacks
# =============================================================================
def register_callbacks(app):

    @app.callback(
        Output(_id("table"), "columns"),
        Output(_id("table"), "data"),
        Output(_id("table"), "active_cell"),
        Output(_id("table"), "style_data_conditional"),
        Output(_id("file"), "children"),
        Output(_id("wrapper"), "className"),
        Output(_id("cellmap"), "data"),
        Output(_id("table-data"), "data"),
        Output(_id("labelled-cols"), "data"),
        Output(_id("df-store"), "data"),
        Input(_id("org"), "value"),
        Input(_id("dates"), "start_date"),
        Input(_id("dates"), "end_date"),
        prevent_initial_call=True,
    )
    def update_matrix(org, start_date, end_date):
        if not org:
            return (
                no_update, no_update, None, no_update,
                "", "cm-wrapper",
                no_update, no_update, no_update,
                []
            )

        df = fetch_filtered_data_sql(org=org, start_date=start_date, end_date=end_date)

        if df.empty:
            return (
                [], [], None, [],
                f"No rows found in {LOCAL_DB_NAME}.{LOCAL_TABLE_NAME} for {org} (current date filter).",
                "cm-wrapper",
                {}, [], [],
                []
            )

        cm = build_confusion_matrix(df)
        cm_totals = add_totals(cm)
        cellmap = build_cell_case_map(df)

        table_df = cm_totals.reset_index().rename(columns={"index": "Final Diagnosis ↓"})
        labelled_cols = list(cm.columns)

        all_columns = [{"name": "Final Diagnosis ↓", "id": "Final Diagnosis ↓"}] + [
            {"name": c, "id": c} for c in labelled_cols
        ] + [{"name": "Total", "id": "Total"}]

        table_data = table_df.to_dict("records")

        style_conditions = [
            {
                "if": {"column_id": "Final Diagnosis ↓"},
                "backgroundColor": HEADER_BEIGE,
                "fontWeight": "800",
                "textAlign": "center",
                "whiteSpace": "normal",
                "width": FINAL_DIAG_COL_WIDTH,
                "minWidth": FINAL_DIAG_COL_WIDTH,
                "maxWidth": FINAL_DIAG_COL_WIDTH,
            },
            {
                "if": {"column_id": "Total"},
                "backgroundColor": TOTAL_BLUE,
                "fontWeight": "800",
                "textAlign": "center",
            },
            {
                "if": {"filter_query": '{Final Diagnosis ↓} = "Total"'},
                "backgroundColor": TOTAL_BLUE,
                "fontWeight": "800",
            },
        ]

        for row_idx, row_data in enumerate(table_data):
            row_label = row_data.get("Final Diagnosis ↓")
            if row_label == "Total":
                continue

            for col in labelled_cols:
                match = canonical(row_label) == canonical(col)
                bg_color = CELL_CLICK_GREEN if match else CELL_CLICK_RED
                border_color = "green" if match else "red"

                style_conditions.append({
                    "if": {"row_index": row_idx, "column_id": col, "state": "active"},
                    "backgroundColor": bg_color,
                    "border": f"2px solid {border_color}",
                })

        style_conditions += [
            {"if": {"state": "active", "column_id": "Total"}, "backgroundColor": HIGHLIGHT_BLUE, "border": "none"},
            {"if": {"state": "active", "filter_query": '{Final Diagnosis ↓} = "Total"'}, "backgroundColor": HIGHLIGHT_BLUE, "border": "none"},
        ]

        df_store = df.to_dict("records")
        org_label = ALL_FACILITIES_LABEL if org == ALL_FACILITIES_VALUE else org
        msg = f"Loaded SQL: {LOCAL_DB_NAME}.{LOCAL_TABLE_NAME} | org={org_label}"

        return (
            all_columns,
            table_data,
            None,
            style_conditions,
            msg,
            "cm-wrapper visible",
            cellmap,
            table_data,
            labelled_cols,
            df_store,
        )

    @app.callback(
        Output(_id("modal"), "className"),
        Output(_id("modal-title"), "children"),
        Output(_id("backdrop"), "className"),
        Output(_id("cases-count"), "children"),
        Output(_id("download-btn"), "style"),
        Output(_id("case-list-container"), "children"),
        Output(_id("modal-export-data"), "data"),
        Input(_id("table"), "active_cell"),
        State(_id("cellmap"), "data"),
        State(_id("table-data"), "data"),
        State(_id("labelled-cols"), "data"),
        prevent_initial_call=True,
    )
    def show_cell_details(active, cellmap, table_data, labelled_cols):
        hidden_btn = {"display": "none"}

        if not active or not cellmap or not table_data:
            return "cm-modal", "", "cm-backdrop", "Cases: 0", hidden_btn, "", []

        row = active.get("row")
        col_id = active.get("column_id")

        if col_id in ("Final Diagnosis ↓", "Total") or (labelled_cols and col_id not in labelled_cols):
            return "cm-modal", "", "cm-backdrop", "Cases: 0", hidden_btn, "", []

        if row is None or row >= len(table_data):
            return "cm-modal", "", "cm-backdrop", "Cases: 0", hidden_btn, "", []

        row_label = table_data[row].get("Final Diagnosis ↓")
        if row_label == "Total":
            return "cm-modal", "", "cm-backdrop", "Cases: 0", hidden_btn, "", []

        match = canonical(row_label) == canonical(col_id)
        title_class = "cm-title-match" if match else "cm-title-mismatch"
        title = html.Span(f"{row_label} × {col_id}", className=title_class)

        key = f"{row_label}|||{col_id}"
        pairs = cellmap.get(key, [])

        n = len(pairs)
        cases_text = f"Cases: {n}"

        if n == 0:
            return (
                "cm-modal visible",
                title,
                "cm-backdrop visible",
                cases_text,
                hidden_btn,
                html.Div("No cases found"),
                []
            )

        show_btn = {"display": "inline-block"}

        display_ids = [f"{p['caseId']}-{p['lesionIndex']}" for p in pairs]
        case_list = html.Ul(
            [html.Li(s, className="cm-case-item") for s in display_ids],
            className="cm-case-list"
        )

        return (
            "cm-modal visible",
            title,
            "cm-backdrop visible",
            cases_text,
            show_btn,
            case_list,
            pairs,
        )

    @app.callback(
        Output(_id("download-csv"), "data"),
        Input(_id("download-btn"), "n_clicks"),
        State(_id("modal-export-data"), "data"),
        State(_id("df-store"), "data"),
        prevent_initial_call=True,
    )
    def download_modal_csv(n_clicks, selected_pairs, df_store):
        if not selected_pairs:
            return no_update

        # Normalise and dedupe selected pairs
        sel = pd.DataFrame(selected_pairs)
        if sel.empty or "caseId" not in sel.columns or "lesionIndex" not in sel.columns:
            return no_update

        sel["caseId"] = sel["caseId"].astype(str)
        sel["lesionIndex"] = pd.to_numeric(sel["lesionIndex"], errors="coerce")
        sel = sel.dropna(subset=["lesionIndex"]).drop_duplicates(subset=["caseId", "lesionIndex"])

        if sel.empty:
            return no_update

        # Build a parameterised WHERE clause like:
        # (caseId=%s AND lesionIndex=%s) OR (caseId=%s AND lesionIndex=%s) ...
        where_parts = []
        params = []
        for row in sel.itertuples(index=False):
            where_parts.append("(caseId = %s AND lesionIndex = %s)")
            params.extend([row.caseId, int(row.lesionIndex)])

        where_sql = " OR ".join(where_parts)

        # ✅ Re-apply the same filters used in fetch_filtered_data_sql so export stays consistent

        query = f"""
            SELECT *
            FROM {LOCAL_TABLE_NAME}
            WHERE ({where_sql})
              AND dermAssessmentStatus = %s
              AND caseStatus != %s
              AND dermProductVersion IN ({', '.join(['%s'] * len(ALLOWED_DERM_PRODUCT_VERSIONS))})
        """

        params.append("Assesed")
        params.append("CASE_ABANDONED")
        params.extend(ALLOWED_DERM_PRODUCT_VERSIONS)

        # IMPORTANT: use a fresh cursor (safer in Dash callbacks)
        cur = conn.cursor()
        cur.execute(query, params)
        rows = cur.fetchall()
        col_names = [desc[0] for desc in cur.description]
        cur.close()

        out = pd.DataFrame(rows, columns=col_names)

        return dcc.send_data_frame(out.to_csv, "cm_sql_cell_cases_all_db_columns.csv", index=False)

    @app.callback(
        Output(_id("modal"), "className", allow_duplicate=True),
        Output(_id("backdrop"), "className", allow_duplicate=True),
        Input(_id("close"), "n_clicks"),
        Input(_id("backdrop"), "n_clicks"),
        prevent_initial_call=True,
    )
    def close_modal(close_clicks, backdrop_clicks):
        return "cm-modal", "cm-backdrop"
