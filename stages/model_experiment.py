import gurobipy as gp
from gurobipy import GRB
import gurobipy_pandas as gppd
import pandas as pd
import dvc.api

OFFGRID = "offgrid"
MINIMAL_GRID = "minimal_grid"


def safe_add_constrs(model, lhs, sense, rhs, name, reindex_rhs=False):
    """
    Wrapper around gppd.add_constrs that checks lhs and rhs index alignment.
    If reindex_rhs=True will reindex rhs to lhs.index (filling missing entries with 0).
    """
    # lhs and rhs may be pandas Series (gppd variables) or expressions
    lhs_idx = None
    rhs_idx = None

    # try to get index attributes
    try:
        lhs_idx = lhs.index
    except Exception:
        pass
    try:
        rhs_idx = rhs.index
    except Exception:
        pass

    # If both have an index, ensure equality (or reindex if allowed)
    if lhs_idx is not None and rhs_idx is not None:
        if not lhs_idx.equals(rhs_idx):
            if reindex_rhs:
                # align rhs to lhs
                # if rhs is an expression of Series, do a safe reindex by converting to series
                rhs = rhs.reindex(lhs_idx).fillna(0)
            else:
                raise AssertionError(
                    f"Index mismatch in constraint '{name}': lhs.index != rhs.index\n"
                    f"lhs.index (len={len(lhs_idx)}): {lhs_idx[:5]}... \n"
                    f"rhs.index (len={len(rhs_idx)}): {rhs_idx[:5]}..."
                )

    # Now add the constraint
    gppd.add_constrs(model, lhs, sense, rhs, name=name)


