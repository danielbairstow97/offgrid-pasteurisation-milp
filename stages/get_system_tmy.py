import argparse
import dvc.api

import pandas as pd
import pvlib

import os


# get_racked_tmy creates a typical meteorological year for a fix racked
# Photovoltaic Array given its static tilt and azimuth and location's tmy.
def get_racked_tmy(collector_width:float, tmy_df: pd.DataFrame, tilt: float, azimuth: float, gcr: float) -> pd.DataFrame:
    panel_irradiation = pvlib.irradiance.get_total_irradiance(
        tilt, azimuth,
        tmy_df['azimuth'],
        tmy_df['apparent_zenith'],
        dni=tmy_df['dni'],
        ghi=tmy_df['ghi'],
        dhi=tmy_df['dhi']
    )

    panel_irradiation['shaded_fraction'] =  pvlib.shading.shaded_fraction1d(
        tmy_df["apparent_zenith"],
        tmy_df['azimuth'],
        axis_azimuth=azimuth,
        shading_row_rotation=tilt,
        shaded_row_rotation=tilt,
        collector_width=collector_width,
        pitch=collector_width/gcr,
        )

    panel_irradiation['poa_direct_shaded'] = panel_irradiation['poa_direct'] *(1-panel_irradiation['shaded_fraction'])

    panel_irradiation['panel_irradiation'] = panel_irradiation[['poa_direct_shaded', 'poa_sky_diffuse','poa_ground_diffuse']].sum(axis=1)


    return panel_irradiation.join(tmy_df['temp_air'])

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--location", required=True)
    parser.add_argument("--tilt", type=float, required=True)
    parser.add_argument("--azimuth", type=float, required=True)
    parser.add_argument("--gcr", type=float, required=True)
    parser.add_argument('--tmy', required=True)
    parser.add_argument("--output", required=True)

    args = parser.parse_args()
    params = dvc.api.params_show()


    tmy_df = pd.read_csv(args.tmy, index_col="Datetime")
    racked_tmy_df = get_racked_tmy(
        collector_width=params['system']["pv"]['collector_width'],
        tmy_df=tmy_df,
        tilt=args.tilt,
        azimuth=args.azimuth,
        gcr=args.gcr
    )

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    racked_tmy_df.to_csv(args.output, index=True)
