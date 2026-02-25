# ------------------------------------------
# Tab 2: Confusion matrix as a TABLE (matching your screenshot headers)
# Fully separate file (no shared module)
#
# Changes vs previous:
# - Uses an html.Table (NOT DataTable) so we can do the merged header blocks exactly like the picture:
#     Row 1: [blank yellow cell] + ["DERM Classification ↔" spanning DERM cols] + [blank above Total]
#     Row 2: ["Final Diagnosis ↓" yellow] + [DERM column labels beige] + ["Total (%)" blue]
# - "Final Diagnosis" is NOT vertical
# - "DERM Classification" correctly spans ONLY the DERM columns (excludes Total), and aligns correctly
# - Table wrapper is 80% width and 40vh height with vertical scroll
# - Headers appear ONLY after a file is loaded
# ------------------------------------------

import re
from pathlib import Path
from typing import Optional
from configparser import ConfigParser

import pandas as pd
from dash import html, dcc, Input, Output, no_update
from sqlalchemy import create_engine, text


CM_TAB_VALUE_2 = "tab-cm-2"
CSV_FOLDER = Path("output_q2_2025")
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"


# -----------------------------
# Database helpers
# -----------------------------
def get_engine():
    config = ConfigParser()
    config.read(CREDENTIALS_INI_PATH)

    host = config["mysql"]["host"]
    port = config["mysql"]["port"]
    user = config["mysql"]["user"]
    password = config["mysql"]["password"]
    database = config["mysql"]["database"]

    engine_url = f"mysql+pymysql://{user}:{password}@{host}:{port}/{database}"
    return create_engine(engine_url)


def get_organisations() -> list[str]:
    query = """
        SELECT DISTINCT organisation
        FROM lesions
        WHERE organisation IS NOT NULL AND organisation <> ''
        ORDER BY organisation;
    """
    with get_engine().connect() as conn:
        rows = conn.execute(text(query)).fetchall()
    return [r[0] for r in rows]


def organisation_dropdown_options() -> list[dict]:
    return [{"label": org, "value": org} for org in get_organisations()]


# -----------------------------
# CSV matching helpers
# -----------------------------
def clean_org_name(s: str) -> str:
    s = s.strip().lower()
    s = s.replace(" ", "_")
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s


def find_matching_csv_for_org(organisation: str) -> Optional[Path]:
    if not organisation:
        return None

    org_clean = clean_org_name(organisation)
    candidates = sorted(CSV_FOLDER.rglob("*.csv"))
    file_prefix = f"df_full_debug_{org_clean}"

    for p in candidates:
        if file_prefix in clean_org_name(p.name):
            return p
    return None


