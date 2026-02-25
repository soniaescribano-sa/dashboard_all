# This tab is the data completion
# It allows to select one or multiple organisations and see for what % of the lesions we have FDS or histology data

import pandas as pd
from dash import html, dcc, Input, Output, State, no_update
import plotly.express as px
import plotly.graph_objects as go

import configparser
import mysql.connector

COMPLETION_TAB_VALUE = "data_completion_tab"

# ------------------ CONFIG ------------------
SAVANA_INI = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"
SAVANA_SCHEMA = "elephant"
LESIONS_TABLE = "lesions"
FDS_OUTCOMES_TABLE = "fds_outcomes"
HISTO_TABLE = "histology_reports"


def _id(name: str) -> str:
    return f"{COMPLETION_TAB_VALUE}--{name}"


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


def q(identifier: str) -> str:
    return ".".join(f"`{part.replace('`', '``')}`" for part in identifier.split("."))


def load_data() -> pd.DataFrame:
    sql = f"""
    SELECT
      l.organisation,
      DATE_FORMAT(l.dateCreated, '%Y-%m-01') AS month,
      COUNT(*) AS lesions_total,
      COUNT(DISTINCT CASE WHEN fds.ov2_case_id IS NOT NULL THEN l.caseId END) AS lesions_with_fds,
      COUNT(DISTINCT CASE WHEN histo.ov2_case_id IS NOT NULL THEN l.caseId END) AS lesions_with_histo
    FROM {q(SAVANA_SCHEMA)}.{q(LESIONS_TABLE)} AS l
    LEFT JOIN {q(SAVANA_SCHEMA)}.{q(FDS_OUTCOMES_TABLE)} AS fds
      ON fds.ov2_case_id = l.caseId
    LEFT JOIN {q(SAVANA_SCHEMA)}.{q(HISTO_TABLE)} AS histo
      ON histo.ov2_case_id = l.caseId
    WHERE l.organisation IS NOT NULL AND TRIM(l.organisation) <> ''
    GROUP BY
      l.organisation,
      DATE_FORMAT(l.dateCreated, '%Y-%m-01')
    ORDER BY
      l.organisation,
      month;
    """

    creds = load_ini(SAVANA_INI)
    conn = None
    cur = None
    try:
        conn = mysql.connector.connect(**creds)
        cur = conn.cursor(dictionary=True)
        cur.execute(sql)
        rows = cur.fetchall()
        df = pd.DataFrame(rows)
    finally:
        if cur is not None:
            cur.close()
        if conn is not None and conn.is_connected():
            conn.close()

    if df.empty:
        return pd.DataFrame(
            columns=[
                "organisation",
                "month",
                "lesions_total",
                "lesions_with_fds",
                "lesions_with_histo",
                "month_dt",
                "month_label",
            ]
        )

    df["organisation"] = df["organisation"].astype(str).str.strip()
    df["month_dt"] = pd.to_datetime(df["month"], errors="coerce")
    df["month_label"] = df["month_dt"].dt.strftime("%m/%Y")
    return df

df_data = load_data()

# ---- Fixed colors by facility ----
ALL_ORGS = sorted(df_data["organisation"].dropna().astype(str).str.strip().unique())
PALETTE = (
    px.colors.qualitative.Plotly
    + px.colors.qualitative.D3
    + px.colors.qualitative.G10
    + px.colors.qualitative.T10
)
COLOR_MAP = {org: PALETTE[i % len(PALETTE)] for i, org in enumerate(ALL_ORGS)}


