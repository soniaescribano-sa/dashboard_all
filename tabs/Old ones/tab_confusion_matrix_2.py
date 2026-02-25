# ------------------------------------------
# Tab 2: Confusion Matrix (DataTable + date filtering + drill-down)
# ------------------------------------------

import re
from pathlib import Path
from typing import Optional, Dict, List
from configparser import ConfigParser

import pandas as pd
from dash import (
    html, dcc, Input, Output, State,
    no_update, dash_table
)
from sqlalchemy import create_engine, text


CM_TAB_VALUE = "tab-cm-2"

CSV_FOLDER = Path("output_q2_2025")
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"

# ============================================================================
# Colors / styling constants (only for DataTable conditional styling)
# ============================================================================
DERM_YELLOW = "#FFF200"
DERM_HEADER_BG = "#F6E8B1"
TOTAL_BG = "#CFE0EA"
GRID_BORDER = "#C9C9C9"
FINAL_DIAG_COL_WIDTH = "220px"

# Cell selection colors
CELL_GREEN_BG = "rgba(144, 238, 144, 0.3)"
CELL_RED_BG = "rgba(255, 99, 71, 0.3)"


# ============================================================================
# Database helpers
# ============================================================================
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


def organisation_dropdown_options() -> list[dict]:
    return [{"label": o, "value": o} for o in get_organisations()]


# ============================================================================
# CSV helpers
# ============================================================================
def clean_org_name(s: str) -> str:
    s = s.lower().replace(" ", "_")
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s


def find_matching_csv_for_org(org: str) -> Optional[Path]:
    slug = clean_org_name(org)
    for p in CSV_FOLDER.rglob("*.csv"):
        if f"df_full_debug_{slug}" in clean_org_name(p.name):
            return p
    return None


