# ------------------------------------------
# This tab creates the confusion matrix on the dashboard
# ------------------------------------------

import re
from pathlib import Path
import pandas as pd
from dash import html, dcc, Input, Output, no_update
import plotly.express as px
import plotly.graph_objects as go
from configparser import ConfigParser
from sqlalchemy import create_engine, text
from typing import Optional


CM_TAB_VALUE = "tab-cm"

# Folder where the CSVs are placed - temporary
CSV_FOLDER = Path("output_q2_2025")

# Section to query Savana and extract organisation
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"
def get_engine() -> "create_engine":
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

    engine = get_engine()

    with engine.connect() as conn:
        rows = conn.execute(text(query)).fetchall()

    return [r[0] for r in rows]

# Build dropdown from the organisation list
def organisation_dropdown_options() -> list[dict]:
    orgs = get_organisations()
    return [{"label": org, "value": org} for org in orgs]

# Convert organisation name to a filename-friendly slug? lower case and underscores
def clean_org_name(s: str) -> str:
    s = s.strip().lower()
    s = s.replace(" ", "_")
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s

# Find a csv file in the desired folder that contains:  'df_full_debug_' + organisation name. For 'Liverpool University Hospitals NHS Foundation Trust': df_full_debug_Liverpool_University_Hospitals_NHS_Foundation_Trust_2024_02_29_to_2025_03_29.csv
def find_matching_csv_for_org(organisation: str) -> Optional[Path]:
    if not organisation:
        return None

    org_clean = clean_org_name(organisation)
    candidates = sorted(CSV_FOLDER.rglob("*.csv"))
    file_prefix = f"df_full_debug_{org_clean}"

    for p in candidates:
        fname_slug = clean_org_name(p.name)
        if file_prefix in fname_slug:
            return p

    return None


# ------------------------------------------
# Layout
# ------------------------------------------
def layout():
    return html.Div(
        style={"padding": "10px"},
        children=[
            html.Label("Organisation"),
            dcc.Dropdown(
                id="cm-organisation",
                options=organisation_dropdown_options(),
                placeholder="Select an organisation…",
                clearable=True,
                style={"width": "50%"}
            ),

            # Show which file is loaded
            html.Div(
                id="cm-selected-file",
                style={"marginTop": "10px", "fontStyle": "italic"},
            ),

            dcc.Graph(
                id="cm-graph",
                style={"marginTop": "1px"},
            ),
        ],
    )


# ------------------------------------------
# Build confusion matrix: same diagnosis order and properties than on reports
# ------------------------------------------
def build_confusion_matrix(df: pd.DataFrame) -> pd.DataFrame:
    cm = pd.crosstab(
        df["final_diagnosis"], # y-axis
        df["DERM_diagnosis"], # x-axis
        dropna=False,
    )

    # Apply labels on diagnosis to match reports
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

    # Apply labels on DERM outcome to match reports
    DERM_label_map = {
        "MM": "Melanoma",
        "any_benign": "Benign",
        "AN": "Atypical",
    }

    cm = cm.rename(index=diagnosis_label_map, columns=DERM_label_map)
    cm = cm.groupby(level=0).sum()

    # Define order of elements of the matrix for DEMR and for diagnosis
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

    cm = cm.reindex(
        index=order_diagnosis,
        columns=order_DERM,
        fill_value=0,
    )

    return cm


# Convert matrix to Plotly figure and add totals
# ------------------------------------------
def matrix_to_figure(cm: pd.DataFrame) -> go.Figure:
    col_totals = cm.sum(axis=0)
    row_totals = cm.sum(axis=1)
    cases_total = int(row_totals.sum())

    fig = px.imshow(
        cm.values,
        x=cm.columns.astype(str),
        y=cm.index.astype(str),
        text_auto=True,
        aspect="auto",
        labels={
            "x": "DERM_diagnosis",
            "y": "final_diagnosis",
            "color": "Cases",
        },
    )

    # Add totals for rows
    for i, total in enumerate(row_totals):
        fig.add_annotation(
            x=len(cm.columns),
            y=i,
            text=f"<b>{int(total)}</b>",
            showarrow=False,
            xanchor="left",
            yanchor="middle",
        )

    # Add total for columns
    for j, total in enumerate(col_totals):
        fig.add_annotation(
            x=j,
            y=len(cm.index),
            text=f"<b>{int(total)}</b>",
            showarrow=False,
            xanchor="center",
            yanchor="top",
        )

    fig.add_annotation(
        x=len(cm.columns),
        y=len(cm.index),
        text=f"<b>{cases_total}</b>",
        showarrow=False,
        xanchor="left",
        yanchor="top",
    )

    fig.add_annotation(
        x=len(cm.columns),
        y=-1,
        text="<b>Total</b>",
        showarrow=False,
        xanchor="left",
    )

    fig.add_annotation(
        x=-1,
        y=len(cm.index)-1,
        text="<b>Total</b>",
        showarrow=False,
        yanchor="top",
    )

    fig.update_xaxes(range=[-0.5, len(cm.columns) + 0.5])
    fig.update_yaxes(range=[len(cm.index) + 1.5, -0.5])


    return fig


# ------------------------------------------
# Callbacks
# ------------------------------------------
def register_callbacks(app):
    @app.callback(
        Output("cm-graph", "figure"),
        Output("cm-selected-file", "children"),
        Input("cm-organisation", "value"),
        prevent_initial_call=True,
    )
    def update_confusion_matrix(selected_org):
        if not selected_org:
            return no_update, ""

        file_match = find_matching_csv_for_org(selected_org)

        if file_match is None:
            return no_update, f"No report file found for: {selected_org}"

        df = pd.read_csv(file_match)
        cm = build_confusion_matrix(df)
        fig = matrix_to_figure(cm)

        return fig, f"Loaded file: {file_match.name}"