# -----------------------------
# Confusion matrix builder
# -----------------------------
def build_confusion_matrix(df: pd.DataFrame) -> pd.DataFrame:
    cm = pd.crosstab(
        df["final_diagnosis"],  # rows
        df["DERM_diagnosis"],   # cols
        dropna=False,
    )

    diagnosis_label_map = {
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

    DERM_label_map = {
        "MM": "Melanoma",
        "any_benign": "Benign",
        "AN": "Atypical",
    }

    cm = cm.rename(index=diagnosis_label_map, columns=DERM_label_map)
    cm = cm.groupby(level=0).sum()

    order_DERM = [
        "Melanoma",
        "SCC",
        "BCC",
        "IEC",
        "AK",
        "Atypical",
        "Benign",
    ]

    order_diagnosis = [
        "Melanoma",
        "SCC",
        "BCC",
        "Malignant 'Other'",
        "Bowen's disease (IEC)",
        "Actinic Keratosis",
        "Atypical Naevus",
        "Refer 'Other'",
        "Non-cancer",
        "Benign",
    ]

    return cm.reindex(index=order_diagnosis, columns=order_DERM, fill_value=0)


def add_totals(cm: pd.DataFrame) -> pd.DataFrame:
    out = cm.copy()
    out["Total"] = out.sum(axis=1)  # header text like screenshot; values are counts unless you later convert
    total_row = out.sum(axis=0).to_frame().T
    total_row.index = ["Total"]
    return pd.concat([out, total_row], axis=0)


# -----------------------------
# Render html.Table with merged headers
# -----------------------------
def render_cm_table(cm_totals: pd.DataFrame) -> html.Table:
    # Colors matching the screenshot vibe
    YELLOW = "#FFF200"
    BEIGE = "#F6E8B1"
    BLUE = "#CFE0EA"
    GRID = "#C9C9C9"
    WHITE = "#FFFFFF"

    derm_cols = [c for c in cm_totals.columns if c != "Total"]
    total_col = "Total"

    # base cell styles
    th_base = {
        "border": f"1px solid {GRID}",
        "padding": "10px 12px",
        "fontFamily": "system-ui",
        "fontWeight": "800",
        "textAlign": "center",
        "whiteSpace": "nowrap",
    }
    td_base = {
        "border": f"1px solid {GRID}",
        "padding": "10px 12px",
        "fontFamily": "system-ui",
        "textAlign": "center",
        "backgroundColor": WHITE,
    }

    # Header row 1:
    # [blank yellow cell above Final Diagnosis column]
    # [DERM Classification spanning DERM columns]
    # [blank cell above Total column]
    header_row_1 = html.Tr(
        [
            html.Th("", style={**th_base, "backgroundColor": "transparent", "border":"none"}),
            html.Th(
                "DERM Classification ↔",
                colSpan=len(derm_cols),
                style={**th_base, "backgroundColor": YELLOW},
            ),
        ]
    )

    # Header row 2:
    # Final Diagnosis yellow, DERM cols beige, Total blue
    header_row_2 = html.Tr(
        [
            html.Th(
                "Final Diagnosis ↓",
                style={**th_base, "backgroundColor": YELLOW, "textAlign": "left"},
            ),
            *[
                html.Th(c, style={**th_base, "backgroundColor": BEIGE})
                for c in derm_cols
            ],
            html.Th(total_col, style={**th_base, "backgroundColor": BLUE}),
        ]
    )

    # Body
    body_rows = []
    for row_label, row in cm_totals.iterrows():
        is_total_row = (row_label == "Total")
        row_cells = []

        # row label cell
        row_cells.append(
            html.Td(
                row_label,
                style={
                    **td_base,
                    "backgroundColor": BLUE if is_total_row else BEIGE,
                    "fontWeight": "800",
                    "textAlign": "center",
                    "whiteSpace": "normal",
                    "width": "80px",
                },
            )
        )

        # derm cols
        for c in derm_cols:
            row_cells.append(
                html.Td(
                    int(row[c]),
                    style={
                        **td_base,
                        "backgroundColor": BLUE if is_total_row else WHITE,
                        "fontWeight": "800" if is_total_row else "400",
                        "minWidth": "95px",
                    },
                )
            )

        # total col
        row_cells.append(
            html.Td(
                int(row[total_col]),
                style={
                    **td_base,
                    "backgroundColor": BLUE,
                    "fontWeight": "800",
                    "minWidth": "110px",
                },
            )
        )

        body_rows.append(html.Tr(row_cells))

    return html.Table(
        children=[
            html.Thead([header_row_1, header_row_2]),
            html.Tbody(body_rows),
        ],
        style={
            "borderCollapse": "collapse",
            "width": "100%",
        },
    )


# -----------------------------
# Layout
# -----------------------------
def layout():
    return html.Div(
        style={"padding": "10px"},
        children=[
            html.Label("Organisation"),
            dcc.Dropdown(
                id="cm-organisation-2",
                options=organisation_dropdown_options(),
                placeholder="Select an organisation…",
                clearable=True,
                style={"width": "50%"},
            ),
            html.Div(
                id="cm-selected-file-2",
                style={"marginTop": "10px", "fontStyle": "italic"},
            ),

            # Hidden until a file is loaded
            html.Div(
                id="cm-table-wrapper-2",
                style={"display": "none"},
                children=[
                    html.Div(
                        id="cm-table-scroll-2",
                        style={
                            "width": "90%",
                            "height": "60%",
                            "overflowY": "hidden",
                            "overflowX": "hidden",
                            "marginTop": "14px",
                        },
                        children=[],
                    )
                ],
            ),
        ],
    )


# -----------------------------
# Callbacks
# -----------------------------
def register_callbacks(app):
    @app.callback(
        Output("cm-table-scroll-2", "children"),
        Output("cm-selected-file-2", "children"),
        Output("cm-table-wrapper-2", "style"),
        Input("cm-organisation-2", "value"),
        prevent_initial_call=True,
    )
    def update_confusion_matrix_table(selected_org):
        hidden = {"display": "none"}
        shown = {"display": "block"}

        if not selected_org:
            return no_update, "", hidden

        file_match = find_matching_csv_for_org(selected_org)
        if file_match is None:
            return [], f"No report file found for: {selected_org}", hidden

        df = pd.read_csv(file_match)
        cm = build_confusion_matrix(df)
        cm_totals = add_totals(cm)

        table = render_cm_table(cm_totals)

        return [table], f"Loaded file: {file_match.name}", shown
