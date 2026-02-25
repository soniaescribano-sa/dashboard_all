import configparser
import mysql.connector
from mysql.connector import Error
import pandas as pd

# ------------------ CONFIG ------------------
SAVANA_INI = "/Users/sonia.rodriguez/Documents/savana_credentials.ini"
SAVANA_SCHEMA = "elephant"
LESIONS_TABLE = "lesions"
FDS_OUTCOMES_TABLE = "fds_outcomes"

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
    """
    Quote MySQL identifiers safely with backticks.
    Supports dotted names if passed (e.g., schema.table).
    """
    return ".".join(f"`{part.replace('`', '``')}`" for part in identifier.split("."))

# ---- Build query (counts per org per month) ----
sql = f"""
SELECT
  l.organisation,
  DATE_FORMAT(l.dateCreated, '%Y-%m-01') AS month,
  COUNT(*) AS lesions_total,
  COUNT(DISTINCT CASE WHEN o.ov2_case_id IS NOT NULL THEN l.caseId END) AS lesions_with_fds
FROM {q(SAVANA_SCHEMA)}.{q(LESIONS_TABLE)} AS l
LEFT JOIN {q(SAVANA_SCHEMA)}.{q(FDS_OUTCOMES_TABLE)} AS o
  ON o.ov2_case_id = l.caseId
GROUP BY
  l.organisation,
  DATE_FORMAT(l.dateCreated, '%Y-%m-01')
ORDER BY
  month,
  l.organisation;
"""

# ---- Execute ----
creds = load_ini(SAVANA_INI)

conn = None
cur = None
try:
    conn = mysql.connector.connect(**creds)
    cur = conn.cursor(dictionary=True)  # dict rows -> easier to use in pandas
    cur.execute(sql)
    rows = cur.fetchall()
    df = pd.DataFrame(rows)

finally:
    if cur is not None:
        cur.close()
    if conn is not None and conn.is_connected():
        conn.close()

df["percentage"] = df["lesions_with_fds"] /df["lesions_total"]
print(df.head())
