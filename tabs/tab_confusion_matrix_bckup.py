# CONFUSION MATRIX TAB
# DataTable + date filtering
# ------------------------------------------

import re
from pathlib import Path
from typing import Optional, Dict, List
from configparser import ConfigParser
import pandas as pd
from dash import (html, dcc, Input, Output, State,no_update, dash_table)
from sqlalchemy import create_engine, text


CM_TAB_VALUE = "CM_tab"

# --- Define paths to folder we are reading CSVs from + credentials ---
CSV_FOLDER = Path("output_q2_2025")
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"


# ------ Define colours for styling ------
HEADER_YELLOW = "#FFF200"
HEADER_BEIGE = "#F6E8B1"
TOTAL_BLUE = "#CFE0EA"
GRID_GREY = "#C9C9C9"
FINAL_DIAG_COL_WIDTH = "250px"
CELL_CLICK_GREEN = "rgba(144, 238, 144, 0.3)"
CELL_CLICK_RED = "rgba(255, 99, 71, 0.3)"
HIGHLIGHT_BLUE = "#88c2e3"


# ------ Functions to connect to Savana and extract organisations ------
def get_engine():
    config = ConfigParser()
    config.read(CREDENTIALS_INI_PATH)
    engine_url = (
        f"mysql+pymysql://{config['mysql']['user']}:"
        f"{config['mysql']['password']}@"
        f"{config['mysql']['host']}:"
        f"{config['mysql']['port']}/"
        f"{config['mysql']['database']}"
    )
    return create_engine(engine_url)

def get_organisations() -> list[str]:
    query = """
        SELECT DISTINCT organisation
        FROM lesions
        WHERE organisation IS NOT NULL AND organisation <> ''
        ORDER BY organisation;
    """
    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(text(query)).fetchall()]

# We need to exclude some organisations, either because they are testing or because they appear twice in Savana
EXCLUDED_ORGANISATIONS = {
    "Default Cloned Org - REMOTE",
    "Default Cloned Org - REMOTE",
    "Ashford and St Peter's Hospitals NHS Foundati",
    "University Hospitals Bristol and Weston NHS F",
    "SA Tech Test Org",
    "SA Test - PDS",
    "SA Test - UHB PAS"
}

# ------ Create a drodpwon with the organisations ------
def organisation_dropdown() -> list[dict]:
    return [
        {"label": o, "value": o}
        for o in get_organisations()
        if o not in EXCLUDED_ORGANISATIONS
    ]



# ------ Functions for CSV files: clean org + match to file ------
def format_org_name(s: str) -> str:
    s = s.lower().replace(" ", "_") # Savana has spaces, csvs have _
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s

# def find_csv_file(org: str) -> Optional[Path]:
#     org_formatted = format_org_name(org)
#     for p in CSV_FOLDER.rglob("*.csv"):
#         if f"df_full_debug_{org_formatted}" in format_org_name(p.name):
#             return p
#     return None


def find_csv_file(org: str) -> Optional[Path]:
    org_formatted = format_org_name(org)

    # df_full_debug_<org>_<4digits>...
    pat = re.compile(rf"^df_full_debug_{re.escape(org_formatted)}_\d{{4}}") # add 4 digits to differentiate UHB and UHB_cd

    for p in CSV_FOLDER.rglob("*.csv"):
        stem = format_org_name(p.stem)  # use stem (no .csv)
        if pat.match(stem):
            return p
    return None


# ------ Data prep for CMatrix: define mapping of diagnosis and derm + order ------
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
# Define order of elements in the matrix
DERM_LABEL_ORDER = ["Melanoma", "SCC", "BCC", "IEC", "AK", "Atypical", "Benign"]
DIAGM_LABEL_ORDER = ["Melanoma", "SCC", "BCC", "Malignant 'Other'","Bowen's disease (IEC)", "Actinic Keratosis","Atypical Naevus", "Refer 'Other'", "Non-cancer", "Benign"]


