import pandas as pd

# ---- CONFIG ----
input_csv = "/Users/sonia.rodriguez/Documents/rshiny-histo-dashboard/output_q2_2025/df_full_debug_Liverpool_University_Hospitals_NHS_Foundation_Trust_2024_02_29_to_2025_03_29.csv" #df_full_debug_UHB_2024_04_10_to_2025_04_09.csv" #df_full_debug_Ashford_and_St_Peter's_Hospitals_NHS_Foundation_Trust_2024_01_02_to_2025_06_14.csv"
output_csv = "test_fixed_filtered.csv"
import pandas as pd
import re


columns_to_keep = [
    "caseId","lesionIndex","Lesion.number","organisation","dateCreated","uuid","caseStatus",
    "bodyPart","dermAssessmentStatus","suspDiagJacknet","suspDiagSADermatologist",
    "suspDiagothertextSA","mgmtOutcomeSADermatologist","suspDiagClient","mgmtOutcomeClient",
    "exclusionDetails","errorDetails","consentAdditionalUseSA","dermProductVersion","lastSynced",
    "histo_location_freetext","histo_location_suggested","histo_diagnosis_freetext",
    "histo_diagnosis_suggested","histo_diagnosis_suggested_derm","staging",
    "histology_report_date","date_added","DERM_diagnosis","QC_fail","exclusion","referral_date",
    "diagnosis_cancer_date","diagnosis_not_cancer_date","ICD_10_code","mgmtOutcomeDERM",
    "mgmtOutcomeLatest","gender","fitzpatrickSkinType","dateOfBirth","suspDiagClient_original",
    "suspDiagSADermatologist_original","mgmtOutcomeClient_simple","mgmtOutcomeSADermatologist_simple",
    "mgmtOutcome_SADermatologist_or_client","final_diagnosis_not_gt","ground_truth_diagnosis",
    "is_ground_truth_diagnosis","diagnosis_source"
]

datetime_candidates = [
    "dateCreated", "lastSynced", "date_added", "histology_report_date",
    "referral_date", "diagnosis_cancer_date", "diagnosis_not_cancer_date"
]

df = pd.read_csv(input_csv, encoding="utf-8-sig")

# Rename if needed
if "final_diagnosis" in df.columns and "ground_truth_diagnosis" not in df.columns:
    df = df.rename(columns={"final_diagnosis": "ground_truth_diagnosis"})

def normalize_datetime_preserve_date(val):
    if pd.isna(val):
        return None

    s = str(val).strip()
    if s == "":
        return None

    # If original already has time (HH:MM or HH:MM:SS)
    if re.search(r"\d{2}:\d{2}", s):
        dt = pd.to_datetime(s, errors="coerce")
        if pd.isna(dt):
            return None
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    # Date-only → keep date only
    d = pd.to_datetime(s, errors="coerce")
    if pd.isna(d):
        return None
    return d.strftime("%Y-%m-%d")

for col in datetime_candidates:
    if col in df.columns:
        df[col] = df[col].apply(normalize_datetime_preserve_date)

# Date-only column
if "dateOfBirth" in df.columns:
    df["dateOfBirth"] = pd.to_datetime(
        df["dateOfBirth"], errors="coerce"
    ).dt.strftime("%Y-%m-%d")

# NULLs as real NULLs
df = df.where(pd.notna(df), None)

missing_cols = [c for c in columns_to_keep if c not in df.columns]
if missing_cols:
    raise ValueError(f"Missing columns in CSV: {missing_cols}")

df = df[columns_to_keep]

df.to_csv(
    output_csv,
    index=False,
    encoding="utf-8",
    na_rep="\\N"
)

print(f"✅ Wrote MySQL-ready file without fabricated times: {output_csv}")
