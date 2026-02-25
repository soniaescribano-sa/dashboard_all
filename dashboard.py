# This is the main py script for the clinical dashboard using Dash
# Each tab has its own individual .py file that gets called from here (all located in folder tab)
# Styling is defined in css files side assets folder, that are loaded automatically

from dash import Dash, html, dcc

# Import the tab module for layout + callbacks
from tabs.tab_confusion_matrix import (
    CM_TAB_VALUE,          # A constant ID for the tab
    layout as cm_layout_2,   # function that builds the tab layout
    register_callbacks as register_CM_callbacks    # function that registers callbacks for this tab
)

# NEW: Import SQL confusion matrix tab
from tabs.tab_confusion_matrix_SQL import (
    CM_SQL_TAB_VALUE,
    layout as cm_layout_sql,
    register_callbacks as register_CM_sql_callbacks
)

from tabs.tab_evolution import (
    TAB_VALUE as TIME_TAB_VALUE,
    layout as time_layout,
    register_callbacks as register_time_callbacks
)

from tabs.tab_data_completion import (
    COMPLETION_TAB_VALUE,
    layout as completion_layout,
    register_callbacks as register_completion_callbacks
)

from tabs.tab_metrics import (
    METRICS_TAB_VALUE,
    layout as metrics_layout,
    register_callbacks as register_metrics_callbacks,
)


# from tabs.tab_confusion_matrix import (
#     CM_TAB_VALUE_2,
#     layout as cm_layout_2,
#     register_callbacks as register_CM_callbacks
# )


app = Dash(__name__)
server = app.server

# Build the interface
app.layout = html.Div(
    style={"maxWidth": "1500px", "margin": "5px 10px", "fontFamily": "system-ui"},
    children=[
        html.H2("Clinical Dashboard: v1.0", style={"textAlign": "center"}),

        # Tabs container
        dcc.Tabs(
            id="main-tab",
            # Default active tab when page loads - Confusion Matrix
            value=CM_TAB_VALUE,
            # List of tabs (
            children=[
                # Confusion Matrix tab: uses the imported layout from the module
                dcc.Tab(
                    label="Confusion Matrix: CSV",
                    value=CM_TAB_VALUE,
                    children=cm_layout_2(),
                ),

                # NEW: Confusion Matrix SQL tab
                dcc.Tab(
                    label="Confusion Matrix: SQL",
                    value=CM_SQL_TAB_VALUE,
                    children=cm_layout_sql(),
                ),

                dcc.Tab(
                    label="Time Evolution",
                    value=TIME_TAB_VALUE,
                    children=time_layout(),
                ),

                # Data completion
                dcc.Tab(
                    label="Data Completion",
                    value=COMPLETION_TAB_VALUE,
                    children=completion_layout(),
                ),

                # Metrics
                dcc.Tab(
                    label="Metrics",
                    value=METRICS_TAB_VALUE,
                    children=metrics_layout(),
                ),

                # another tab
                 dcc.Tab(
                     label="Other future tabs ")
                #     value=CM_TAB_VALUE_1,
                #     children=cm_layout_2()
                # ),
            ],
        ),
    ],
)

# Register all callbacks for the confusion matrix tab
register_CM_callbacks(app)

# NEW: Register callbacks for the SQL confusion matrix tab
register_CM_sql_callbacks(app)

# Register all callbacks for the evolution tab
register_time_callbacks(app)

#register_cm_callbacks(app)
from tabs import tab_data_completion
register_completion_callbacks(app, tab_data_completion.df_data)

register_metrics_callbacks(app)


if __name__ == "__main__":
    app.run(debug=True)