# ------ Confusion matrix: build matrix, add totals ------
def build_confusion_matrix(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ground_truth"] = df["final_diagnosis"].map(DIAGNOSIS_LABEL_MAP).fillna(df["final_diagnosis"])
    df["derm_result"] = df["DERM_diagnosis"].map(DERM_LABEL_MAP).fillna(df["DERM_diagnosis"])
    cm = pd.crosstab(df["ground_truth"], df["derm_result"])
    cm = cm.reindex(index=DIAGM_LABEL_ORDER, columns=DERM_LABEL_ORDER, fill_value=0)
    return cm

# Add total column and row to matrix - need to double check
def add_totals(cm: pd.DataFrame) -> pd.DataFrame:
    cm = cm.copy()
    cm["Total"] = cm.sum(axis=1) # Total per row
    total_row = cm.sum(axis=0).to_frame().T # Total per column + transpose
    total_row.index = ["Total"]
    return pd.concat([cm, total_row])

# Build map for each ground_truth, derm_result -> list of caseIds (extracted from csv)
def build_cell_case_map(df: pd.DataFrame) -> Dict[str, List[str]]:
    case_col = "caseId"
    if case_col not in df.columns:
        return {}
    df = df.copy()
    df["ground_truth"] = df["final_diagnosis"].map(DIAGNOSIS_LABEL_MAP).fillna(df["final_diagnosis"])
    df["derm_result"] = df["DERM_diagnosis"].map(DERM_LABEL_MAP).fillna(df["DERM_diagnosis"])

    out: Dict[str, List[str]] = {}
    for (r, c), g in df.groupby(["ground_truth", "derm_result"]): # group df in pairs
        out[f"{r}|||{c}"] = g[case_col].astype(str).tolist()
    return out



# ------ Dashboard layout ------
def layout():
    return html.Div(
        className="cm-container",
        children=[
            # Controls row: org dropdown + dates selector
            html.Div(
                className="cm-controls-row",
                children=[
                    dcc.Dropdown(
                        id="cm-org",
                        options=organisation_dropdown(),
                        placeholder="Select an organisation…",
                        className="cm-org-dropdown",
                    ),
                    dcc.DatePickerRange(
                        id="cm-dates",
                        start_date=None,
                        end_date=None,
                        display_format="DD/MM/YY",
                        className="cm-date-picker",
                    ),
                ],
            ),

            # Everything else must be in this children list
            html.Div(id="cm-file", className="cm-file-info"),
            dcc.Store(id="cm-cellmap"), # mapping from table to caseIds
            dcc.Store(id="cm-table-data"), # data table
            dcc.Store(id="cm-labelled-cols"),

            html.Div(
                id="cm-wrapper",
                className="cm-wrapper",
                children=[
                    html.Div("DERM Classification ↔", className="cm-derm-banner"),
                    html.Div(
                        className="cm-table-container",
                        children=[
                            dash_table.DataTable(
                                id="cm-table",
                                page_size=50,
                                cell_selectable=True,
                                active_cell=None,
                                style_table={"overflowY": "hidden", "border": "none"},
                                style_header={ # DERM labels
                                    "backgroundColor": HEADER_BEIGE,
                                    "fontWeight": "800",
                                    "textAlign": "center",
                                    "fontFamily": "system-ui",
                                    "whiteSpace": "nowrap",
                                    "padding": "10px 12px",
                                },
                                style_cell={ # Inside matrix content: numbers
                                    "textAlign": "center",
                                    "padding": "10px 12px",
                                    "fontFamily": "system-ui",
                                    "backgroundColor": "white",
                                },
                                style_header_conditional=[ # Final diagnosis label
                                    {
                                        "if": {"column_id": "Final Diagnosis ↓"},
                                        "backgroundColor": HEADER_YELLOW,
                                        "fontWeight": "800",
                                        "textAlign": "center",
                                    },
                                    {
                                        "if": {"column_id": "Total"}, # Total: right hand side label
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

            # Modal
            html.Div(
                id="cm-modal",
                className="cm-modal",
                children=[
                    html.Div(
                        className="cm-modal-header",
                        children=[
                            html.H4(id="cm-modal-title", className="cm-modal-title"),
                            html.Button("✕", id="cm-close", className="cm-modal-close"),
                        ],
                    ),
                    html.Div(id="cm-modal-body", className="cm-modal-body"),
                ],
            ),

            # Backdrop
            html.Div(id="cm-backdrop", className="cm-backdrop", n_clicks=0),
        ],
    )



# ============================================================================
# Callbacks
# ============================================================================
def register_callbacks(app):

    # ------------------------------------------------------------
    # 1) Build / update confusion matrix table(s)
    # ------------------------------------------------------------
    @app.callback(
        Output("cm-table", "columns"),
        Output("cm-table", "data"),
        Output("cm-table", "active_cell"),
        Output("cm-table", "style_data_conditional"),
        Output("cm-file", "children"),
        Output("cm-wrapper", "className"),
        Output("cm-cellmap", "data"),
        Output("cm-table-data", "data"),
        Output("cm-labelled-cols", "data"),
        Input("cm-org", "value"),
        Input("cm-dates", "start_date"),
        Input("cm-dates", "end_date"),
        prevent_initial_call=True,
    )
    def update_matrix(org, start_date, end_date):
        if not org:
            return (
                no_update, no_update, None, no_update,
                "", "cm-wrapper",
                no_update, no_update, no_update
            )

        file = find_csv_file(org)
        if not file:
            return (
                [], [], None, [],
                f"No file found for {org}", "cm-wrapper",
                {}, [], []
            )

        # Load CSV
        df = pd.read_csv(file)

        # Ensure dateCreated is datetime
        if "dateCreated" in df.columns:
            df["dateCreated"] = pd.to_datetime(df["dateCreated"], errors="coerce")

        # Apply date filters
        if start_date:
            df = df[df["dateCreated"] >= pd.to_datetime(start_date)]
        if end_date:
            df = df[df["dateCreated"] <= pd.to_datetime(end_date)]

        # Build confusion matrix
        cm = build_confusion_matrix(df)
        cm_totals = add_totals(cm)

        # Build cell-to-caseId map
        cellmap = build_cell_case_map(df)

        # Prepare DataTable data - now includes Total column
        table_df = cm_totals.reset_index().rename(columns={"index": "Final Diagnosis ↓"})

        labelled_cols = list(cm.columns)  # ONLY labelled columns (excludes "Total")

        # All columns: Final Diagnosis + labelled columns + Total
        all_columns = [{"name": "Final Diagnosis ↓", "id": "Final Diagnosis ↓"}] + [
            {"name": c, "id": c} for c in labelled_cols
        ] + [{"name": "Total", "id": "Total"}]

        table_data = table_df.to_dict("records")

        # Build conditional styling for matching/non-matching cells
        style_conditions = [
            # Final diagnosis column (yellow)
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
            # Total column styling (blue background)
            {
                "if": {"column_id": "Total"},
                "backgroundColor": TOTAL_BLUE,
                "fontWeight": "800",
                "textAlign": "center",
            },
            # Total row across ALL columns
            {
                "if": {"filter_query": '{Final Diagnosis ↓} = "Total"'},
                "backgroundColor": TOTAL_BLUE,
                "fontWeight": "800",
            },
        ]

        # Add conditional styling for each diagnosis/column pair (only for labelled columns)
        for row_idx, row_data in enumerate(table_data):
            row_label = row_data.get("Final Diagnosis ↓")
            if row_label == "Total":
                continue

            for col in labelled_cols:
                # Green if labels match, red if different
                bg_color = CELL_CLICK_GREEN if row_label == col else CELL_CLICK_RED
                border_color = "green" if row_label == col else "red"

                style_conditions.append({
                    "if": {
                        "row_index": row_idx,
                        "column_id": col,
                        "state": "active"
                    },
                    "backgroundColor": bg_color,
                    "border": f"2px solid {border_color}",
                })

                # Total cells should not change to gren or CELL_CLICK_RED, highlight blue for them. LEave identical??
                style_conditions += [
                    {
                        "if": {"state": "active", "column_id": "Total"},
                        "backgroundColor": HIGHLIGHT_BLUE,
                        "border": "none",
                    },
                    # If user clicks anything in the Total row, keep it blue
                    {
                        "if": {"state": "active", "filter_query": '{Final Diagnosis ↓} = "Total"'},
                        "backgroundColor": HIGHLIGHT_BLUE,
                        "border": "none",
                    },
                ]


        return (
            all_columns,
            table_data,
            None,
            style_conditions,
            f"Loaded file: {file.name}",
            "cm-wrapper visible",
            cellmap,
            table_data,
            labelled_cols,
        )

    # ------------------------------------------------------------
    # 2) Show modal when cell is clicked
    # ------------------------------------------------------------
    @app.callback(
        Output("cm-modal", "className"),
        Output("cm-modal-title", "children"),
        Output("cm-modal-body", "children"),
        Output("cm-backdrop", "className"),
        Input("cm-table", "active_cell"),
        State("cm-cellmap", "data"),
        State("cm-table-data", "data"),
        State("cm-labelled-cols", "data"),
        prevent_initial_call=True,
    )
    def show_cell_details(active, cellmap, table_data, labelled_cols):
        if not active or not cellmap or not table_data:
            return "cm-modal", "", "", "cm-backdrop"

        row = active.get("row")
        col_id = active.get("column_id")

        # Only drill down on labelled columns (never Final Diagnosis, never Total)
        if col_id == "Final Diagnosis ↓" or col_id == "Total" or (labelled_cols and col_id not in labelled_cols):
            return "cm-modal", "", "", "cm-backdrop"

        if row is None or row >= len(table_data):
            return "cm-modal", "", "", "cm-backdrop"

        row_label = table_data[row].get("Final Diagnosis ↓")

        # Don't show for Total row
        if row_label == "Total":
            return "cm-modal", "", "", "cm-backdrop"

        key = f"{row_label}|||{col_id}"
        case_ids = cellmap.get(key, [])

        if not case_ids:
            body = html.Div("No cases found")
        else:
            case_list = html.Ul(
                [html.Li(case_id, className="cm-case-item") for case_id in case_ids],
                className="cm-case-list"
            )
            body = html.Div([
                html.P(f"Cases: {len(case_ids)}", className="cm-case-count"),
                html.P("CaseID(s):", className="cm-case-label"),
                case_list
            ])

        # Decide title class: match or mismatch
        title_class = "cm-title-match" if row_label == col_id else "cm-title-mismatch"

        title = html.Span(f"{row_label} × {col_id}", className=title_class)

        return "cm-modal visible", title, body, "cm-backdrop visible"

    # ------------------------------------------------------------
    # 3) Close modal
    # ------------------------------------------------------------
    @app.callback(
        Output("cm-modal", "className", allow_duplicate=True),
        Output("cm-backdrop", "className", allow_duplicate=True),
        Input("cm-close", "n_clicks"),
        Input("cm-backdrop", "n_clicks"),
        prevent_initial_call=True,
    )
    def close_modal(close_clicks, backdrop_clicks):
        return "cm-modal", "cm-backdrop"
