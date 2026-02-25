# ======================================================================================================================
# This tab has the code to create a CM, with the possibility of filtering by date and facility
# When clicking the cells, a pop up appears with lesionId information + button to download this info in CSV format
# Data is extracted from an SQL db (currently local one)
# ======================================================================================================================

import re
import io
import base64
from typing import Optional, Dict, List
from configparser import ConfigParser
import pandas as pd
import matplotlib
matplotlib.use("Agg")  # non-interactive backend — safe for server use
import matplotlib.pyplot as plt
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
CREDENTIALS_INI_PATH = "/Users/sonia.rodriguez/Documents/local_credentials.ini"
LOCAL_DB_NAME = "db_local"
LOCAL_TABLE_NAME = "new_table"

config = ConfigParser()
config.read(CREDENTIALS_INI_PATH)

db_config = {
    "host": config["mysql"].get("host", "localhost"),
    "user": config["mysql"].get("user", ""),
    "password": config["mysql"].get("password", ""),
    "database": config["mysql"].get("database", LOCAL_DB_NAME),
    "port": config["mysql"].getint("port", 3306),
}

conn = mysql.connector.connect(**db_config)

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
    cur = conn.cursor()
    cur.execute(query)
    rows = cur.fetchall()
    cur.close()
    return [row[0] for row in rows]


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
        {"label": ALL_FACILITIES_LABEL, "value": ALL_FACILITIES_VALUE}
    ]
    opts += [
        {"label": o, "value": o}
        for o in get_organisations_local()
        if o not in EXCLUDED_ORGANISATIONS
    ]
    return opts


# =============================================================================
# Diagnosis mapping + ordering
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

    where_clauses.append("dermAssessmentStatus = %s")
    params.append("Assesed")

    where_clauses.append("caseStatus != %s")
    params.append("CASE_ABANDONED")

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
# Extract Q dates
# =============================================================================
CSV_PATH = "/Users/sonia.rodriguez/Documents/Clinical_dashboard/quarter_dates.csv"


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
        print(f"Could not read CSV: {e}")
        return []


def quarter_has_dates_for_org(csv_path: str, org: Optional[str], quarter: str) -> bool:
    """
    Returns True only if both _start and _end are present and non-null
    for this org + quarter combination in the CSV.
    """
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


def get_quarter_dates_for_org(csv_path: str, org: Optional[str], quarters: List[str]):
    """
    Returns (start_date, end_date) as "YYYY-MM-DD" strings for the given org + quarters.
    When org is ALL_FACILITIES_VALUE or None, uses the first data row as a global default
    (assumes quarter dates are the same across facilities, or use row 0 as fallback).
    Returns (None, None) if nothing can be resolved.
    """
    if not quarters:
        return None, None

    try:
        df_q = pd.read_csv(csv_path)
        facility_col = df_q.columns[0]

        # --- FIX: treat ALL_FACILITIES_VALUE / None as "use row 0 global dates" ---
        if org and org != ALL_FACILITIES_VALUE:
            row = df_q[df_q[facility_col] == org]
            if row.empty:
                row = df_q.iloc[[0]]   # fallback to first row if org not found in CSV
        else:
            row = df_q.iloc[[0]]       # global / all-facilities: use first row

        starts, ends = [], []
        for q in quarters:
            start_col = f"{q}_start"
            end_col   = f"{q}_end"
            if start_col in df_q.columns and end_col in df_q.columns:
                s = row[start_col].values[0]
                e = row[end_col].values[0]
                if pd.notna(s):
                    starts.append(pd.to_datetime(s, dayfirst=True, errors="coerce"))
                if pd.notna(e):
                    ends.append(pd.to_datetime(e, dayfirst=True, errors="coerce"))

        if not starts or not ends:
            return None, None

        start = min(s for s in starts if pd.notna(s))
        end   = max(e for e in ends   if pd.notna(e))
        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")

    except Exception as ex:
        print(f"get_quarter_dates_for_org error: {ex}")
        return None, None


