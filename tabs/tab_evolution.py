import pandas as pd
from dash import html, dcc, Input, Output, no_update
import plotly.express as px
from configparser import ConfigParser
from sqlalchemy import create_engine

TAB_VALUE = "tab-1"

# ---------------------------------------------
# Define function to load data from Savana
# ---------------------------------------------
def load_data():
    config = ConfigParser()
    config.read("/Users/sonia.rodriguez/Documents/savana_credentials.ini")

    host = config["mysql"]["host"]
    port = config["mysql"]["port"]
    user = config["mysql"]["user"]
    password = config["mysql"]["password"]
    database = config["mysql"]["database"]

    engine_url = f"mysql+pymysql://{user}:{password}@{host}:{port}/{database}"
    engine = create_engine(engine_url)

    query = """
        SELECT
            suspDiagJacknet,
            dateAssessedDERM,
            organisation
        FROM lesions;
    """

    df = pd.read_sql(query, engine)
    df["dateAssessedDERM"] = pd.to_datetime(df["dateAssessedDERM"], errors="coerce")
    df["month_year"] = df["dateAssessedDERM"].dt.strftime("%m/%Y")
    return df

# Load once at import time
df_data = load_data()


def layout():
    return html.Div([
        html.Div([
            html.Label("Select Organisation:"),
            dcc.Dropdown(
                id="tab1-organisation-dropdown",
                clearable=True,
                placeholder="All organisations",
                style={"width": "50%", "height": "40px"}
            ),

            html.Br(),

            html.Label("Select Diagnosis:"),
            dcc.Dropdown(
                id="diagnosis-dropdown",
                clearable=False,
                style={"width": "50%", "height": "40px"}
            ),
            dcc.Graph(
                id="cases-line-chart",
                style={"width": "100%", "height": "100%"}
            )
        ], style={
            "display": "flex",
            "flexDirection": "column",
            "width": "100%",
            "margin": "0 auto"
        })
    ])


def register_callbacks(app):

    # Populate organisation dropdown
    @app.callback(
        Output("tab1-organisation-dropdown", "options"),
        Output("tab1-organisation-dropdown", "value"),
        Input("tab1-organisation-dropdown", "value"),
    )
    def update_org_dropdown(current_value):
        df_valid = df_data.dropna(subset=["organisation"])
        unique_orgs = sorted([str(o).strip() for o in df_valid["organisation"].unique() if str(o).strip() != ""])
        options = [{"label": o, "value": o} for o in unique_orgs]

        # keep selection if still valid
        if current_value in df_valid["organisation"].values:
            return options, no_update

        # default: All orgs (None)
        return options, None


    # Populate diagnosis dropdown (dependent on organisation filter)
    @app.callback(
        Output("diagnosis-dropdown", "options"),
        Output("diagnosis-dropdown", "value"),
        Input("tab1-organisation-dropdown", "value"),
        Input("diagnosis-dropdown", "value"),
    )
    def update_diagnosis_dropdown(selected_org, current_diag):
        df_valid = df_data.dropna(subset=["suspDiagJacknet"])

        if selected_org:
            df_valid = df_valid[df_valid["organisation"] == selected_org]

        unique_diags = [d for d in df_valid["suspDiagJacknet"].unique() if str(d).strip() != ""]
        options = [
            {"label": d[12:] if len(d) > 12 else d, "value": d}
            for d in unique_diags
        ]

        if current_diag in unique_diags:
            return options, no_update

        return options, unique_diags[0] if unique_diags else None


    # Update line chart (dependent on organisation + diagnosis)
    @app.callback(
        Output("cases-line-chart", "figure"),
        Input("tab1-organisation-dropdown", "value"),
        Input("diagnosis-dropdown", "value")
    )
    def update_cases_graph(selected_org, selected_diag):
        if selected_diag is None:
            return px.line(title="No diagnosis selected")

        sub = df_data[df_data["suspDiagJacknet"] == selected_diag]

        if selected_org:
            sub = sub[sub["organisation"] == selected_org]

        grouped = sub.groupby("month_year").size().reset_index(name="case_count")
        grouped["month_year_dt"] = pd.to_datetime(grouped["month_year"], format="%m/%Y", errors="coerce")
        grouped = grouped.sort_values("month_year_dt")

        total_cases = grouped["case_count"].sum()

        org_title = f" - {selected_org}" if selected_org else " - All organisations"

        fig = px.line(
            grouped,
            x="month_year",
            y="case_count",
            markers=True,
            title=(
                f"Number of {selected_diag[12:] if len(selected_diag) > 12 else selected_diag} cases vs time "
                f"({total_cases} total cases){org_title}"
            ),
            width=1400,
            height=550
        )
        fig.update_layout(xaxis_title="DERM Assessment Date", yaxis_title="Number of Cases")
        return fig
