import datetime
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

VALID_WHO_REGIONS = {"AFR", "AMR", "EMR", "EUR", "SEA", "WPR"}
BASE_AGE_BANDS = [
    "0-4",
    "5-9",
    "10-14",
    "15-19",
    "20-24",
    "25-34",
    "35-44",
    "45-54",
    "55-64",
    "65plus",
]
OVERLAPPING_AGE_GROUPS = {"0-14", "5-14", "15-24", "15plus", "18plus", "all"}
BASE_SEXES = {"f", "m"}

LOG_COLUMNS = [
    "table",
    "action",
    "iso3",
    "country",
    "year",
    "age_group",
    "sex",
    "risk_factor",
    "reason",
]


def compute_sha256(filepath: Path) -> str:
    """Compute the SHA-256 hex digest of a file."""
    sha256_hash = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(4096), b""):
            sha256_hash.update(chunk)
    return sha256_hash.hexdigest()


def parse_manifest(manifest_path: Path) -> dict[str, str]:
    """Parse download_manifest.txt and return {filename: expected_sha256}."""
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    checksums: dict[str, str] = {}
    current_file = None

    with open(manifest_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if line.startswith("File:"):
                current_file = line.split("File:", 1)[1].strip()
            elif line.startswith("SHA-256:") and current_file:
                checksums[current_file] = line.split("SHA-256:", 1)[1].strip()
                current_file = None

    if not checksums:
        raise ValueError(f"No file checksums found in manifest: {manifest_path}")

    return checksums


def verify_manifest_checksums(snapshot_dir: Path) -> dict[str, str]:
    """Verify every file listed in download_manifest.txt matches its SHA-256."""
    manifest_path = snapshot_dir / "download_manifest.txt"
    expected_checksums = parse_manifest(manifest_path)

    for filename, expected_hash in expected_checksums.items():
        filepath = snapshot_dir / filename
        if not filepath.exists():
            raise FileNotFoundError(f"File listed in manifest is missing: {filepath}")
        actual_hash = compute_sha256(filepath)
        if actual_hash != expected_hash:
            raise ValueError(
                f"SHA-256 mismatch for {filename}: "
                f"expected {expected_hash}, got {actual_hash}"
            )

    return expected_checksums


def load_raw_csv(filepath: Path) -> pd.DataFrame:
    """Load a raw WHO CSV while preserving Namibia's 'NA' ISO2 code."""
    df = pd.read_csv(filepath, keep_default_na=False, na_values=[""])
    df.replace("", np.nan, inplace=True)
    return df


def validate_who_regions(df: pd.DataFrame, table_name: str) -> None:
    """Ensure all WHO region codes are within the 6 valid codes."""
    observed = set(df["g_whoregion"].dropna().unique())
    invalid = observed - VALID_WHO_REGIONS
    if invalid:
        raise ValueError(f"Invalid WHO region codes in {table_name}: {sorted(invalid)}")
    if df["g_whoregion"].isna().any():
        raise ValueError(f"Missing WHO region codes found in {table_name}")


def clean_burden_table(
    df_burden: pd.DataFrame,
) -> tuple[pd.DataFrame, list[dict[str, object]]]:
    """Validate and sort the burden table without altering WHO estimates."""
    df = df_burden.copy()
    logs: list[dict[str, object]] = []

    validate_who_regions(df, "burden")

    nam_rows = df[df["iso3"] == "NAM"]
    if not nam_rows.empty and (nam_rows["iso2"] != "NA").any():
        raise ValueError("Namibia ISO2 code ('NA') was not preserved properly.")

    dprk = df[df["iso3"] == "PRK"]
    if not dprk.empty and dprk["e_inc_100k"].isna().all():
        logs.append(
            {
                "table": "burden",
                "action": "noted",
                "iso3": "PRK",
                "country": dprk["country"].iloc[0],
                "year": "2000-2024",
                "age_group": "",
                "sex": "",
                "risk_factor": "",
                "reason": "no_estimates_in_who_data_kept_blank",
            }
        )

    year_counts = (
        df.groupby(["iso3", "country"])["year"].nunique().reset_index(name="year_count")
    )
    short_countries = year_counts[year_counts["year_count"] < 25].sort_values("iso3")
    for _, row in short_countries.iterrows():
        logs.append(
            {
                "table": "burden",
                "action": "noted",
                "iso3": row["iso3"],
                "country": row["country"],
                "year": "",
                "age_group": "",
                "sex": "",
                "risk_factor": "",
                "reason": (
                    f"fewer_than_25_years_available "
                    f"({int(row['year_count'])}_years)_gaps_not_filled"
                ),
            }
        )

    for col in ["e_tbhiv_prct_lo", "e_tbhiv_prct_hi"]:
        if col in df.columns and df[col].isna().all():
            logs.append(
                {
                    "table": "burden",
                    "action": "noted",
                    "iso3": "",
                    "country": "",
                    "year": "",
                    "age_group": "",
                    "sex": "",
                    "risk_factor": "",
                    "reason": f"column_{col}_is_100pct_empty_kept_as_is",
                }
            )

    df["c_cdr"] = pd.to_numeric(df["c_cdr"], errors="coerce")
    cdr_over_100 = df[df["c_cdr"] > 100].sort_values(["iso3", "year"])
    for _, row in cdr_over_100.iterrows():
        logs.append(
            {
                "table": "burden",
                "action": "noted",
                "iso3": row["iso3"],
                "country": row["country"],
                "year": int(row["year"]),
                "age_group": "",
                "sex": "",
                "risk_factor": "",
                "reason": f"c_cdr_above_100_kept_as_published ({row['c_cdr']})",
            }
        )

    df = df.sort_values(["iso3", "year"]).reset_index(drop=True)
    return df, logs


def standardize_geography(
    df_age_sex: pd.DataFrame,
    df_burden: pd.DataFrame,
) -> tuple[pd.DataFrame, list[dict[str, object]]]:
    """Attach WHO region codes and ensure country names & ISO3 match burden."""
    df = df_age_sex.copy()
    logs: list[dict[str, object]] = []

    geo_ref = (
        df_burden[["iso3", "country", "g_whoregion"]]
        .drop_duplicates()
        .sort_values("iso3")
    )
    if geo_ref["iso3"].duplicated().any():
        raise ValueError(
            "Inconsistent country/region mapping per iso3 in burden table."
        )

    df = df.merge(
        geo_ref.rename(columns={"country": "canonical_country"}),
        on="iso3",
        how="left",
        validate="many_to_one",
    )

    unmatched = df[df["g_whoregion"].isna()]["iso3"].unique()
    if len(unmatched) > 0:
        raise ValueError(
            f"ISO3 codes in age_sex not found in burden table: {sorted(unmatched)}"
        )

    name_mismatch = df["country"] != df["canonical_country"]
    if name_mismatch.any():
        for _, row in df[name_mismatch].iterrows():
            logs.append(
                {
                    "table": "age_sex",
                    "action": "changed",
                    "iso3": row["iso3"],
                    "country": row["canonical_country"],
                    "year": int(row["year"]),
                    "age_group": row["age_group"],
                    "sex": row["sex"],
                    "risk_factor": row["risk_factor"],
                    "reason": f"country_name_standardized_from_{row['country']}",
                }
            )
        df.loc[name_mismatch, "country"] = df.loc[name_mismatch, "canonical_country"]

    df = df.drop(columns=["canonical_country"])
    validate_who_regions(df, "age_sex")

    cols = list(df.columns)
    cols.remove("g_whoregion")
    insert_idx = cols.index("iso_numeric") + 1
    cols.insert(insert_idx, "g_whoregion")
    df = df[cols]

    return df, logs


def split_and_clean_age_sex_table(
    df_age_sex: pd.DataFrame,
    df_burden: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[dict[str, object]]]:
    """Split age-sex table into base, both-sexes, and risk-factor tables."""
    df, logs = standardize_geography(df_age_sex, df_burden)

    burden_geo = df_burden[["iso3", "country"]].drop_duplicates().sort_values("iso3")
    present_iso3 = set(df["iso3"].unique())
    missing_geo = burden_geo[~burden_geo["iso3"].isin(present_iso3)]
    for _, row in missing_geo.iterrows():
        logs.append(
            {
                "table": "age_sex",
                "action": "noted",
                "iso3": row["iso3"],
                "country": row["country"],
                "year": "",
                "age_group": "",
                "sex": "",
                "risk_factor": "",
                "reason": "country_missing_from_age_sex_table",
            }
        )

    # 1. Risk-factor rows (never added to base rows)
    mask_risk = df["risk_factor"] != "all"
    df_risk_factors = (
        df[mask_risk]
        .sort_values(["iso3", "year", "risk_factor", "age_group", "sex"])
        .reset_index(drop=True)
    )

    # 2. Split risk_factor == "all" into base (f/m), both-sexes (a), and dropped
    df_all_risk = df[~mask_risk]
    mask_base_age = df_all_risk["age_group"].isin(BASE_AGE_BANDS)
    mask_base_sex = df_all_risk["sex"].isin(BASE_SEXES)
    mask_both_sex = df_all_risk["sex"] == "a"

    mask_base = mask_base_age & mask_base_sex
    mask_both = mask_base_age & mask_both_sex

    df_base = (
        df_all_risk[mask_base]
        .sort_values(["iso3", "year", "age_group", "sex"])
        .reset_index(drop=True)
    )
    df_both = (
        df_all_risk[mask_both]
        .sort_values(["iso3", "year", "age_group", "sex"])
        .reset_index(drop=True)
    )

    # 3. Log every dropped overlapping/aggregate row with its exact reason
    df_dropped = df_all_risk[~(mask_base | mask_both)].sort_values(
        ["iso3", "year", "age_group", "sex"]
    )
    for _, row in df_dropped.iterrows():
        reasons = []
        if row["age_group"] in OVERLAPPING_AGE_GROUPS:
            reasons.append(f"overlapping_age_group ({row['age_group']})")
        elif row["age_group"] not in BASE_AGE_BANDS:
            reasons.append(f"non_base_age_group ({row['age_group']})")
        if row["sex"] not in BASE_SEXES:
            reasons.append(f"aggregate_sex ({row['sex']})")

        logs.append(
            {
                "table": "age_sex",
                "action": "dropped",
                "iso3": row["iso3"],
                "country": row["country"],
                "year": int(row["year"]),
                "age_group": row["age_group"],
                "sex": row["sex"],
                "risk_factor": row["risk_factor"],
                "reason": "; ".join(reasons),
            }
        )

    return df_base, df_both, df_risk_factors, logs


def build_cleaning_log(logs: list[dict[str, object]]) -> pd.DataFrame:
    """Convert log records into a deterministically sorted DataFrame."""
    df_log = pd.DataFrame(logs, columns=LOG_COLUMNS)
    sort_cols = [
        "table",
        "action",
        "iso3",
        "year",
        "age_group",
        "sex",
        "risk_factor",
        "reason",
    ]
    df_log = df_log.sort_values(
        by=sort_cols,
        key=lambda col: col.astype(str),
    ).reset_index(drop=True)
    return df_log


def write_outputs(
    df_burden: pd.DataFrame,
    df_age_sex: pd.DataFrame,
    df_age_sex_both: pd.DataFrame,
    df_risk_factors: pd.DataFrame,
    df_log: pd.DataFrame,
    output_dir: Path,
) -> None:
    """Write Parquet outputs and deterministic cleaning_log.csv."""
    output_dir.mkdir(parents=True, exist_ok=True)

    df_burden.to_parquet(output_dir / "burden.parquet", index=False)
    df_age_sex.to_parquet(output_dir / "age_sex.parquet", index=False)
    df_age_sex_both.to_parquet(output_dir / "age_sex_both.parquet", index=False)
    df_risk_factors.to_parquet(output_dir / "age_sex_risk_factors.parquet", index=False)
    df_log.to_csv(output_dir / "cleaning_log.csv", index=False)


def run_pipeline(
    snapshot_date: str | None = None,
    project_root: Path = Path("."),
) -> None:
    """Execute end-to-end verification, cleaning, and Parquet export."""
    date_str = snapshot_date or datetime.date.today().strftime("%Y-%m-%d")
    snapshot_dir = project_root / "data" / "raw" / date_str
    output_dir = project_root / "data" / "processed"

    print(f"1. Verifying SHA-256 checksums in {snapshot_dir}...")
    verify_manifest_checksums(snapshot_dir)
    print("   All checksums verified.")

    burden_path = snapshot_dir / f"TB_burden_countries_{date_str}.csv"
    age_sex_path = snapshot_dir / f"TB_burden_age_sex_{date_str}.csv"

    print("2. Loading raw CSVs safely (preserving Namibia 'NA')...")
    raw_burden = load_raw_csv(burden_path)
    raw_age_sex = load_raw_csv(age_sex_path)

    print("3. Cleaning burden table...")
    clean_burden, burden_logs = clean_burden_table(raw_burden)

    print("4. Cleaning and splitting age-sex table...")
    clean_age_sex, clean_age_sex_both, risk_factors, age_sex_logs = (
        split_and_clean_age_sex_table(raw_age_sex, clean_burden)
    )

    df_log = build_cleaning_log(burden_logs + age_sex_logs)

    print(f"5. Writing outputs to {output_dir}...")
    write_outputs(
        clean_burden,
        clean_age_sex,
        clean_age_sex_both,
        risk_factors,
        df_log,
        output_dir,
    )

    print("\nPipeline complete:")
    print(f" - burden.parquet:               {len(clean_burden):,} rows")
    print(f" - age_sex.parquet:              {len(clean_age_sex):,} rows")
    print(f" - age_sex_both.parquet:         {len(clean_age_sex_both):,} rows")
    print(f" - age_sex_risk_factors.parquet: {len(risk_factors):,} rows")
    print(f" - cleaning_log.csv:             {len(df_log):,} entries")


if __name__ == "__main__":
    run_pipeline()