def layout():
    # Top-bar cards
    card_style = {
        "padding": "10px 12px",
        "border": "1px solid #eee",
        "borderRadius": "10px",
        "background": "white",
        "height": "70px",
        "display": "flex",
        "flexDirection": "column",
        "justifyContent": "space-between",
    }

    return html.Div(
        [
            # Top bar: Filters toggle + date control + metric checkboxes + custom legend
            html.Div(
                [
                    html.Div(
                        [
                            html.Div("Organisation", style={"fontWeight": "600", "fontSize": "13px"}),
                            html.Button(
                                "☰ Select Org(s)",
                                id=_id("toggle-filters-btn"),
                                n_clicks=0,
                                style={
                                    "padding": "8px 12px",
                                    "borderRadius": "14px",
                                    "border": "1px solid #ddd",
                                    "background": "white",
                                    "cursor": "pointer",
                                },
                            ),
                        ],
                        style={**card_style, "minWidth": "180px"},
                    ),
                    html.Div(
                        [
                            html.Div("Date range", style={"fontWeight": "600", "fontSize": "13px"}),
                            dcc.DatePickerRange(
                                id=_id("date-range"),
                                start_date_placeholder_text="Start date",
                                end_date_placeholder_text="End date",
                                display_format="DD/MM/YYYY",
                                minimum_nights=0,
                            ),
                        ],
                        style={**card_style, "minWidth": "320px"},
                    ),
                    html.Div(
                        [
                            html.Div("Data", style={"fontWeight": "600", "fontSize": "13px"}),
                            dcc.Checklist(
                                id=_id("metric-checklist"),
                                options=[
                                    {"label": "FDS", "value": "fds"},
                                    {"label": "Histology", "value": "histo"},
                                ],
                                value=["fds"],
                                inline=False,  # vertical
                                inputStyle={"marginRight": "6px"},
                                labelStyle={"display": "block", "marginBottom": "6px"},
                            ),
                        ],
                        style={**card_style, "minWidth": "180px"},
                    ),
                    # Custom legend container (so it's not on top of the graph)
                    html.Div(
                        [
                            html.Div("Legend", style={"fontWeight": "600", "fontSize": "13px"}),
                            html.Div(
                                id=_id("custom-legend"),
                                style={
                                    "overflowY": "auto",
                                    "border": "1px solid #eee",
                                    "borderRadius": "8px",
                                    "padding": "8px",
                                    "height": "58px",
                                    "minWidth": "360px",
                                    "background": "white",
                                    "fontSize": "12px",
                                },
                            ),
                        ],
                        style={**card_style, "flex": "1", "minWidth": "420px"},
                    ),
                ],
                style={"display": "flex", "alignItems": "stretch", "gap": "12px", "marginBottom": "12px"},
            ),

            html.Div(
                [
                    # Sidebar (ONLY organisation filter here)
                    html.Div(
                        [
                            html.Div(
                                "Organisations",
                                style={"fontWeight": "600", "marginBottom": "10px", "fontSize": "16px"},
                            ),
                            dcc.Checklist(
                                id=_id("organisation-checklist"),
                                options=[],
                                value=[],
                                inputStyle={"marginRight": "8px"},
                                labelStyle={"display": "block", "marginBottom": "6px"},
                                style={
                                    "maxHeight": "260px",
                                    "overflowY": "auto",
                                    "border": "1px solid #ddd",
                                    "padding": "10px",
                                    "borderRadius": "6px",
                                },
                            ),
                        ],
                        id=_id("filters-panel"),
                        style={
                            "width": "320px",
                            "minWidth": "320px",
                            "padding": "12px",
                            "border": "1px solid #eee",
                            "borderRadius": "10px",
                            "background": "white",
                            "height": "fit-content",
                        },
                    ),

                    # Plot area
                    html.Div(
                        [
                            dcc.Graph(
                                id=_id("percentage-line-chart"),
                                style={"height": "78vh"},
                                config={"displayModeBar": True},
                            )
                        ],
                        style={
                            "flex": "1",
                            "marginLeft": "12px",
                            "border": "1px solid #eee",
                            "borderRadius": "10px",
                            "background": "white",
                            "padding": "8px",
                        },
                    ),
                ],
                style={"display": "flex", "alignItems": "flex-start"},
            ),
        ],
        style={"maxWidth": "1400px", "margin": "0 auto", "padding": "12px", "background": "#fafafa"},
    )


