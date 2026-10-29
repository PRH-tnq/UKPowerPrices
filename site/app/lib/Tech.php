<?php
declare(strict_types=1);

namespace Ukpp;

/** Mirrors pipeline/ukpp/projects/normalise.py TECH and rollup.py SOURCE_PRIORITY. */
final class Tech
{
    public const GROUP = [
        'solar_pv' => 'SOLAR', 'solar_thermal' => 'SOLAR', 'wind_onshore' => 'WIND_ON', 'wind_offshore' => 'WIND_OFF',
        'hydro' => 'HYDRO', 'bioenergy' => 'BIO', 'geothermal' => 'GEO', 'marine' => 'MARINE',
        'battery' => 'STORAGE_BATT', 'pumped_hydro' => 'STORAGE_PHS', 'storage_other' => 'STORAGE_OTHER',
        'gas_power' => 'GAS_POWER', 'oil_power' => 'OIL_POWER', 'coal_power' => 'COAL_POWER', 'nuclear' => 'NUCLEAR',
        'oil_field' => 'OIL_FIELD', 'gas_field' => 'GAS_FIELD', 'oil_gas_field' => 'OILGAS_FIELD',
        'lng_export' => 'LNG_EXPORT', 'lng_import' => 'LNG_IMPORT', 'gas_pipeline' => 'GAS_PIPELINE',
        'oil_pipeline' => 'OIL_PIPELINE', 'hydrogen' => 'HYDROGEN', 'other' => 'OTHER',
    ];
    public const LABEL = [
        'SOLAR' => 'Solar', 'WIND_ON' => 'Onshore wind', 'WIND_OFF' => 'Offshore wind', 'HYDRO' => 'Hydro',
        'BIO' => 'Bioenergy', 'GEO' => 'Geothermal', 'MARINE' => 'Marine', 'STORAGE_BATT' => 'Battery storage',
        'STORAGE_PHS' => 'Pumped hydro', 'STORAGE_OTHER' => 'Other storage', 'GAS_POWER' => 'Gas power',
        'OIL_POWER' => 'Oil power', 'COAL_POWER' => 'Coal power', 'NUCLEAR' => 'Nuclear', 'OIL_FIELD' => 'Oil fields',
        'GAS_FIELD' => 'Gas fields', 'OILGAS_FIELD' => 'Oil & gas fields', 'LNG_EXPORT' => 'LNG export',
        'LNG_IMPORT' => 'LNG import', 'GAS_PIPELINE' => 'Gas pipelines', 'OIL_PIPELINE' => 'Oil pipelines',
        'HYDROGEN' => 'Hydrogen', 'OTHER' => 'Other', 'RENEW_ALL' => 'All renewables', 'STORAGE_ALL' => 'All storage',
        'WIND_ALL' => 'All wind', 'FIELDS' => 'Oil & gas fields', 'OIL' => 'Oil reserves', 'GAS' => 'Gas reserves',
    ];
    public const AGGREGATES = ['RENEW_ALL', 'STORAGE_ALL', 'WIND_ALL'];
    public const SOURCE_PRIORITY = ['PAID_1' => 0, 'REPD' => 1, 'EIA860' => 1, 'GEM_GIPT' => 3];

    public static function group(string $tech): string
    {
        return self::GROUP[$tech] ?? 'OTHER';
    }

    public static function priority(string $sourceCode): int
    {
        return self::SOURCE_PRIORITY[$sourceCode] ?? (str_starts_with($sourceCode, 'GEM_') ? 2 : 5);
    }
}
