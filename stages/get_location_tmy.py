import argparse
import dvc.api

import pandas as pd
import pvlib
from pvlib import location
from timezonefinder import timezone_at

import os
from pathlib import Path

def get_tmy(longitude: float, latitude: float)->pd.DataFrame:
    lc = location.Location(latitude=latitude, longitude=longitude)
    tz = timezone_at(lng=longitude, lat=latitude)

    tmy_data, _ = pvlib.iotools.get_pvgis_tmy(latitude, longitude)
    solar_position = lc.get_solarposition(tmy_data.index)
    tmy_df = tmy_data.join(solar_position)
    tmy_df.index = tmy_df.index.tz_convert(tz)
    tmy_df = tmy_df[["temp_air", "dni", "ghi", "dhi", "IR(h)", "apparent_zenith", "apparent_elevation", "azimuth"]].reset_index().rename(columns={"time(UTC)": "Datetime"})
    tmy_df['Datetime'] = tmy_df['Datetime'].apply(lambda x: x.replace(year=1990))
    tmy_df = tmy_df.sort_values(by="Datetime")

    return tmy_df


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--location", required=True)
    parser.add_argument("--output", required=True)

    args = parser.parse_args()
    params = dvc.api.params_show()

    location_info = params['locations'][args.location]
    location_tmy = get_tmy(location_info["longitude"], location_info["latitude"])

    os.makedirs(os.path.dirname(args.output), exist_ok=True)

    location_tmy.to_csv(args.output)