# ============================================================================
# Confusion matrix logic
# ============================================================================
DIAG_MAP = {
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

DERM_MAP = {
    "MM": "Melanoma",
    "any_benign": "Benign",
    "AN": "Atypical",
}

ORDER_DERM = ["Melanoma", "SCC", "BCC", "IEC", "AK", "Atypical", "Benign"]
ORDER_DIAG = [
    "Melanoma", "SCC", "BCC", "Malignant 'Other'",
    "Bowen's disease (IEC)", "Actinic Keratosis",
    "Atypical Naevus", "Refer 'Other'", "Non-cancer", "Benign",
]


def build_confusion_matrix(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["final_label"] = df["final_diagnosis"].map(DIAG_MAP).fillna(df["final_diagnosis"])
    df["derm_label"] = df["DERM_diagnosis"].map(DERM_MAP).fillna(df["DERM_diagnosis"])

    cm = pd.crosstab(df["final_label"], df["derm_label"])
    cm = cm.reindex(index=ORDER_DIAG, columns=ORDER_DERM, fill_value=0)
    return cm


def add_totals(cm: pd.DataFrame) -> pd.DataFrame:
    """Add Total column and row to confusion matrix"""
    cm = cm.copy()
    cm["Total"] = cm.sum(axis=1)
    total_row = cm.sum(axis=0).to_frame().T
    total_row.index = ["Total"]
    return pd.concat([cm, total_row])


def build_cell_case_map(df: pd.DataFrame) -> Dict[str, List[str]]:
    """Build a map of (final_label, derm_label) -> list of caseIds"""
    case_col = "caseId"
    if case_col not in df.columns:
        return {}

    df = df.copy()
    df["final_label"] = df["final_diagnosis"].map(DIAG_MAP).fillna(df["final_diagnosis"])
    df["derm_label"] = df["DERM_diagnosis"].map(DERM_MAP).fillna(df["DERM_diagnosis"])

    out: Dict[str, List[str]] = {}
    for (r, c), g in df.groupby(["final_label", "derm_label"]):
        out[f"{r}|||{c}"] = g[case_col].astype(str).tolist()

    return out


# ============================================================================
# Layout
# ============================================================================
def layout():
    return html.Div(
        className="cm2-container",
        children=[
            html.Label("Organisation"),
            dcc.Dropdown(
                id="cm2-org",
                options=organisation_dropdown_options(),
                placeholder="Select an organisation…",
                className="cm2-org-dropdown",
            ),

            html.Div(
                className="cm2-date-container",
                children=[
                    html.Label("Date range"),
                    dcc.DatePickerRange(
                        id="cm2-dates",
                        start_date=None,
                        end_date=None,
                        display_format="YYYY-MM-DD",
                    ),
                ]
            ),

            html.Div(id="cm2-file", className="cm2-file-info"),

            dcc.Store(id="cm2-cellmap"),
            dcc.Store(id="cm2-table-data"),
            dcc.Store(id="cm2-labelled-cols"),

            html.Div(
                id="cm2-wrapper",
                className="cm2-wrapper",
                children=[
                    html.Div("DERM Classification ↔", className="cm2-derm-banner"),

                    html.Div(
                        className="cm2-table-grid",
                        children=[
                            # Main table (Final Diagnosis + labelled columns only)
                            html.Div(
                                className="cm2-main-table",
                                children=[
                                    dash_table.DataTable(
                                        id="cm2-table",
                                        page_size=50,
                                        cell_selectable=True,
                                        active_cell=None,
                                        style_table={
                                            "overflowY": "hidden",
                                            "border": "none",
                                        },
                                        style_header={
                                            "backgroundColor": DERM_HEADER_BG,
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
                                                "backgroundColor": DERM_YELLOW,
                                                "fontWeight": "800",
                                                "textAlign": "center",
                                            },
                                        ],
                                    )
                                ]
                            ),

                            # Separate Total column table
                            dash_table.DataTable(
                                id="cm2-total-col",
                                page_size=50,
                                cell_selectable=False,
                                active_cell=None,
                                style_table={
                                    "overflowY": "hidden",
                                    "border": "none",
                                },
                                style_header={
                                    "backgroundColor": TOTAL_BG,
                                    "fontWeight": "800",
                                    "textAlign": "center",
                                    "fontFamily": "system-ui",
                                    "whiteSpace": "nowrap",
                                    "padding": "10px 12px",
                                    "minWidth": "110px",
                                },
                                style_cell={
                                    "textAlign": "center",
                                    "padding": "10px 12px",
                                    "fontFamily": "system-ui",
                                    "backgroundColor": TOTAL_BG,
                                    "fontWeight": "800",
                                    "minWidth": "110px",
                                },
                                columns=[{"name": "Total", "id": "Total"}],
                                data=[],
                            ),
                        ],
                    ),
                ],
            ),

            # Modal
            html.Div(
                id="cm2-modal",
                className="cm2-modal",
                children=[
                    html.Div(
                        className="cm2-modal-header",
                        children=[
                            html.H4(id="cm2-modal-title", className="cm2-modal-title"),
                            html.Button("✕", id="cm2-close", className="cm2-modal-close"),
                        ],
                    ),
                    html.Div(id="cm2-modal-body", className="cm2-modal-body"),
                ],
            ),

            # Backdrop
            html.Div(id="cm2-backdrop", className="cm2-backdrop", n_clicks=0),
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
        Output("cm2-table", "columns"),
        Output("cm2-table", "data"),
        Output("cm2-table", "active_cell"),
        Output("cm2-table", "style_data_conditional"),
        Output("cm2-total-col", "data"),
        Output("cm2-file", "children"),
        Output("cm2-wrapper", "className"),
        Output("cm2-cellmap", "data"),
        Output("cm2-table-data", "data"),
        Output("cm2-labelled-cols", "data"),
        Input("cm2-org", "value"),
        Input("cm2-dates", "start_date"),
        Input("cm2-dates", "end_date"),
        prevent_initial_call=True,
    )
    def update_matrix(org, start_date, end_date):
        if not org:
            return (
                no_update, no_update, None, no_update,
                no_update,
                "", "cm2-wrapper",
                no_update, no_update, no_update
            )

        file = find_matching_csv_for_org(org)
        if not file:
            return (
                [], [], None, [],
                [],
                f"No file found for {org}", "cm2-wrapper",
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

        # Prepare DataTable data
        table_df = cm_totals.reset_index().rename(columns={"index": "Final Diagnosis ↓"})

        labelled_cols = list(cm.columns)  # ONLY labelled columns (excludes "Total")

        # Main table columns: Final Diagnosis + labelled columns only
        main_columns = [{"name": "Final Diagnosis ↓", "id": "Final Diagnosis ↓"}] + [
            {"name": c, "id": c} for c in labelled_cols
        ]

        table_data = table_df.to_dict("records")

        # Total table is just the Total column, same row order (incl Total row)
        total_data = [{"Total": r.get("Total")} for r in table_data]

        # Build conditional styling for matching/non-matching cells
        style_conditions = [
            # Final diagnosis column (yellow)
            {
                "if": {"column_id": "Final Diagnosis ↓"},
                "backgroundColor": DERM_HEADER_BG,
                "fontWeight": "800",
                "textAlign": "center",
                "whiteSpace": "normal",
                "width": FINAL_DIAG_COL_WIDTH,
                "minWidth": FINAL_DIAG_COL_WIDTH,
                "maxWidth": FINAL_DIAG_COL_WIDTH,
            },
            # Total row across ALL columns in the main table
            {
                "if": {"filter_query": '{Final Diagnosis ↓} = "Total"'},
                "backgroundColor": TOTAL_BG,
                "fontWeight": "800",
            },
        ]

        # Add conditional styling for each diagnosis/column pair
        for row_idx, row_data in enumerate(table_data):
            row_label = row_data.get("Final Diagnosis ↓")
            if row_label == "Total":
                continue

            for col in labelled_cols:
                # Green if labels match, red if different
                bg_color = CELL_GREEN_BG if row_label == col else CELL_RED_BG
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

        return (
            main_columns,
            table_data,
            None,
            style_conditions,
            total_data,
            f"Loaded file: {file.name}",
            "cm2-wrapper visible",
            cellmap,
            table_data,
            labelled_cols,
        )

    # ------------------------------------------------------------
    # 2) Show modal when cell is clicked
    # ------------------------------------------------------------
    @app.callback(
        Output("cm2-modal", "className"),
        Output("cm2-modal-title", "children"),
        Output("cm2-modal-body", "children"),
        Output("cm2-backdrop", "className"),
        Input("cm2-table", "active_cell"),
        State("cm2-cellmap", "data"),
        State("cm2-table-data", "data"),
        State("cm2-labelled-cols", "data"),
        prevent_initial_call=True,
    )
    def show_cell_details(active, cellmap, table_data, labelled_cols):
        if not active or not cellmap or not table_data:
            return "cm2-modal", "", "", "cm2-backdrop"

        row = active.get("row")
        col_id = active.get("column_id")

        # Only drill down on labelled columns (never Final Diagnosis, never Total)
        if col_id == "Final Diagnosis ↓" or (labelled_cols and col_id not in labelled_cols):
            return "cm2-modal", "", "", "cm2-backdrop"

        if row is None or row >= len(table_data):
            return "cm2-modal", "", "", "cm2-backdrop"

        row_label = table_data[row].get("Final Diagnosis ↓")

        # Don't show for Total row
        if row_label == "Total":
            return "cm2-modal", "", "", "cm2-backdrop"

        key = f"{row_label}|||{col_id}"
        case_ids = cellmap.get(key, [])

        if not case_ids:
            body = html.Div("No cases found")
        else:
            case_list = html.Ul(
                [html.Li(case_id, className="cm2-case-item") for case_id in case_ids],
                className="cm2-case-list"
            )
            body = html.Div([
                html.P(f"Cases: {len(case_ids)}", className="cm2-case-count"),
                html.P("CaseID(s):", className="cm2-case-label"),
                case_list
            ])

        # Decide title class: match or mismatch
        title_class = "cm2-title-match" if row_label == col_id else "cm2-title-mismatch"

        title = html.Span(f"{row_label} × {col_id}", className=title_class)

        return "cm2-modal visible", title, body, "cm2-backdrop visible"

    # ------------------------------------------------------------
    # 3) Close modal
    # ------------------------------------------------------------
    @app.callback(
        Output("cm2-modal", "className", allow_duplicate=True),
        Output("cm2-backdrop", "className", allow_duplicate=True),
        Input("cm2-close", "n_clicks"),
        Input("cm2-backdrop", "n_clicks"),
        prevent_initial_call=True,
    )
    def close_modal(close_clicks, backdrop_clicks):
        return "cm2-modal", "cm2-backdrop"

## Key Changes:

# 1. **CSS Classes**: Replaced inline `style` dictionaries with `className` attributes
# 2. **Visibility Toggle**: Changed from style={"display": "block/none"} to CSS classes (visible class)
# 3. **Color Constants**: Kept only DataTable-specific colors in Python (since these need to be dynamically applied in style_data_conditional)
# 4. **Cleaner Python**: The Python code now focuses on logic and data, while presentation is in CSS

# ## File Structure:

# your_project/
# ├── assets/
# │   └── cm_tab2_styles.css
# ├── cm_tab2.py
# └── app.py (your main Dash app)