class ModelExperiment:
    def __init__(self, run_type, location, tilt, azimuth, gcr, data, params):
        self.run_type = run_type
        self.location = location
        self.tilt = tilt
        self.azimuth = azimuth
        self.gcr = gcr
        self.data = data
        self.params = params

        loc = params["locations"][location]
        proc = params["process"]
        sys = params["system"]
        fin = sys["finance"]
        pv = sys["pv"]
        bat = sys["battery"]

        # Core parameters
        self.max_demand = proc["max_demand"]
        self.eta_module = pv["eta_module"]
        self.eta_inverter = pv["eta_inverter"]
        self.eta_battery = bat["eta_battery"]
        self.module_cost = pv["install_cost"]

        # Land
        self.grid_tarrif = loc["grid_tarrif"]
        self.land_price = loc["land_price"]
        self.land_adjustment = pv["land_adjustment"]

        # Process
        self.batch_delivery = proc["batch_delivery"]
        self.batch_volume = proc["batch_volume"]
        self.max_process = proc["max_rate"]

        # PV System
        self.pv_max_capacity = pv["max_capacity"]

        # Battery
        self.battery_min_capacity = bat["min_capacity"]
        self.battery_max_capacity = bat["max_capacity"]
        self.battery_max_output = self.max_demand

        # Finance
        self.loan_interest = fin["loan_interest"]
        self.inflation = fin["inflation"]
        self.sundry_cost = loc["sundry_cost"]
        self.real_discount = (1 + self.loan_interest) / (1 + self.inflation) - 1
        self.project_life = fin["project_lifetime"]
        self.battery_replacement_year = self.project_life / 2.0
        self.LGC_rate = fin["LGC_discount"]

        # Cost evolution
        self.battery_cost_pu_2025 = 1.10  # $/Wh
        self.battery_cost_pu_2035 = 0.257  # $/Wh in 2035 dollars

    # ---------------------------
    # PROCESS MODELLING
    # ---------------------------
    def setup_process(self, model):
        data = self.data
        process = gppd.add_vars(
            model, data.index, name="process", lb=0.0, ub=self.max_process
        )
        milk_raw = gppd.add_vars(
            model, data.index, name="milk_raw", lb=0.0, ub=self.batch_volume
        )
        milk_pasteurised = gppd.add_vars(
            model, data.index, name="milk_pasteurised", lb=0.0, ub=self.batch_volume
        )

        delivery_filt = data.index.hour == self.batch_delivery
        cleaning_filt = data.index.hour == self.batch_delivery - 1
        non_delivery_idx = data.index[~delivery_filt]

        # Batch delivery and cleaning
        gppd.add_constrs(
            model,
            milk_raw[delivery_filt],
            GRB.EQUAL,
            self.batch_volume,
            name="raw_batch_delivered",
        )
        gppd.add_constrs(
            model,
            milk_pasteurised[delivery_filt],
            GRB.EQUAL,
            0,
            name="pasteurised_batch_collection",
        )
        gppd.add_constrs(
            model, process[cleaning_filt], GRB.EQUAL, 0, name="cleaning_before_delivery"
        )

        # Process ≤ available raw milk
        gppd.add_constrs(
            model,
            process[~cleaning_filt],
            GRB.LESS_EQUAL,
            milk_raw[~cleaning_filt],
            name="proc_le_raw",
        )

        gppd.add_constrs(
            model,
            milk_pasteurised[cleaning_filt],
            GRB.EQUAL,
            self.batch_volume,
            name="completed_pasteurisation_batch",
        )
        gppd.add_constrs(
            model,
            milk_raw[cleaning_filt],
            GRB.EQUAL,
            0,
            name="completed_pasteurisation_batch",
        )

        # Time series continuity
        # safe_add_constrs(
        #     model,
        #     milk_pasteurised.loc[non_delivery_idx],
        #     GRB.EQUAL,
        #     milk_pasteurised.shift(1).loc[non_delivery_idx]
        #     + process.shift(1).loc[non_delivery_idx],
        #     name="pasteurised_update",
        # )
        rhs = (
            milk_pasteurised.shift(1).loc[non_delivery_idx]
            + process.shift(1).loc[non_delivery_idx]
        )
        safe_add_constrs(
            model,
            milk_pasteurised[~delivery_filt],
            GRB.EQUAL,
            rhs,
            name="pasteurised_update",
            reindex_rhs=True,
        )

        # safe_add_constrs(
        #     model,
        #     milk_raw[~delivery_filt],
        #     GRB.EQUAL,
        #     milk_raw.shift(1).loc[non_delivery_idx]
        #     - process.shift(1).loc[non_delivery_idx],
        #     name="raw_update",
        # )
        rhs = (
            milk_raw.shift(1).loc[non_delivery_idx]
            - process.shift(1).loc[non_delivery_idx]
        )
        safe_add_constrs(
            model,
            milk_raw[~delivery_filt],
            GRB.EQUAL,
            rhs,
            name="raw_update",
            reindex_rhs=True,
        )

        return milk_raw, milk_pasteurised, process

    # ---------------------------
    # BATTERY MODELLING
    # ---------------------------
    def setup_battery(self, model, battery_capacity):
        data = self.data
        SOC = gppd.add_vars(model, data.index, name="SOC", lb=0.0)

        P_chg = gppd.add_vars(model, data.index, name="P_chg", lb=0.0)
        P_dis = gppd.add_vars(model, data.index, name="P_dis", lb=0.0)

        gppd.add_constrs(model, SOC, GRB.LESS_EQUAL, battery_capacity, name="SOC_ub")

        model.addConstr(SOC.iloc[0] == 0.5 * battery_capacity, name="SOC_init")

        gppd.add_constrs(
            model,
            SOC.loc[data.index[1:]],
            GRB.EQUAL,
            SOC.shift(1).loc[data.index[1:]]
            + self.eta_battery * P_chg.shift(1).loc[data.index[1:]]
            - P_dis.shift(1).loc[data.index[1:]] / self.eta_battery,
            name="SOC_balance",
        )

        gppd.add_constrs(
            model, P_dis / self.eta_battery, GRB.LESS_EQUAL, SOC, name="discharge_lmt"
        )
        gppd.add_constrs(
            model,
            P_chg * self.eta_battery,
            GRB.LESS_EQUAL,
            battery_capacity - SOC,
            name="chg_lmt",
        )

        return SOC, P_chg, P_dis

    # ---------------------------
    # DEMAND BALANCING
    # ---------------------------
    def setup_demand_balancing(self, model, P_solar, P_chg, P_dis, process):
        data = self.data
        P_solar_to_demand = gppd.add_vars(
            model, data.index, name="P_solar_to_demand", lb=0.0
        )
        P_curtailed = gppd.add_vars(model, data.index, name="P_curtailed", lb=0.0)
        facility_demand = gppd.add_vars(
            model, data.index, name="facility_demand", lb=0.0
        )
        unmet_demand = gppd.add_vars(model, data.index, lb=0.0, name="unmet_demand")

        gppd.add_constrs(
            model,
            P_solar,
            GRB.EQUAL,
            P_solar_to_demand + P_chg + P_curtailed,
            name="solar_balance",
        )

        temp_term = (data["temp_air"] - 4.0).clip(lower=0)
        gppd.add_constrs(
            model,
            facility_demand,
            GRB.EQUAL,
            28.9744 * process + 4.594e-3 * temp_term,
            name="facility_demand_def",
        )

        if self.run_type == OFFGRID:
            rhs = P_solar_to_demand + P_dis
        else:
            rhs = P_solar_to_demand + P_dis + unmet_demand

        safe_add_constrs(
            model,
            facility_demand,
            GRB.EQUAL,
            rhs,
            name="demand_balance",
            reindex_rhs=True,
        )

        return facility_demand, P_solar_to_demand, P_curtailed, unmet_demand

    # ---------------------------
    # FINANCIAL MODELLING
    # ---------------------------
    def setup_financials(
        self,
        model,
        solar_capacity,
        battery_capacity,
        module_area,
        P_solar_to_demand,
        P_dis,
    ):
        solar_cost = model.addVar(name="solar_cost")
        battery_cost_2025 = model.addVar(name="battery_cost")
        battery_replacement_cost_2035 = model.addVar(
            name="battery_replacement_2035_cost"
        )

        model.addConstr(
            solar_cost == solar_capacity * self.module_cost, name="solar_cost_def"
        )
        model.addConstr(
            battery_cost_2025 == battery_capacity * self.battery_cost_pu_2025,
            name="battery_cost_2025_def",
        )
        model.addConstr(
            battery_replacement_cost_2035
            == self.battery_cost_pu_2035
            * battery_capacity
            * (1 + self.real_discount) ** (-self.battery_replacement_year),
            name="battery_replacement_cost_2035_def",
        )

        # Land use
        land_area = model.addVar(name="land_area")
        land_cost = model.addVar(name="land_cost")
        model.addConstr(
            land_area == (module_area / self.gcr) * self.land_adjustment,
            name="land_area_def",
        )
        model.addConstr(
            land_cost == land_area / 10000.0 * self.land_price, name="land_cost_def"
        )

        # LGC Discount
        LGC_discount = model.addVar(name="LGC_discount")
        model.addConstr(
            LGC_discount == gp.quicksum(P_solar_to_demand + P_dis) * self.LGC_rate,
            name="LGC_discount_def",
        )

        # Capex
        initial_capex = model.addVar(name="initial_capex")
        capex = model.addVar(name="capex")
        model.addConstr(
            initial_capex == solar_cost + battery_cost_2025 + land_cost,
            name="initial_capex_def",
        )
        model.addConstr(
            capex
            == initial_capex * (1 + self.sundry_cost)
            + battery_replacement_cost_2035
            - LGC_discount,
            name="capex_def",
        )

        # Annual cashflow & NPV
        annual_cashflow = model.addVar(lb=-GRB.INFINITY, name="annual_cashflow")
        model.addConstr(
            annual_cashflow == self.grid_tarrif * gp.quicksum(P_solar_to_demand + P_dis)
        )

        NPV = model.addVar(lb=-GRB.INFINITY, name="NPV")
        model.addConstr(NPV == 9.193 * annual_cashflow - 0.8884 * capex, name="NPV_def")

        # NPVI = model.addVar(name="NPVI")
        # model.addConstr(NPVI == (9.193 * annual_cashflow - 1.3025 * capex) / (1.3025 * capex), name="NPVI_def")

        return NPV, {
            "battery_capacity": battery_capacity,
            "solar_capacity": solar_capacity,
            "module_area": module_area,
            "land_area": land_area,
            "land_cost": land_cost,
            "battery_cost_2024": battery_cost_2025,
            "battery_cost_2035": battery_replacement_cost_2035,
            "LGC_discount": LGC_discount,
            "capex": capex,
            "NPV": NPV,
            # "NPVI": NPVI,
        }

    # ---------------------------
    # RUN OPTIMISATION
    # ---------------------------
    def run_optimisation(
        self,
    ) -> tuple[gp.Model, None, None] | tuple[gp.Model, pd.DataFrame, pd.DataFrame]:
        model = gp.Model("pv_bess_pasteurisation")

        battery_capacity = model.addVar(
            lb=0.0,
            # ub=self.battery_max_capacity,
            name="battery_capacity",
        )
        solar_capacity = model.addVar(lb=0.0, name="solar_capacity")

        milk_raw, milk_pasteurised, process = self.setup_process(model)
        SOC, P_chg, P_dis = self.setup_battery(model, battery_capacity)

        module_area = model.addVar(name="module_area")
        P_solar = gppd.add_vars(
            model,
            self.data.index,
            name="P_solar",
        )

        model.addConstr(
            module_area == solar_capacity / 1000.0 / self.eta_module,
            name="module_area_def",
        )
        gppd.add_constrs(
            model,
            P_solar,
            GRB.EQUAL,
            self.eta_module
            * self.eta_inverter
            * module_area
            * self.data["panel_irradiation"],
            name="solar_output",
        )

        facility_demand, P_solar_to_demand, P_curtailed, unmet_demand = (
            self.setup_demand_balancing(model, P_solar, P_chg, P_dis, process)
        )
        NPV, solution = self.setup_financials(
            model,
            solar_capacity,
            battery_capacity,
            module_area,
            P_solar_to_demand,
            P_dis,
        )

        model.update()
        if self.run_type == OFFGRID:
            model.setObjective(NPV, GRB.MAXIMIZE)
        else:
            model.setObjective(gp.quicksum(unmet_demand - 1e-3 * NPV), GRB.MINIMIZE)
        model.Params.OutputFlag = 1
        model.Params.NumericFocus = 3
        model.optimize()

        if model.Status in [GRB.Status.INFEASIBLE, GRB.Status.INF_OR_UNBD]:
            return model, None, None

        solution = pd.DataFrame([{k: v.X for k, v in solution.items()}])
        solution["unmet_demand"] = unmet_demand.gppd.X.sum()
        solution["unmet_demand_share"] = (
            solution["unmet_demand"] / facility_demand.gppd.X.sum()
        )
        solution["charged"] = P_chg.gppd.X.sum()
        solution["curtailed"] = P_curtailed.gppd.X.sum()
        solution["discharged"] = P_dis.gppd.X.sum()
        solution["NPVI"] = solution["NPV"] / (1.1116 * solution["capex"])

        experiment_df = pd.concat(
            [
                process.gppd.X.rename("Processed"),
                milk_raw.gppd.X.rename("milk_raw"),
                milk_pasteurised.gppd.X.rename("milk_past"),
                P_solar.gppd.X.rename("P_solar"),
                P_solar_to_demand.gppd.X.rename("P_sol_to_demand"),
                P_curtailed.gppd.X.rename("P_curtailed"),
                P_chg.gppd.X.rename("P_chg"),
                P_dis.gppd.X.rename("P_dis"),
                facility_demand.gppd.X.rename("Demand"),
                SOC.gppd.X.rename("SOC"),
                unmet_demand.gppd.X.rename("unmet"),
            ],
            axis=1,
        )

        return model, solution, experiment_df
