import os
import argparse
import dvc.api
import pandas as pd
import numpy as np
import gurobipy as gp
import gurobipy_pandas as gppd
from gurobipy import GRB
from pathlib import Path
import sys

from model_experiment import ModelExperiment, OFFGRID, MINIMAL_GRID

os.environ["GRB_LICENSE_FILE"] = "./gurobi.lic"


def main():
    if len(sys.argv) <= 2:
        sys.argv.extend(
            [
                "--location",
                "Atherton",
                "--tilt",
                "30",
                "--azimuth",
                "0",
                "--gcr",
                "0.4",
                "--tmy",
                "/workspace/offgrid/data/racked_tmy/location=Atherton_tilt=30_azimuth=0_gcr=0.4.csv",
                "--output",
                "/workspace/offgrid/test",
            ]
        )
    parser = argparse.ArgumentParser()
    parser.add_argument("--location", required=True)
    parser.add_argument("--tilt", type=float, required=True)
    parser.add_argument("--azimuth", type=float, required=True)
    parser.add_argument("--gcr", type=float, required=True)
    parser.add_argument("--tmy", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--debug", action="store_true")

    args = parser.parse_args()

    # -------------------
    # Data load
    # -------------------
    df = pd.read_csv(args.tmy, parse_dates=["Datetime"], index_col="Datetime")
    data = df[["panel_irradiation", "temp_air"]].copy()
    data.index = pd.DatetimeIndex([i.replace(tzinfo=None) for i in data.index])
    data = (
        data.reset_index()
        .drop_duplicates(subset="index", keep="first")
        .set_index("index")
    )
    data = data[
        (data.index >= "1990-01-01 12:00:00") & (data.index <= "1990-12-31 11:00:00")
    ]

    output_dir = Path(args.output)
    os.makedirs(output_dir, exist_ok=True)

    experiment = ModelExperiment(
        run_type=OFFGRID,
        location=args.location,
        tilt=args.tilt,
        azimuth=args.azimuth,
        gcr=args.gcr,
        data=data,
        params=dvc.api.params_show(),
    )
    model, solution, experiment_df = experiment.run_optimisation()

    # Save results
    solution_path = output_dir.joinpath("solution.csv")
    summary_path = output_dir.joinpath("summary.csv")
    if model.Status in [GRB.Status.INFEASIBLE, GRB.Status.INF_OR_UNBD]:
        print("Model infeasible — computing IIS...")
        model.computeIIS()
        model.write(str(output_dir.joinpath("model_infeasible.ilp")))
        pd.DataFrame().to_csv(solution_path)
        pd.DataFrame().to_csv(summary_path)
        return

    experiment_df.to_csv(solution_path, index=True)
    solution.to_csv(summary_path, index=False)
    print("Successfully resolved model")


if __name__ == "__main__":
    main()
