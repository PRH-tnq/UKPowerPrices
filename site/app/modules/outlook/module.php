<?php
declare(strict_types=1);

use Ukpp\Db;

/*
 * Synthesis: UKPP's forecast beside the PESTEL model and other organisations' forecasts (written by
 * `ukpp outlook`). Third-party values are licensed to the owner and appear only in the signed-in portal.
 * Nothing here changes UKPP's own forecast.
 */

$meta = static function (): ?array {
    try {
        $v = Db::val("SELECT v FROM outlook_meta WHERE k = 'latest'");
    } catch (\Throwable $e) {
        return null;                         // migration 007 not applied yet
    }
    return $v ? (json_decode((string)$v, true) ?: null) : null;
};

return [
    'id' => 'outlook',
    'title' => 'Synthesis',
    'order' => 36,
    'icon' => 'layers',
    'script' => 'outlook.js',
    'api' => [
        // Everything the Synthesis page draws: models, annual values, the synthesis and its settings.
        'latest' => static function () use ($meta): array {
            $m = $meta();
            if (!$m) return ['meta' => null];
            $models = Db::all('SELECT code, name, kind, provider, vintage, basis, in_synthesis, latest, stale, source_file, notes
                               FROM outlook_model ORDER BY FIELD(kind, "actual", "own", "own_overlay", "pestel", "consultant", "market"), provider, vintage DESC');
            $annual = Db::all('SELECT model_code, scenario, YEAR(period_start) y, value_real v, value_raw raw
                               FROM outlook_value WHERE granularity = "A" ORDER BY model_code, scenario, y');
            $syn = Db::all('SELECT * FROM outlook_synthesis ORDER BY year');
            return ['meta' => $m, 'models' => $models, 'annual' => $annual, 'synthesis' => $syn];
        },

        // PESTEL factors and the overlay contribution by category.
        'pestel' => static function () use ($meta): array {
            if (!$meta()) return ['factors' => [], 'effects' => []];
            return ['factors' => Db::all('SELECT category, factor_no, year, factor, trend, lower, likely, upper, weight, captured_by
                                          FROM pestel_factor ORDER BY category, factor_no, year'),
                    'effects' => Db::all('SELECT year, category, effect, share FROM pestel_effect ORDER BY year, category')];
        },

        // For the Forecast page: annual centrals of the other models (latest editions) in the outlook's money.
        'overlay' => static function () use ($meta): array {
            $m = $meta();
            if (!$m) return ['meta' => null, 'models' => [], 'rows' => []];
            $models = Db::all('SELECT code, name, kind, stale FROM outlook_model
                               WHERE latest = 1 AND kind IN ("pestel", "consultant", "market", "own_overlay")');
            $rows = Db::all('SELECT v.model_code, YEAR(v.period_start) y, v.value_real v FROM outlook_value v
                             JOIN outlook_model m ON m.code = v.model_code
                             WHERE m.latest = 1 AND m.kind IN ("pestel", "consultant", "market", "own_overlay")
                               AND v.granularity = "A" AND v.scenario IN ("central", "forward") ORDER BY v.model_code, y');
            $syn = Db::all('SELECT year y, synthesis v FROM outlook_synthesis ORDER BY year');
            // the synthesis counts only when it holds at least one forecast besides UKPP's own
            $outside = (int) Db::val('SELECT COUNT(*) FROM outlook_model WHERE in_synthesis = 1 AND latest = 1 AND code NOT LIKE "UKPP%"');
            return ['meta' => ['ref_year' => $m['ref_year'] ?? null, 'status' => $m['status'] ?? '',
                               'max_age_months' => $m['max_age_months'] ?? 12],
                    'models' => $models, 'rows' => $rows, 'synthesis' => $outside > 0 ? $syn : [], 'outside' => $outside];
        },
    ],
];