QUARTER_COLS = get_quarter_columns(CSV_PATH)
print("Found quarter cols:", QUARTER_COLS)

# =============================================================================
# Matrix -> high-res PNG
# =============================================================================
_BG_WHITE  = "#FFFFFF"
_BG_BEIGE  = HEADER_BEIGE
_BG_YELLOW = HEADER_YELLOW
_BG_BLUE   = TOTAL_BLUE
_BG_GREEN  = "#90EE90"
_BG_RED    = "#FFB6A8"
_TEXT_DARK = "#1A1A1A"
_GRID_COL  = GRID_GREY


def render_matrix_pdf(
    table_data: list,
    labelled_cols: list,
) -> bytes:
    """
    Renders the confusion matrix as a vector PDF that exactly matches the screen.

    Screen structure (top to bottom):
      1. "DERM Classification ↔" — full-width beige div, NO grid lines, centred bold text
      2. Table header row         — yellow "Final Diagnosis ↓" | beige DERM cols | blue "Total"
      3. Data rows                — beige bold label | white cells | blue Total cell
         (Total row)              — blue across the entire row

    All elements are drawn with matplotlib rectangles + text so the PDF is
    fully vector — sharp at any zoom or print size.
    """
    from matplotlib.backends.backend_pdf import PdfPages

    if not table_data or not labelled_cols:
        fig, ax = plt.subplots(figsize=(4, 2))
        ax.text(0.5, 0.5, "No data to display", ha="center", va="center",
                fontsize=12, color="grey")
        ax.axis("off")
        buf = io.BytesIO()
        with PdfPages(buf) as pdf:
            pdf.savefig(fig, bbox_inches="tight")
        plt.close(fig)
        buf.seek(0)
        return buf.getvalue()

    n_rows    = len(table_data)
    data_cols = labelled_cols + ["Total"]   # columns right of the label column
    n_cols    = len(data_cols)

    # ── Dimensions (inches) ───────────────────────────────────────────────────
    cell_w       = 1.05   # width of each data/total column
    cell_h       = 0.52   # height of each data row
    label_col_w  = 2.55   # width of the "Final Diagnosis ↓" label column
    header_row_h = 0.56   # height of the column-name header row
    banner_h     = 0.36   # height of the "DERM Classification ↔" banner
    pad_bottom   = 0.08   # whitespace below the last row

    total_w = label_col_w + n_cols * cell_w
    fig_w   = total_w + 0.02          # tiny right margin so border isn't clipped
    fig_h   = banner_h + header_row_h + n_rows * cell_h + pad_bottom

    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.set_xlim(0, fig_w)
    ax.set_ylim(0, fig_h)
    ax.axis("off")
    fig.patch.set_facecolor(_BG_WHITE)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)

    lw = 0.5   # grid line width

    # ── helpers ───────────────────────────────────────────────────────────────
    def rect(x, y, w, h, bg, border=True):
        ec = _GRID_COL if border else "none"
        ax.add_patch(plt.Rectangle(
            (x, y), w, h,
            facecolor=bg, edgecolor=ec, linewidth=lw, zorder=1,
        ))

    def txt(x, y, w, h, text, bold=False, fs=8.0):
        ax.text(
            x + w / 2, y + h / 2, str(text),
            ha="center", va="center",
            fontsize=fs,
            fontweight="bold" if bold else "normal",
            color=_TEXT_DARK,
            zorder=2, clip_on=False,
        )

    # ── y anchor points (matplotlib y=0 at bottom) ────────────────────────────
    banner_y = fig_h - banner_h
    header_y = banner_y - header_row_h

    # ── 1. "DERM Classification ↔" banner — data columns only, no grid lines ──
    data_banner_w = n_cols * cell_w
    rect(label_col_w, banner_y, data_banner_w, banner_h, _BG_YELLOW, border=False)
    txt(label_col_w, banner_y, data_banner_w, banner_h, "DERM Classification ↔", bold=True, fs=9.0)

    # ── 2. Table header row ───────────────────────────────────────────────────
    # "Final Diagnosis ↓" cell — yellow
    rect(0, header_y, label_col_w, header_row_h, _BG_YELLOW)
    txt(0, header_y, label_col_w, header_row_h, "Final Diagnosis ↓", bold=True, fs=7.5)

    # DERM column headers — beige; Total column — blue
    for ci, col in enumerate(data_cols):
        cx = label_col_w + ci * cell_w
        bg = _BG_BLUE if col == "Total" else _BG_BEIGE
        rect(cx, header_y, cell_w, header_row_h, bg)
        txt(cx, header_y, cell_w, header_row_h, col, bold=True, fs=7.5)

    # ── 3. Data rows ──────────────────────────────────────────────────────────
    for ri, row in enumerate(table_data):
        row_lbl      = row.get("Final Diagnosis ↓", "")
        ry           = header_y - (ri + 1) * cell_h
        is_total_row = (row_lbl == "Total")

        # Label column — beige (or blue for Total row), always bold
        row_bg = _BG_BLUE if is_total_row else _BG_BEIGE
        rect(0, ry, label_col_w, cell_h, row_bg)
        txt(0, ry, label_col_w, cell_h, row_lbl, bold=True, fs=7.5)

        # Data + Total cells
        for ci, col in enumerate(data_cols):
            cx    = label_col_w + ci * cell_w
            value = row.get(col, 0)
            bg    = _BG_BLUE if (is_total_row or col == "Total") else _BG_WHITE
            rect(cx, ry, cell_w, cell_h, bg)
            txt(cx, ry, cell_w, cell_h,
                int(value) if value != "" else "",
                bold=(is_total_row or col == "Total"), fs=8.0)

    buf = io.BytesIO()
    with PdfPages(buf) as pdf:
        pdf.savefig(fig, bbox_inches="tight", facecolor=_BG_WHITE)
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()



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
                        start_date=None,
                        end_date=None,
                        clearable=True,
                        display_format="DD/MM/YY",
                        className="cm-date-picker",
                    ),
                    html.Div(
                        className="cm-quarter-filter",
                        children=[
                            dcc.Checklist(
                                id=_id("quarter-checklist"),
                                options=[{"label": q, "value": q} for q in QUARTER_COLS],
                                value=[],
                                inline=True,
                                style={
                                    "display": "flex",
                                    "flexWrap": "wrap",
                                    "gap": "20px",
                                    "marginTop": "10px",
                                },
                                inputStyle={
                                    "marginRight": "8px",
                                    "transform": "scale(1.4)",
                                    "cursor": "pointer",
                                },
                            ),
                        ],
                    ),
                ],
            ),

            html.Div(id=_id("file"), className="cm-file-info"),
            dcc.Store(id=_id("cellmap")),
            dcc.Store(id=_id("table-data")),
            dcc.Store(id=_id("labelled-cols")),
            dcc.Store(id=_id("df-store")),
            dcc.Store(id=_id("modal-export-data")),

            # ✅ Hidden store that holds the resolved quarter dates so the matrix
            #    callback has a single, reliable trigger for quarter-driven updates.
            dcc.Store(id=_id("quarter-dates"), data={"start": None, "end": None}),

            dcc.Download(id=_id("download-csv")),
            dcc.Download(id=_id("download-pdf")),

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
                    html.Div(
                        style={"display": "flex", "justifyContent": "flex-end",
                               "marginTop": "10px"},
                        children=[
                            html.Button(
                                "📄  Download Matrix (PDF)",
                                id=_id("download-matrix-btn"),
                                className="cm-download-btn",
                                style={"padding": "7px 16px", "cursor": "pointer",
                                       "fontFamily": "system-ui"},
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

    # -------------------------------------------------------------------------
    # STEP 1: Quarter checklist (+ org change) → resolve dates → write to Store
    #
    # Using a Store as an intermediary avoids the race condition where
    # update_dates_from_quarters writes to DatePickerRange and update_matrix
    # reads from it — Dash doesn't guarantee the order of those two callbacks.
    # The Store gives us a single, atomic signal that update_matrix can depend on.
    # -------------------------------------------------------------------------
    @app.callback(
        Output(_id("quarter-checklist"), "value"),
        Output(_id("quarter-dates"), "data"),
        Output(_id("dates"), "start_date"),
        Output(_id("dates"), "end_date"),
        Input(_id("quarter-checklist"), "value"),
        Input(_id("org"), "value"),
        State(_id("quarter-checklist"), "value"),
        prevent_initial_call=True,
    )
    def update_dates_from_quarters(selected_quarters, org, current_value):
        """
        Fires whenever the quarter checklist OR the org dropdown changes.

        Enforces two rules:
          1. Single-select: if the user just ticked a new quarter, keep only
             that one (the newly added item vs the previous state).
          2. Auto-deselect: if the selected quarter has no start/end dates
             for the current org, clear the selection and wipe the dates.

        Writes resolved dates to both the DatePickerRange (visible to user)
        and the quarter-dates Store (triggers update_matrix reliably).
        """
        from dash import ctx

        # ── Nothing selected → clear everything ──────────────────────────────
        if not selected_quarters:
            return [], {"start": None, "end": None}, None, None

        # ── Single-select enforcement ─────────────────────────────────────────
        # When the org dropdown fires this callback, selected_quarters equals
        # current_value (nothing changed in the checklist itself).  In that
        # case we keep the existing selection so we can re-validate dates for
        # the new org.  When the checklist fires, we keep only the newly added
        # quarter (the one that wasn't in current_value before this callback).
        if ctx.triggered_id == _id("quarter-checklist"):
            # Find which quarter was just added (difference from previous state)
            previous = set(current_value or [])
            incoming = set(selected_quarters or [])
            newly_added = incoming - previous
            if newly_added:
                # User ticked a new box → keep only that one
                chosen = [newly_added.pop()]
            else:
                # User unticked a box → respect the removal, keep what's left
                # (but there should be at most one item left already)
                chosen = list(incoming)[:1]
        else:
            # Org dropdown changed → re-validate whatever was already selected
            chosen = list(selected_quarters)[:1]

        if not chosen:
            return [], {"start": None, "end": None}, None, None

        quarter = chosen[0]

        # ── Auto-deselect if no dates exist for this org + quarter ────────────
        if not quarter_has_dates_for_org(CSV_PATH, org, quarter):
            return [], {"start": None, "end": None}, None, None

        # ── Resolve and return dates ──────────────────────────────────────────
        start, end = get_quarter_dates_for_org(CSV_PATH, org, chosen)
        return chosen, {"start": start, "end": end}, start, end

    # -------------------------------------------------------------------------
    # STEP 2: Build / refresh the confusion matrix
    #
    # Triggered by:
    #   • org dropdown change
    #   • manual date picker change  (start_date / end_date inputs)
    #   • quarter-dates Store change  (quarter checkbox path)
    #
    # Priority for which dates to use:
    #   If the quarter-dates store has values, use those (checkbox was used).
    #   Otherwise fall back to whatever is in the DatePickerRange directly
    #   (user typed / cleared dates manually).
    # -------------------------------------------------------------------------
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
        Input(_id("quarter-dates"), "data"),   # ✅ quarter checkbox trigger
        prevent_initial_call=True,
    )
    def update_matrix(org, picker_start, picker_end, quarter_dates):
        if not org:
            return (
                no_update, no_update, None, no_update,
                "", "cm-wrapper",
                no_update, no_update, no_update,
                []
            )

        # Prefer quarter-resolved dates; fall back to manual picker values
        q_start = (quarter_dates or {}).get("start")
        q_end   = (quarter_dates or {}).get("end")
        start_date = q_start or picker_start
        end_date   = q_end   or picker_end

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
        date_info = f" | {start_date} → {end_date}" if start_date or end_date else ""
        msg = f"Loaded SQL: {LOCAL_DB_NAME}.{LOCAL_TABLE_NAME} | org={org_label}{date_info}"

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

    # -------------------------------------------------------------------------
    # Cell click → modal
    # -------------------------------------------------------------------------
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

    # -------------------------------------------------------------------------
    # Download CSV
    # -------------------------------------------------------------------------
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

        sel = pd.DataFrame(selected_pairs)
        if sel.empty or "caseId" not in sel.columns or "lesionIndex" not in sel.columns:
            return no_update

        sel["caseId"] = sel["caseId"].astype(str)
        sel["lesionIndex"] = pd.to_numeric(sel["lesionIndex"], errors="coerce")
        sel = sel.dropna(subset=["lesionIndex"]).drop_duplicates(subset=["caseId", "lesionIndex"])

        if sel.empty:
            return no_update

        where_parts = []
        params = []
        for row in sel.itertuples(index=False):
            where_parts.append("(caseId = %s AND lesionIndex = %s)")
            params.extend([row.caseId, int(row.lesionIndex)])

        where_sql = " OR ".join(where_parts)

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

        cur = conn.cursor()
        cur.execute(query, params)
        rows = cur.fetchall()
        col_names = [desc[0] for desc in cur.description]
        cur.close()

        out = pd.DataFrame(rows, columns=col_names)

        return dcc.send_data_frame(out.to_csv, "cm_sql_cell_cases_all_db_columns.csv", index=False)

    # -------------------------------------------------------------------------
    # Close modal
    # -------------------------------------------------------------------------
    @app.callback(
        Output(_id("modal"), "className", allow_duplicate=True),
        Output(_id("backdrop"), "className", allow_duplicate=True),
        Input(_id("close"), "n_clicks"),
        Input(_id("backdrop"), "n_clicks"),
        prevent_initial_call=True,
    )
    def close_modal(close_clicks, backdrop_clicks):
        return "cm-modal", "cm-backdrop"

    # -------------------------------------------------------------------------
    # Download Matrix as PDF
    # -------------------------------------------------------------------------
    @app.callback(
        Output(_id("download-pdf"), "data"),
        Input(_id("download-matrix-btn"), "n_clicks"),
        State(_id("table-data"), "data"),
        State(_id("labelled-cols"), "data"),
        State(_id("org"), "value"),
        State(_id("quarter-dates"), "data"),
        State(_id("dates"), "start_date"),
        State(_id("dates"), "end_date"),
        prevent_initial_call=True,
    )
    def download_matrix_pdf(n_clicks, table_data, labelled_cols, org,
                              quarter_dates, picker_start, picker_end):
        if not table_data or not labelled_cols:
            return no_update

        # Resolve org label for filename
        org_label = ALL_FACILITIES_LABEL if (not org or org == ALL_FACILITIES_VALUE) else org

        # Resolve dates for filename
        q_start    = (quarter_dates or {}).get("start")
        q_end      = (quarter_dates or {}).get("end")
        start_date = q_start or picker_start
        end_date   = q_end   or picker_end

        # Render using the exact same data the table is displaying
        pdf_bytes = render_matrix_pdf(table_data, labelled_cols)

        safe_org  = org_label.replace(" ", "_").replace("/", "-")[:40]
        date_part = f"_{start_date}_to_{end_date}" if (start_date or end_date) else ""
        filename  = f"confusion_matrix_{safe_org}{date_part}.pdf"

        return dcc.send_bytes(pdf_bytes, filename)
