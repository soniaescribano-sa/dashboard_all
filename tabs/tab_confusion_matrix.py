# CONFUSION MATRIX TAB
# DataTable + date filtering
# ------------------------------------------

import re
from pathlib import Path
from typing import Optional, Dict, List
from configparser import ConfigParser

import pandas as pd
from dash import html, dcc, Input, Output, State, no_update, dash_table
from sqlalchemy import create_engine, text


CM_TAB_VALUE = "CM_tab"

# --- Define paths to folder we are reading CSVs from + credentials ---
CSV_FOLDER = Path("output_q4_2025")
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
    "Ashford and St Peter's Hospitals NHS Foundati",
    "University Hospitals Bristol and Weston NHS F",
    "SA Tech Test Org",
    "SA Test - PDS",
    "SA Test - UHB PAS"
}

# ------ Create a dropdown with the organisations ------
def organisation_dropdown() -> list[dict]:
    return [
        {"label": o, "value": o}
        for o in get_organisations()
        if o not in EXCLUDED_ORGANISATIONS
    ]


# ------ Functions for CSV files: clean org + match to file ------
def format_org_name(s: str) -> str:
    s = s.lower().replace(" ", "_")  # Savana has spaces, csvs have _
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s

def find_csv_file(org: str) -> Optional[Path]:
    org_formatted = format_org_name(org)

    # df_full_debug_<org>_<4digits>...
    pat = re.compile(rf"^df_full_debug_{re.escape(org_formatted)}_\d{{4}}")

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

DERM_LABEL_ORDER = ["Melanoma", "SCC", "BCC", "IEC", "AK", "Atypical", "Benign"]
DIAGM_LABEL_ORDER = [
    "Melanoma", "SCC", "BCC", "Malignant 'Other'", "Bowen's disease (IEC)",
    "Actinic Keratosis", "Atypical Naevus", "Refer 'Other'", "Non-cancer", "Benign"
]


