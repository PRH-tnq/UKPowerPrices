<?php
declare(strict_types=1);

use Ukpp\Db;
use Ukpp\Http;
use Ukpp\HttpError;

$scenarios = ['central', 'low_gas', 'high_gas', 'slow_build', 'fast_build', 'model_only'];

$latestRun = static function (): ?array {
    $id = Http::int('run');
    $sql = "SELECT id, started_at, summary, params_json FROM analysis_run WHERE kind = 'forecast' AND status = 'ok'";
    return $id ? Db::one("$sql AND id = ?", [$id]) : Db::one("$sql ORDER BY started_at DESC LIMIT 1");
};

return [
    'id' => 'forecast',
    'title' => 'Forecast',
    'order' => 35,
    'icon' => 'trend',
    'script' => 'forecast.js',
    'api' => [
        // The latest run: summary, assumptions, the horizon available and out-of-sample skill.
        'latest' => static function () use ($latestRun, $scenarios): array {
            $run = $latestRun();
            if (!$run) return ['run' => null];
            $p = json_decode((string)$run['params_json'], true) ?: [];
            $range = Db::one('SELECT MIN(target_date) first, MAX(target_date) last FROM forecast_point WHERE run_id = ?', [$run['id']]);
            $skill = Db::all('SELECT model, horizon_days, n, mae, mae_naive, skill, coverage80 FROM forecast_skill
                              WHERE run_id = ? ORDER BY model DESC, horizon_days', [$run['id']]);
            $runs = Db::all("SELECT id, started_at FROM analysis_run WHERE kind = 'forecast' AND status = 'ok'
                             ORDER BY started_at DESC LIMIT 10");
            // the ledger: published forecasts scored against outturn, pooled over runs (weighted by days scored)
            try {
                $ledger = Db::all('SELECT scenario, bucket, bucket_order, COUNT(DISTINCT run_id) runs, SUM(n) n,
                                          SUM(mae * n) / SUM(n) mae, SUM(bias * n) / SUM(n) bias,
                                          SUM(coverage * n) / SUM(n) coverage, SUM(mae_naive * n) / SUM(n) mae_naive,
                                          MIN(as_of) first_as_of, MAX(as_of) last_as_of
                                   FROM forecast_ledger GROUP BY scenario, bucket, bucket_order ORDER BY bucket_order, scenario');
            } catch (\Throwable $e) { $ledger = []; }
            // published 1, 7 and 30-day forecasts against outcomes, last 400 days (one row per run and horizon)
            try {
                $hits = Db::all('SELECT h, as_of, target_date, p10, p50, p90, actual, naive FROM forecast_hit
                                 WHERE target_date >= DATE_SUB(CURDATE(), INTERVAL 400 DAY) ORDER BY h, target_date');
            } catch (\Throwable $e) { $hits = []; }
            // outside forecasters' editions scored against outturn, beside UKPP's model on the same date
            try {
                $accuracy = Db::all('SELECT provider, vintage, period_start, granularity, months_ahead, forecast, ukpp, actual, ref_year
                                     FROM outlook_accuracy ORDER BY provider, vintage, period_start');
            } catch (\Throwable $e) { $accuracy = []; }
            return ['run' => ['id' => (int)$run['id'], 'started_at' => $run['started_at'], 'summary' => $run['summary'],
                              'as_of' => $p['as_of'] ?? null, 'demand_growth' => $p['demand_growth'] ?? null,
                              'blend_days' => $p['blend_days'] ?? null, 'fundamentals' => $p['fundamentals'] ?? null,
                              'lowcarbon_ceiling' => $p['lowcarbon_ceiling'] ?? null,
                              'capacity' => $p['capacity_assumptions'] ?? null,
                              'lc_profiles' => $p['lc_profiles'] ?? null, 'lc_profiles_start' => $p['lc_profiles_start'] ?? null,
                              'pestel' => $p['pestel'] ?? null, 'data_health' => $p['data_health'] ?? null,
                              'money' => $p['money'] ?? null, 'horizon_years' => $p['horizon_years'] ?? null,
                              'long_model' => $p['long_model'] ?? 'monthly', 'hourly' => $p['hourly'] ?? null,
                              'gas_anchor' => $p['gas_anchor'] ?? null, 'carbon' => $p['carbon'] ?? null,
                              'demand' => $p['demand'] ?? null, 'weather_forecast' => $p['weather_forecast'] ?? null],
                    'range' => $range, 'skill' => $skill, 'runs' => $runs, 'scenarios' => $scenarios, 'ledger' => $ledger,
                    'hits' => $hits, 'accuracy' => $accuracy];
        },

        // ONS CPI by month and the money year of the model, for the real / nominal switch (App.money).
        'cpi' => static function () use ($latestRun): array {
            $run = $latestRun();
            $p = $run ? (json_decode((string)$run['params_json'], true) ?: []) : [];
            $sid = (int)Db::val("SELECT id FROM series WHERE code = 'UK.CPI.D7BT'");
            $rows = $sid ? Db::all('SELECT DATE_FORMAT(obs_date, "%Y-%m") m, value v FROM observation_daily
                                    WHERE series_id = ? ORDER BY obs_date', [$sid]) : [];
            $g = 0.02;
            try {
                $mv = Db::val("SELECT v FROM outlook_meta WHERE k = 'latest'");
                $mm = $mv ? json_decode((string)$mv, true) : null;
                if ($mm && isset($mm['future_inflation'])) $g = (float)$mm['future_inflation'];
            } catch (\Throwable $e) { /* outlook not set up */ }
            return ['ref_year' => (int)substr((string)($p['as_of'] ?? gmdate('Y-m-d')), 0, 4), 'future_inflation' => $g,
                    'cpi' => array_map(static fn($r) => [$r['m'], (float)$r['v']], $rows)];
        },

        // Actual prices before the forecast and the forecast band to the chosen end date.
        'series' => static function () use ($latestRun, $scenarios): array {
            $run = $latestRun();
            if (!$run) throw new HttpError('no forecast run yet', 404);
            $scenario = Http::oneOf('scenario', $scenarios, 'central');
            $to = Http::date('to') ?? gmdate('Y-m-d', strtotime('+2 years'));
            $histDays = Http::int('history_days', 730, 30, 4000);
            $target = (int)Db::val("SELECT id FROM series WHERE code = 'UK.POWER.MID.BASE'");
            $p = json_decode((string)$run['params_json'], true) ?: [];
            $asOf = $p['as_of'] ?? gmdate('Y-m-d');
            $hist = Db::all('SELECT obs_date d, value v FROM observation_daily WHERE series_id = ? AND obs_date > ? AND obs_date <= ?
                             ORDER BY obs_date', [$target, gmdate('Y-m-d', strtotime("$asOf -$histDays days")), $asOf]);
            $pts = Db::all('SELECT target_date d, p10, p50, p90, w_short FROM forecast_point
                            WHERE run_id = ? AND scenario = ? AND target_date <= ? ORDER BY target_date',
                           [$run['id'], $scenario, $to]);
            $others = Db::all('SELECT scenario, DATE_FORMAT(target_date, "%Y-%m-01") m, AVG(p50) p50 FROM forecast_point
                               WHERE run_id = ? AND target_date <= ? GROUP BY scenario, m ORDER BY m', [$run['id'], $to]);
            return ['as_of' => $asOf, 'scenario' => $scenario, 'to' => $to,
                    'history' => array_map(static fn($r) => [$r['d'], round((float)$r['v'], 2)], $hist),
                    'forecast' => array_map(static fn($r) => [$r['d'], (float)$r['p10'], (float)$r['p50'], (float)$r['p90'], (float)$r['w_short']], $pts),
                    'scenario_months' => $others];
        },

        // Past predictions: what the model would have forecast for recent dates with only the data known then
        // (pipeline forecast/hindcast.py), from the latest run that has them. short = days ahead, daily, nominal
        // money; long = months ahead, monthly, real money of that run's as-of year.
        'hindcast' => static function () use ($latestRun): array {
            $run = $latestRun();
            if (!$run) throw new HttpError('no forecast run yet', 404);
            try {
                $rid = (int)Db::val('SELECT run_id FROM forecast_hindcast WHERE run_id = ? LIMIT 1', [$run['id']])
                    ?: (int)Db::val('SELECT MAX(run_id) FROM forecast_hindcast');
            } catch (\Throwable $e) { $rid = 0; }
            if (!$rid) return ['run_id' => null, 'as_of' => null, 'rows' => []];
            $r = Db::one('SELECT params_json FROM analysis_run WHERE id = ?', [$rid]);
            $p = json_decode((string)($r['params_json'] ?? ''), true) ?: [];
            $rows = Db::all('SELECT model, h, target_date d, p10, p50, p90, actual, naive, money FROM forecast_hindcast
                             WHERE run_id = ? ORDER BY model, h, target_date', [$rid]);
            $num = static fn($v) => $v === null ? null : (float)$v;
            return ['run_id' => $rid, 'as_of' => $p['as_of'] ?? null,
                    'rows' => array_map(static fn($x) => [$x['model'], (int)$x['h'], $x['d'], $num($x['p10']), (float)$x['p50'],
                                                          $num($x['p90']), (float)$x['actual'], $num($x['naive']), $x['money']], $rows)];
        },

        // Monthly averages and the driver assumptions behind them.
        'monthly' => static function () use ($latestRun, $scenarios): array {
            $run = $latestRun();
            if (!$run) throw new HttpError('no forecast run yet', 404);
            $scenario = Http::oneOf('scenario', $scenarios, 'central');
            $to = Http::date('to') ?? gmdate('Y-m-d', strtotime('+2 years'));
            $rows = Db::all('SELECT DATE_FORMAT(f.target_date, "%Y-%m-01") month, AVG(f.p10) p10, AVG(f.p50) p50, AVG(f.p90) p90,
                                    MAX(d.gas_p50) gas_p50, MAX(d.lowcarbon) lowcarbon, MAX(d.wind_gw) wind_gw,
                                    MAX(d.solar_gw) solar_gw, MAX(d.nuclear_gw) nuclear_gw, MAX(d.pestel_adj) pestel_adj,
                                    MAX(d.surplus_share) surplus_share, MAX(d.lowcarbon_served) lowcarbon_served
                             FROM forecast_point f
                             LEFT JOIN forecast_driver d ON d.run_id = f.run_id AND d.scenario = f.scenario
                                  AND d.month = DATE_FORMAT(f.target_date, "%Y-%m-01")
                             WHERE f.run_id = ? AND f.scenario = ? AND f.target_date <= ?
                             GROUP BY month ORDER BY month', [$run['id'], $scenario, $to]);
            $annual = Db::all('SELECT scenario, YEAR(target_date) y, AVG(p50) p50 FROM forecast_point
                               WHERE run_id = ? AND target_date <= ? GROUP BY scenario, y ORDER BY y', [$run['id'], $to]);
            return ['rows' => $rows, 'annual' => $annual];
        },

        // Recent labelled news that bears on GB power prices.
        'news' => static function (): array {
            $days = Http::int('days', 30, 1, 365);
            $rows = Db::all('SELECT pub_date, title, source, url, category, direction, magnitude, confidence, relevance, horizon, reasoning
                             FROM news_item WHERE pub_date >= DATE_SUB(CURDATE(), INTERVAL ? DAY) AND relevance >= 2
                             ORDER BY pub_date DESC, relevance * magnitude DESC LIMIT 60', [$days]);
            $mix = Db::all('SELECT category, COUNT(*) n, SUM(direction * magnitude) net FROM news_item
                            WHERE pub_date >= DATE_SUB(CURDATE(), INTERVAL ? DAY) AND relevance >= 1
                            GROUP BY category ORDER BY n DESC', [$days]);
            return ['rows' => $rows, 'mix' => $mix];
        },
    ],
];
