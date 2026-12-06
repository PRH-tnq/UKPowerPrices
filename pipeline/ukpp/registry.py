"""Catalogue of data sources and series definitions.

Fetchers and loaders call `define_series(...)` for every series they write;
the definitions are persisted in the lake (series.parquet) and synced to the
`series` table. Adding a new data feed = add a SOURCE row + a fetcher module.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, field

from .ids import series_id

# ---------------------------------------------------------------- sources
# id values are permanent; never renumber. 90+ reserved for derived/paid.
SOURCES = [
    dict(id=1, code="ELEXON", name="Elexon BMRS Insights Solution API", publisher="Elexon",
         url="https://data.elexon.co.uk/bmrs/api/v1", licence="BMRS Data Licence",
         attribution="Contains BMRS data © Elexon Limited copyright and database right", access_kind="api"),
    dict(id=2, code="FRED", name="FRED (EIA, IMF and Fed series)", publisher="Federal Reserve Bank of St. Louis",
         url="https://fred.stlouisfed.org", licence="Public domain (US EIA/IMF source data)",
         attribution="Source: U.S. EIA, IMF, Board of Governors via FRED", access_kind="api"),
    dict(id=3, code="EIA", name="EIA Open Data API v2", publisher="U.S. Energy Information Administration",
         url="https://api.eia.gov/v2", licence="Public domain", attribution="Source: U.S. EIA", access_kind="api"),
    dict(id=4, code="OPENMETEO", name="Open-Meteo historical weather (ERA5)", publisher="Open-Meteo / ECMWF Copernicus",
         url="https://open-meteo.com", licence="CC BY 4.0",
         attribution="Weather data by Open-Meteo.com (ERA5, Copernicus)", access_kind="api"),
    dict(id=5, code="NGT_SAP", name="GB gas System Average Price", publisher="National Gas Transmission / ONS",
         url="https://www.ons.gov.uk/economy/economicoutputandproductivity/output/datasets/systemaveragepricesapofgas",
         licence="OGL v3", attribution="Source: National Gas Transmission, ONS", access_kind="file"),
    dict(id=6, code="REPD", name="Renewable Energy Planning Database", publisher="DESNZ",
         url="https://www.gov.uk/government/publications/renewable-energy-planning-database-quarterly-extract",
         licence="OGL v3", attribution="Contains public sector information licensed under the Open Government Licence v3.0 (DESNZ REPD)",
         access_kind="file"),
    dict(id=7, code="GEM_SOLAR", name="Global Solar Power Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-solar-power-tracker/", licence="CC BY 4.0",
         attribution="Global Solar Power Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=8, code="GEM_WIND", name="Global Wind Power Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-wind-power-tracker/", licence="CC BY 4.0",
         attribution="Global Wind Power Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=9, code="GEM_GOGET", name="Global Oil and Gas Extraction Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-oil-gas-extraction-tracker/", licence="CC BY 4.0",
         attribution="Global Oil and Gas Extraction Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=10, code="GEM_GOGPT", name="Global Oil and Gas Plant Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-oil-gas-plant-tracker/", licence="CC BY 4.0",
         attribution="Global Oil and Gas Plant Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=11, code="GEM_HYDRO", name="Global Hydropower Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-hydropower-tracker/", licence="CC BY 4.0",
         attribution="Global Hydropower Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=12, code="GEM_GGIT", name="Global Gas Infrastructure Tracker (LNG, pipelines)", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-gas-infrastructure-tracker/", licence="CC BY 4.0",
         attribution="Global Gas Infrastructure Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=13, code="GEM_GIPT", name="Global Integrated Power Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-integrated-power-tracker/", licence="CC BY 4.0",
         attribution="Global Integrated Power Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=14, code="GEM_BIO", name="Global Bioenergy Power Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-bioenergy-power-tracker/", licence="CC BY 4.0",
         attribution="Global Bioenergy Power Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=15, code="GEM_GEO", name="Global Geothermal Power Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-geothermal-power-tracker/", licence="CC BY 4.0",
         attribution="Global Geothermal Power Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=16, code="GEM_NUCLEAR", name="Global Nuclear Power Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-nuclear-power-tracker/", licence="CC BY 4.0",
         attribution="Global Nuclear Power Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=17, code="GEM_COAL", name="Global Coal Plant Tracker", publisher="Global Energy Monitor",
         url="https://globalenergymonitor.org/projects/global-coal-plant-tracker/", licence="CC BY 4.0",
         attribution="Global Coal Plant Tracker, Global Energy Monitor", access_kind="file"),
    dict(id=18, code="EIA860", name="EIA-860 Annual Electric Generator Report", publisher="U.S. EIA",
         url="https://www.eia.gov/electricity/data/eia860/", licence="Public domain",
         attribution="Source: U.S. EIA Form EIA-860", access_kind="file"),
    dict(id=19, code="EI_SR", name="Statistical Review of World Energy", publisher="Energy Institute",
         url="https://www.energyinst.org/statistical-review", licence="EI terms (free with attribution)",
         attribution="Energy Institute Statistical Review of World Energy", access_kind="file"),
    dict(id=20, code="OPEC_ASB", name="OPEC Annual Statistical Bulletin", publisher="OPEC",
         url="https://asb.opec.org", licence="OPEC terms", attribution="Source: OPEC Annual Statistical Bulletin",
         access_kind="file"),
    dict(id=21, code="MANUAL", name="Manually supplied series", publisher="various", url=None,
         licence="see file notes", attribution=None, access_kind="manual"),
    dict(id=22, code="OFGEM", name="Ofgem energy price cap", publisher="Ofgem",
         url="https://www.ofgem.gov.uk/energy-price-cap", licence="OGL v3",
         attribution="Source: Ofgem", access_kind="manual"),
    dict(id=23, code="ECB", name="ECB euro foreign exchange reference rates", publisher="European Central Bank",
         url="https://data.ecb.europa.eu/data/datasets/EXR", licence="ECB data reuse policy (free, attribution)",
         attribution="Source: European Central Bank", access_kind="api"),
    dict(id=24, code="WB_PINK", name="World Bank Commodity Price Data (Pink Sheet)", publisher="World Bank",
         url="https://www.worldbank.org/en/research/commodity-markets", licence="CC BY 4.0",
         attribution="World Bank Commodity Price Data (The Pink Sheet)", access_kind="file"),
    dict(id=25, code="NGT", name="National Gas Transmission Data Portal (REST API)", publisher="National Gas Transmission",
         url="https://data.nationalgas.com", licence="National Gas data portal terms (free, attribution)",
         attribution="Source: National Gas Transmission Data Portal", access_kind="api"),
    dict(id=26, code="NESO", name="NESO Data Portal: historic demand data", publisher="National Energy System Operator",
         url="https://www.neso.energy/data-portal/historic-demand-data", licence="NESO Open Data Licence",
         attribution="Supported by National Energy SO Open Data", access_kind="api"),
    dict(id=27, code="ENTSOE", name="ENTSO-E Transparency Platform: day-ahead prices", publisher="ENTSO-E",
         url="https://transparency.entsoe.eu", licence="ENTSO-E Transparency Platform terms (free, attribution)",
         attribution="Source: ENTSO-E Transparency Platform", access_kind="api"),
    dict(id=28, code="GIE_AGSI", name="GIE AGSI+ gas storage transparency", publisher="Gas Infrastructure Europe",
         url="https://agsi.gie.eu", licence="GIE AGSI+ terms (free, attribution)",
         attribution="Source: GIE AGSI+", access_kind="api"),
    dict(id=29, code="NEWS", name="Energy news, labelled for GB power impact by the UKPP model", publisher="RSS feeds, energy web pages, Guardian, GDELT, OilForecast archive",
         url=None, licence="headlines and links only; articles remain the publishers' copyright",
         attribution="News: New York Times Article Search API and publisher RSS feeds; labels by the UKPP model (AI-assisted news scoring)",
         access_kind="api"),
    dict(id=30, code="ONS", name="ONS consumer price inflation (CPI index D7BT)", publisher="Office for National Statistics",
         url="https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23", licence="OGL v3",
         attribution="Source: Office for National Statistics", access_kind="api"),
    dict(id=31, code="OUTLOOK", name="Third-party price outlooks and PESTEL factors", publisher="Aurora, Cornwall Insight, Bloomberg, own PESTEL model",
         url=None, licence="licensed to the client: do not redistribute", attribution=None, access_kind="manual",
         notes="Imported from local files by `ukpp outlook`; never committed to git"),
    dict(id=32, code="DESNZ", name="DESNZ solar photovoltaics deployment (Energy Trends 6.3)",
         publisher="Department for Energy Security and Net Zero",
         url="https://www.gov.uk/government/statistics/solar-photovoltaics-deployment", licence="OGL v3",
         attribution="Source: Department for Energy Security and Net Zero", access_kind="api"),
    dict(id=33, code="NESO_FES", name="NESO Future Energy Scenarios: electricity demand (ED1)",
         publisher="National Energy System Operator", url="https://www.neso.energy/publications/future-energy-scenarios-fes",
         licence="NESO Open Data Licence", attribution="Supported by National Energy SO Open Data", access_kind="api",
         notes="Projections by pathway; stored as a table, not a series"),
    dict(id=34, code="DUKES", name="DESNZ DUKES 5.11: power stations in the United Kingdom",
         publisher="Department for Energy Security and Net Zero",
         url="https://www.gov.uk/government/statistics/electricity-chapter-5-digest-of-united-kingdom-energy-statistics-dukes",
         licence="OGL v3", attribution="Source: Department for Energy Security and Net Zero (DUKES)", access_kind="file",
         notes="Gas and oil stations of the major power producers, and closures since 2015; annual, end of July"),
    dict(id=35, code="IEA_WEO", name="IEA World Energy Outlook, Annex A free dataset (World)",
         publisher="International Energy Agency", url="https://www.iea.org/reports/world-energy-outlook-2026",
         licence="IEA free dataset; attribution required", attribution="Source: IEA, World Energy Outlook", access_kind="file",
         notes="World projections by scenario (CPS, STEPS, NZE) to 2050; stored as a table, not a series; report context only"),
    dict(id=36, code="ENERGY_CHARTS", name="Energy-Charts (day-ahead prices without an ENTSO-E token; French nuclear output)",
         publisher="Fraunhofer ISE (data: ENTSO-E, Bundesnetzagentur | SMARD.de)", url="https://api.energy-charts.info",
         licence="CC BY 4.0", attribution="Energy-Charts.info, Fraunhofer ISE; data Bundesnetzagentur | SMARD.de (CC BY 4.0)",
         access_kind="api"),
    dict(id=37, code="LCCC", name="LCCC forecast market reference prices (quarter-ahead forward GB baseload)",
         publisher="Low Carbon Contracts Company", url="https://dp.lowcarboncontracts.uk/dataset/forecast-imrp",
         licence="Open Government Licence v3.0", attribution="Contains public sector information licensed under the Open Government Licence v3.0 (LCCC)",
         access_kind="api"),
    dict(id=38, code="SMART_ENERGY", name="Smart Energy market desk: GB power and NBP gas forward prices (SEFE settlements)",
         publisher="Smart Energy Company (data: SEFE Energy Daily Energy Report)", url="https://www.smart-energy.uk/market-desk",
         licence="All rights reserved - read once a day from the public page for private research; not republished",
         attribution="Smart Energy Company market desk; prices from the SEFE Energy Daily Energy Report", access_kind="file"),
    dict(id=39, code="DESNZ_EEP", name="DESNZ Energy and Emissions Projections, Annex M: power, gas and carbon price paths",
         publisher="Department for Energy Security and Net Zero",
         url="https://www.gov.uk/government/collections/energy-and-emissions-projections",
         licence="Open Government Licence v3.0", attribution="Contains public sector information licensed under the Open Government Licence v3.0 (DESNZ)",
         access_kind="api"),
    dict(id=90, code="DERIVED", name="Derived by UKPP pipeline", publisher="UKPP", url=None,
         licence="derived", attribution=None, access_kind="derived"),
    dict(id=91, code="PAID_1", name="Commercial project feed (reserved)", publisher="TBC", url=None,
         licence="commercial — do not redistribute", attribution=None, access_kind="paid",
         notes="Reserved for a future Rystad / Wood Mackenzie / GlobalData import"),
]
SOURCE_ID = {s["code"]: s["id"] for s in SOURCES}


# ---------------------------------------------------------------- series
@dataclass
class SeriesDef:
    code: str
    name: str
    category: str
    unit: str
    source: str
    native_freq: str = "D"
    region_code: str | None = None
    agg_method: str = "mean"
    fill_method: str = "none"
    is_target: int = 0
    tags: str | None = None
    description: str | None = None
    id: int = field(init=False)

    def __post_init__(self):
        self.code = self.code.upper()
        self.id = series_id(self.code)

    def row(self) -> dict:
        d = asdict(self)
        d["source_id"] = SOURCE_ID[d.pop("source")]
        return d


_REGISTRY: dict[str, SeriesDef] = {}


def define_series(code: str, name: str, category: str, unit: str, source: str, **kw) -> SeriesDef:
    sd = SeriesDef(code=code, name=name, category=category, unit=unit, source=source, **kw)
    existing = _REGISTRY.get(sd.code)
    if existing is None:
        for other in _REGISTRY.values():
            if other.id == sd.id:
                raise RuntimeError(f"series id collision: {sd.code} vs {other.code}; rename one")
    _REGISTRY[sd.code] = sd
    return sd


def registered() -> list[SeriesDef]:
    return list(_REGISTRY.values())


def get(code: str) -> SeriesDef | None:
    return _REGISTRY.get(code.upper())


# Static definitions for the fixed price/fundamental series.
def _static():
    E = "ELEXON"
    t = dict(region_code="GBR")
    define_series("UK.POWER.MID.BASE", "GB power — daily baseload (market index, mean of half-hours)", "power_price",
                  "GBP/MWh", E, is_target=1, **t,
                  description="Mean of the half-hourly Market Index Price; each half-hour is the volume-weighted price across APX/EPEX and N2EX. Days with fewer than 40 periods are left blank.")
    define_series("UK.POWER.MID.PEAK", "GB power — peak (SP15-38, 07:00-19:00, weekdays)", "power_price",
                  "GBP/MWh", E, is_target=1, fill_method="ffill_limited", **t)
    define_series("UK.POWER.MID.OFFPEAK", "GB power — off-peak", "power_price", "GBP/MWh", E, **t)
    define_series("UK.POWER.MID.MAX", "GB power — daily max half-hour price", "power_price", "GBP/MWh", E, agg_method="max", **t)
    define_series("UK.POWER.MID.MIN", "GB power — daily min half-hour price", "power_price", "GBP/MWh", E, agg_method="min", **t)
    define_series("UK.POWER.MID.STD", "GB power — intraday price volatility (std dev)", "power_price", "GBP/MWh", E, **t)
    define_series("UK.POWER.MID.NEGHH", "GB power — half-hours with negative price", "power_price", "count", E, agg_method="sum", **t)
    define_series("UK.POWER.MID.VOLUME", "GB power — market index traded volume", "power_volume", "MWh", E, agg_method="sum", **t)
    define_series("UK.POWER.SSP.MEAN", "GB imbalance — system sell price (daily mean)", "power_price", "GBP/MWh", E, **t)
    define_series("UK.POWER.SBP.MEAN", "GB imbalance — system buy price (daily mean)", "power_price", "GBP/MWh", E, **t)
    define_series("UK.DEMAND.INDO", "GB initial national demand outturn (daily mean)", "demand", "MW", E, **t)
    define_series("UK.TEMP.ELEXON", "GB temperature (Elexon TEMP, daily)", "weather", "degC", E, **t)
    define_series("UK.GEN.TOTAL", "GB transmission generation — total", "generation", "GWh", E, agg_method="sum", **t)
    define_series("UK.GEN.SHARE.WIND", "GB generation share — wind", "generation", "%", E, **t)
    define_series("UK.GEN.SHARE.GAS", "GB generation share — gas (CCGT+OCGT)", "generation", "%", E, **t)
    define_series("UK.GEN.INTERCONNECT.NET", "GB net interconnector imports", "generation", "GWh", E, agg_method="sum", **t)

    w = dict(fill_method="ffill_limited")
    # Daily oil & gas spots come from the EIA API (FRED republishes the same EIA series and is
    # used only as a fallback when no EIA key is configured).
    define_series("OIL.BRENT", "Brent crude spot (FOB)", "oil_price", "USD/bbl", "EIA", region_code="GLOBAL", **w)
    define_series("OIL.WTI", "WTI crude spot (Cushing)", "oil_price", "USD/bbl", "EIA", region_code="USA", **w)
    define_series("GAS.HENRYHUB", "Henry Hub natural gas spot", "gas_price", "USD/MMBtu", "EIA", region_code="USA", **w)
    define_series("FX.GBPUSD", "US dollars per pound sterling", "fx", "USD/GBP", "ECB", **w,
                  description="Derived from ECB reference rates: (USD per EUR) / (GBP per EUR). From 1999.")
    define_series("FX.USDEUR", "US dollars per euro", "fx", "USD/EUR", "ECB", **w)
    define_series("FX.GBPEUR", "Pounds sterling per euro", "fx", "GBP/EUR", "ECB", **w)
    m = dict(native_freq="M", fill_method="ffill")
    define_series("UK.CPI.D7BT", "UK consumer prices index (CPI, 2015=100)", "macro", "index", "ONS", region_code="GBR", **m,
                  description="ONS series D7BT, monthly. Used to put price forecasts made in different years' money on one basis.")
    define_series("UK.DESNZ.SOLAR.CAP", "UK solar PV capacity, all sizes (DESNZ)", "capacity_gb", "MW", "DESNZ",
                  region_code="GBR", **m,
                  description="Cumulative installed solar PV capacity including rooftops (Energy Trends 6.3), monthly.")
    P = "WB_PINK"
    define_series("GAS.EUROPE.IMF", "European natural gas (World Bank Pink Sheet, monthly)", "gas_price", "USD/MMBtu", P, region_code="EUROPE", **m)
    define_series("GAS.JAPAN_LNG.IMF", "Japan LNG (World Bank Pink Sheet, monthly)", "gas_price", "USD/MMBtu", P, region_code="JPN", **m)
    define_series("COAL.AUSTRALIA.IMF", "Australian thermal coal (World Bank Pink Sheet, monthly)", "coal_price", "USD/t", P, region_code="AUS", **m)
    define_series("COAL.SOUTHAFRICA.WB", "South African thermal coal (World Bank Pink Sheet, monthly)", "coal_price", "USD/t", P, region_code="ZAF", **m)
    define_series("GAS.US.WB", "US natural gas (World Bank Pink Sheet, monthly)", "gas_price", "USD/MMBtu", P, region_code="USA", **m)

    O = "OPENMETEO"
    define_series("UK.WX.TEMP", "GB population-weighted mean temperature", "weather", "degC", O, **t)
    define_series("UK.WX.HDD", "GB heating degree days (base 15.5°C)", "weather", "degree-days", O, agg_method="sum", **t)
    define_series("UK.WX.WIND100", "GB offshore-cluster wind speed at 100 m", "weather", "m/s", O, **t)
    define_series("UK.WX.WINDPOWER", "GB wind power index (cubic, capped)", "weather", "index", O, **t,
                  description="Mean of min(v,13)^3/13^3 over hours — a proxy for wind capacity factor.")
    define_series("UK.WX.SOLAR", "GB shortwave radiation (daily sum)", "weather", "MJ/m2", O, agg_method="sum", **t)

    D = "DERIVED"
    define_series("OIL.BRENT.GBP", "Brent crude in sterling", "oil_price", "GBP/bbl", D, region_code="GLOBAL", **w)
    define_series("UK.GAS.SAP.GBPMWH", "GB gas SAP converted to GBP/MWh(th)", "gas_price", "GBP/MWh", D, **t)
    define_series("UK.POWER.SPARK.CLEAN", "GB clean spark spread (baseload, 50% eff.)", "derived", "GBP/MWh", D, **t,
                  description="Power - gas/0.5 - 0.365 tCO2/MWh x carbon (UKA, else EUA in GBP)")


_static()
