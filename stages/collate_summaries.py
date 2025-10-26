import pandas as pd
import os
from pathlib import Path
import yaml
import dvc.api

# ----------------------------
# Load params from params.yaml if present
# ----------------------------
params = dvc.api.params_show()
pv_emissions = params["system"]["pv"]["emissions_embodied"]
batt_emissions = params["system"]["battery"]["emissions_embodied"]


# Fallback if experiments are not nested under params
experiments = params.get("experiments", {})


# ----------------------------
# Define directories
# ----------------------------
input_dir = Path("results/optimisation")
output_file = Path("results/combined/combined_summary.csv")
output_file.parent.mkdir(parents=True, exist_ok=True)

# ----------------------------
# Collect summaries
# ----------------------------
records = []
for exp_dir in input_dir.glob("*"):
    if not exp_dir.is_dir():
        continue

    summary_path = exp_dir / "summary.csv"
    solution_path = exp_dir / "solution.csv"

    # Parse experiment metadata from folder name or params.yaml
    # Assuming folder names or metadata like location_tilt_azimuth_gcr
    # e.g. "brisbane_25_0_0.35"
    parts = exp_dir.name.split("_")

    meta = {
        "location": parts[0],
        "tilt": float(parts[1].split("=")[1]),
        "azimuth": float(parts[2].split("=")[1]),
        "gcr": float(parts[3].split("=")[1]),
    }

    # Detect infeasibility based on missing/empty summary
    if not summary_path.exists() or os.path.getsize(summary_path) == 0:
        rec = meta | {"Solution Found": False}
        records.append(rec)
        continue

    try:
        summary_df = pd.read_csv(summary_path)
        if summary_df.empty:
            rec = meta | {"Solution Found": False}
        else:
            rec = meta | {"Solution Found": True}
            for col in summary_df.columns:
                rec[col] = summary_df[col].iloc[0]  # add summary metrics
    except Exception:
        rec = meta | {"Solution Found": False}

    rec["solar_emissions"] = pv_emissions * rec["solar_capacity"]
    rec["battery_emissions"] = batt_emissions * rec["battery_capacity"]

    records.append(rec)

# ----------------------------
# Combine and save
# ----------------------------
if records:
    combined_df = pd.DataFrame(records)
    combined_df.to_csv(output_file, index=False)
    print(f"✅ Combined summary saved to {output_file}")
else:
    print("⚠️ No summaries found to collate.")