def register_callbacks(app, df_data: pd.DataFrame):
    # --- toggle filters panel ---
    @app.callback(
        Output(_id("filters-panel"), "style"),
        Input(_id("toggle-filters-btn"), "n_clicks"),
        State(_id("filters-panel"), "style"),
        prevent_initial_call=True,
    )
    def toggle_filters(n_clicks, current_style):
        current_style = current_style or {}
        is_hidden = current_style.get("display") == "none"

        base = {
            "width": "320px",
            "minWidth": "320px",
            "padding": "12px",
            "border": "1px solid #eee",
            "borderRadius": "10px",
            "background": "white",
            "height": "fit-content",
        }
        return base if is_hidden else {**base, "display": "none"}

    # --- populate org checklist ---
    @app.callback(
        Output(_id("organisation-checklist"), "options"),
        Output(_id("organisation-checklist"), "value"),
        Input(_id("organisation-checklist"), "value"),
    )
    def update_org_checklist(current_selection):
        df_valid = df_data.dropna(subset=["organisation"])
        unique_orgs = sorted({str(o).strip() for o in df_valid["organisation"].unique() if str(o).strip() != ""})
        options = [{"label": o, "value": o} for o in unique_orgs]

        current_selection = current_selection or []
        filtered_selection = [o for o in current_selection if o in unique_orgs]

        if filtered_selection == current_selection:
            return options, no_update
        return options, filtered_selection

    # --- initialize date picker bounds/defaults ---
    @app.callback(
        Output(_id("date-range"), "min_date_allowed"),
        Output(_id("date-range"), "max_date_allowed"),
        Output(_id("date-range"), "start_date"),
        Output(_id("date-range"), "end_date"),
        Input(_id("organisation-checklist"), "options"),
    )
    def init_date_range(_):
        if df_data.empty or df_data["month_dt"].dropna().empty:
            return None, None, None, None
        min_dt = df_data["month_dt"].min()
        max_dt = df_data["month_dt"].max()
        return (min_dt.date(), max_dt.date(), min_dt.date(), max_dt.date())

    # --- keep at least one metric selected (fallback to FDS) ---
    @app.callback(
        Output(_id("metric-checklist"), "value"),
        Input(_id("metric-checklist"), "value"),
        prevent_initial_call=True,
    )
    def enforce_metric_selection(values):
        values = values or []
        return values if len(values) > 0 else ["fds"]

    def _style_figure(fig):
        fig.update_layout(
            plot_bgcolor="white",
            paper_bgcolor="white",
            showlegend=True,
            legend=dict(
                orientation="v",
                yanchor="top",
                y=0.99,
                xanchor="left",
                x=0.01,
                bgcolor="rgba(255, 255, 255, 0.9)",
                bordercolor="rgba(0, 0, 0, 0.2)",
                borderwidth=1,
                title_text=""  # Remove legend title
            )
        )
        fig.update_xaxes(
            showgrid=True,
            gridcolor="#e6e6e6",
            tickformat="%b %Y",
            dtick="M3",
            ticklabelmode="period",
        )
        fig.update_yaxes(
            showgrid=True,
            gridcolor="#e6e6e6",
            range=[0, 100],
            ticksuffix="%",
            tickformat=".1f",
        )
        return fig

    def _overall_pct_map(sub_df: pd.DataFrame, numerator_col: str) -> dict:
        per_org = (
            sub_df.groupby("organisation", as_index=False)[["lesions_total", numerator_col]]
            .sum()
            .rename(columns={numerator_col: "num"})
        )
        per_org["overall_pct"] = (per_org["num"] / per_org["lesions_total"]) * 100.0
        return dict(zip(per_org["organisation"], per_org["overall_pct"]))

    def _legend_item(label: str, color: str, dashed: bool = False):
        # small line sample + text
        line_style = {
            "display": "inline-block",
            "width": "26px",
            "height": "0px",
            "borderTop": f"3px {'dashed' if dashed else 'solid'} {color}",
            "marginRight": "8px",
            "transform": "translateY(-2px)",
        }
        return html.Div(
            [
                html.Span(style=line_style),
                html.Span(label),
            ],
            style={"whiteSpace": "nowrap", "marginRight": "14px", "marginBottom": "6px", "display": "inline-block"},
        )

    # --- plot + custom legend together ---
    @app.callback(
        Output(_id("percentage-line-chart"), "figure"),
        Output(_id("custom-legend"), "children"),
        Input(_id("organisation-checklist"), "value"),
        Input(_id("date-range"), "start_date"),
        Input(_id("date-range"), "end_date"),
        Input(_id("metric-checklist"), "value"),  # ['fds'], ['histo'], or both
    )
    def update_plot_and_legend(selected_orgs, start_date, end_date, metrics):
        selected_orgs = [str(o).strip() for o in (selected_orgs or []) if str(o).strip()]
        metrics = metrics or ["fds"]

        # Empty when no org selected
        if len(selected_orgs) == 0:
            fig = go.Figure()
            fig.update_layout(title="", xaxis_title="Month", yaxis_title="%")
            legend = html.Div("Select one or more organisations to see the legend.", style={"color": "#666"})
            return _style_figure(fig), legend

        sub = df_data[df_data["organisation"].isin(selected_orgs)].copy()
        if start_date:
            sub = sub[sub["month_dt"] >= pd.to_datetime(start_date)]
        if end_date:
            sub = sub[sub["month_dt"] <= pd.to_datetime(end_date)]

        if sub.empty:
            fig = go.Figure()
            fig.update_layout(title="No data for the selected filters", xaxis_title="Month", yaxis_title="%")
            legend = html.Div("No data in the selected date range.", style={"color": "#666"})
            return _style_figure(fig), legend

        sub = sub.sort_values("month_dt")

        # Build legend overall % maps (for labels)
        overall_fds = _overall_pct_map(sub, "lesions_with_fds")
        overall_histo = _overall_pct_map(sub, "lesions_with_histo")

        # Single metric - FDS (solid line)
        if metrics == ["fds"]:
            fig = go.Figure()

            for org in selected_orgs:
                org_data = sub[sub["organisation"] == org].sort_values("month_dt")
                org_data["pct"] = (org_data["lesions_with_fds"] / org_data["lesions_total"]) * 100.0

                pct = overall_fds.get(org, 0)
                legend_name = f"{org} — FDS ({pct:.1f}%)"

                fig.add_trace(go.Scatter(
                    x=org_data["month_dt"],
                    y=org_data["pct"],
                    mode='lines+markers',
                    name=legend_name,
                    line=dict(color=COLOR_MAP.get(org, "#333"), dash='solid'),
                    marker=dict(size=6),
                    customdata=list(zip(
                        org_data["organisation"],
                        org_data["lesions_total"],
                        org_data["lesions_with_fds"],
                        org_data["month_label"]
                    )),
                    hovertemplate=(
                        '<b>%{customdata[0]}</b><br>' +
                        'Month: %{customdata[3]}<br>' +
                        'Percentage: %{y:.1f}%<br>' +
                        'Lesions total: %{customdata[1]}<br>' +
                        'Lesions with FDS: %{customdata[2]}<br>' +
                        '<extra></extra>'
                    )
                ))

            fig.update_layout(
                title="% lesions with FDS vs month",
                xaxis_title="Month",
                yaxis_title="% lesions with FDS"
            )

            # Custom legend
            items = []
            for org in selected_orgs:
                pct = overall_fds.get(org)
                label = f"{org} — FDS ({pct:.1f}%)" if pct is not None and pd.notna(pct) else f"{org} — FDS"
                items.append(_legend_item(label, COLOR_MAP.get(org, "#333"), dashed=False))

            return _style_figure(fig), html.Div(items)

        # Single metric - Histology (dashed line)
        if metrics == ["histo"]:
            fig = go.Figure()

            for org in selected_orgs:
                org_data = sub[sub["organisation"] == org].sort_values("month_dt")
                org_data["pct"] = (org_data["lesions_with_histo"] / org_data["lesions_total"]) * 100.0

                pct = overall_histo.get(org, 0)
                legend_name = f"{org} — Histology ({pct:.1f}%)"

                fig.add_trace(go.Scatter(
                    x=org_data["month_dt"],
                    y=org_data["pct"],
                    mode='lines+markers',
                    name=legend_name,
                    line=dict(color=COLOR_MAP.get(org, "#333"), dash='dash'),
                    marker=dict(size=6),
                    customdata=list(zip(
                        org_data["organisation"],
                        org_data["lesions_total"],
                        org_data["lesions_with_histo"],
                        org_data["month_label"]
                    )),
                    hovertemplate=(
                        '<b>%{customdata[0]}</b><br>' +
                        'Month: %{customdata[3]}<br>' +
                        'Percentage: %{y:.1f}%<br>' +
                        'Lesions total: %{customdata[1]}<br>' +
                        'Lesions with Histology: %{customdata[2]}<br>' +
                        '<extra></extra>'
                    )
                ))

            fig.update_layout(
                title="% lesions with histology vs month",
                xaxis_title="Month",
                yaxis_title="% lesions with histology"
            )

            items = []
            for org in selected_orgs:
                pct = overall_histo.get(org)
                label = f"{org} — Histology ({pct:.1f}%)" if pct is not None and pd.notna(pct) else f"{org} — Histology"
                items.append(_legend_item(label, COLOR_MAP.get(org, "#333"), dashed=True))

            return _style_figure(fig), html.Div(items)

        # -----------------------------
        # Both metrics selected
        # -----------------------------
        fig = go.Figure()

        for org in selected_orgs:
            org_data = sub[sub["organisation"] == org].sort_values("month_dt")

            # FDS trace (solid)
            fds_pct = (org_data["lesions_with_fds"] / org_data["lesions_total"]) * 100.0
            pct_f = overall_fds.get(org, 0)
            legend_name_fds = f"{org} — FDS ({pct_f:.1f}%)"

            fig.add_trace(go.Scatter(
                x=org_data["month_dt"],
                y=fds_pct,
                mode='lines+markers',
                name=legend_name_fds,
                line=dict(color=COLOR_MAP.get(org, "#333"), dash='solid'),
                marker=dict(size=6),
                customdata=list(zip(
                    org_data["organisation"],
                    ["FDS"] * len(org_data),
                    org_data["lesions_total"],
                    org_data["lesions_with_fds"],
                    org_data["month_label"]
                )),
                hovertemplate=(
                    '<b>%{customdata[0]}</b><br>' +
                    'Metric: %{customdata[1]}<br>' +
                    'Month: %{customdata[4]}<br>' +
                    'Percentage: %{y:.1f}%<br>' +
                    'Lesions total: %{customdata[2]}<br>' +
                    'Lesions with data: %{customdata[3]}<br>' +
                    '<extra></extra>'
                )
            ))

            # Histology trace (dashed)
            histo_pct = (org_data["lesions_with_histo"] / org_data["lesions_total"]) * 100.0
            pct_h = overall_histo.get(org, 0)
            legend_name_histo = f"{org} — Histology ({pct_h:.1f}%)"

            fig.add_trace(go.Scatter(
                x=org_data["month_dt"],
                y=histo_pct,
                mode='lines+markers',
                name=legend_name_histo,
                line=dict(color=COLOR_MAP.get(org, "#333"), dash='dash'),
                marker=dict(size=6),
                customdata=list(zip(
                    org_data["organisation"],
                    ["Histology"] * len(org_data),
                    org_data["lesions_total"],
                    org_data["lesions_with_histo"],
                    org_data["month_label"]
                )),
                hovertemplate=(
                    '<b>%{customdata[0]}</b><br>' +
                    'Metric: %{customdata[1]}<br>' +
                    'Month: %{customdata[4]}<br>' +
                    'Percentage: %{y:.1f}%<br>' +
                    'Lesions total: %{customdata[2]}<br>' +
                    'Lesions with data: %{customdata[3]}<br>' +
                    '<extra></extra>'
                )
            ))

        fig.update_layout(
            title="% lesions with FDS or histology vs month",
            xaxis_title="Month",
            yaxis_title="% lesions with FDS or histology data"
        )

        # Custom legend: show two entries per org (FDS solid, Histology dashed)
        items = []
        for org in selected_orgs:
            c = COLOR_MAP.get(org, "#333")
            pct_f = overall_fds.get(org)
            pct_h = overall_histo.get(org)
            label_f = f"{org} — FDS ({pct_f:.1f}%)" if pct_f is not None and pd.notna(pct_f) else f"{org} — FDS"
            label_h = (
                f"{org} — Histology ({pct_h:.1f}%)"
                if pct_h is not None and pd.notna(pct_h)
                else f"{org} — Histology"
            )
            items.append(_legend_item(label_f, c, dashed=False))
            items.append(_legend_item(label_h, c, dashed=True))

        return _style_figure(fig), html.Div(items)