# ------ Confusion matrix: build matrix, add totals ------
def build_confusion_matrix(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ground_truth"] = df["final_diagnosis"].map(DIAGNOSIS_LABEL_MAP).fillna(df["final_diagnosis"])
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

# Build map for each ground_truth, derm_result -> list of {caseId, lesionIndex}
def build_cell_case_map(df: pd.DataFrame) -> Dict[str, List[dict]]:
    case_col = "caseId"
    lesion_col = "lesionIndex"
    if case_col not in df.columns or lesion_col not in df.columns:
        return {}

    df = df.copy()
    df["ground_truth"] = df["final_diagnosis"].map(DIAGNOSIS_LABEL_MAP).fillna(df["final_diagnosis"])
    df["derm_result"] = df["DERM_diagnosis"].map(DERM_LABEL_MAP).fillna(df["DERM_diagnosis"])

    out: Dict[str, List[dict]] = {}
    for (r, c), g in df.groupby(["ground_truth", "derm_result"]):
        # store structured pairs for later filtering/joining
        out[f"{r}|||{c}"] = (
            g[[case_col, lesion_col]]
            .astype({case_col: str})
            .to_dict("records")
        )
    return out


# Define a label map for later colouring of cells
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


# ------ Dashboard layout ------
def layout():
    return html.Div(
        className="cm-container",
        children=[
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
                        start_date=None,  # None, "2024-04-18",
                        end_date=None,    # "2025-10-22"
                        display_format="DD/MM/YY",
                        className="cm-date-picker",
                    ),
                ],
            ),

            html.Div(id="cm-file", className="cm-file-info"),
            dcc.Store(id="cm-cellmap"),
            dcc.Store(id="cm-table-data"),
            dcc.Store(id="cm-labelled-cols"),

            dcc.Store(id="cm-df-store"),              # NEW: filtered CSV rows as records
            dcc.Store(id="cm-modal-export-data"),     # selected (caseId, lesionIndex) pairs
            dcc.Download(id="cm-download-csv"),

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

            # Modal (fixed structure: Cases row always exists)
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
                    html.Div(
                        id="cm-modal-body",
                        className="cm-modal-body",
                        children=[
                            # Cases row with button next to it
                            html.Div(
                                className="cm-cases-row",
                                style={"display": "flex", "alignItems": "center", "gap": "12px"},
                                children=[
                                    html.P("Cases: 0", id="cm-cases-count", className="cm-case-count", style={"margin": 0}),
                                    html.Button(
                                        "Download CSV",
                                        id="cm-download-btn",
                                        className="cm-download-btn",
                                        style={"display": "none"},  # shown only when N>0
                                    ),
                                ],
                            ),
                            html.P("Lesion(s):", id="cm-case-label", className="cm-case-label"),
                            html.Div(id="cm-case-list-container", className="cm-case-scroll"),
                        ],
                    ),
                ],
            ),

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
        Output("cm-df-store", "data"),  # NEW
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
                no_update, no_update, no_update,
                []  # cm-df-store
            )

        file = find_csv_file(org)
        if not file:
            return (
                [], [], None, [],
                f"No file found for {org}", "cm-wrapper",
                {}, [], [],
                []  # cm-df-store
            )

        df = pd.read_csv(file, low_memory=False)

        if "dateCreated" in df.columns:
            df["dateCreated"] = pd.to_datetime(df["dateCreated"], errors="coerce")

        if start_date:
            df = df[df["dateCreated"].dt.date >= pd.to_datetime(start_date).date()]
        if end_date:
            df = df[df["dateCreated"].dt.date <= pd.to_datetime(end_date).date()]

        cm = build_confusion_matrix(df)
        cm_totals = add_totals(cm)
        cellmap = build_cell_case_map(df)

        table_df = cm_totals.reset_index().rename(columns={"index": "Final Diagnosis ↓"})
        labelled_cols = list(cm.columns)  # excludes Total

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

        df_store = df.to_dict("records")  # NEW: filtered CSV rows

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
            df_store,
        )

    # ------------------------------------------------------------
    # 2) Show modal when cell is clicked
    #    (button is next to "Cases: N" and only shows when N>0)
    # ------------------------------------------------------------
    @app.callback(
        Output("cm-modal", "className"),
        Output("cm-modal-title", "children"),
        Output("cm-backdrop", "className"),
        Output("cm-cases-count", "children"),
        Output("cm-download-btn", "style"),
        Output("cm-case-list-container", "children"),
        Output("cm-modal-export-data", "data"),  # will store [{caseId, lesionIndex}, ...]
        Input("cm-table", "active_cell"),
        State("cm-cellmap", "data"),
        State("cm-table-data", "data"),
        State("cm-labelled-cols", "data"),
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
        pairs = cellmap.get(key, [])  # list of dicts: {"caseId": "...", "lesionIndex": ...}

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
            pairs,  # store pairs for export
        )

    # ------------------------------------------------------------
    # 2b) CSV download from modal: FULL ROWS from the original CSV
    # ------------------------------------------------------------
    @app.callback(
        Output("cm-download-csv", "data"),
        Input("cm-download-btn", "n_clicks"),
        State("cm-modal-export-data", "data"),  # [{caseId, lesionIndex}, ...]
        State("cm-df-store", "data"),           # filtered csv rows (records)
        prevent_initial_call=True,
    )
    def download_modal_csv(n_clicks, selected_pairs, df_store):
        if not selected_pairs or not df_store:
            return no_update

        df = pd.DataFrame(df_store)
        sel = pd.DataFrame(selected_pairs)

        # Ensure required cols exist
        if "caseId" not in df.columns or "lesionIndex" not in df.columns:
            return no_update

        # Normalize types for stable matching
        df["caseId"] = df["caseId"].astype(str)
        df["lesionIndex"] = pd.to_numeric(df["lesionIndex"], errors="coerce")

        sel["caseId"] = sel["caseId"].astype(str)
        sel["lesionIndex"] = pd.to_numeric(sel["lesionIndex"], errors="coerce")

        # Inner join keeps only requested rows, preserves all original columns
        out = df.merge(sel, on=["caseId", "lesionIndex"], how="inner")

        return dcc.send_data_frame(out.to_csv, "cm_cell_cases_full_rows.csv", index=False)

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
