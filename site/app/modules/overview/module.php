<?php
declare(strict_types=1);

use Ukpp\Db;
use Ukpp\Series;

$kpi = static function (string $code): ?array {
    $m = Series::byCode($code);
    if (!$m) return null;
    $rows = Db::all('SELECT obs_date, value FROM observation_daily WHERE series_id = ? ORDER BY obs_date DESC LIMIT 400',
        [$m['id']]);
    if (!$rows) return null;
    $rows = array_reverse($rows);
    $last = end($rows);
    $lastDate = $last['obs_date'];
    $avg = static function (array $rows, string $since): ?float {
        $v = array_map(static fn($r) => (float)$r['value'], array_filter($rows, static fn($r) => $r['obs_date'] > $since));
        return $v ? array_sum($v) / count($v) : null;
    };
    $d7 = gmdate('Y-m-d', strtotime("$lastDate -7 days"));
    $d30 = gmdate('Y-m-d', strtotime("$lastDate -30 days"));
    $d60 = gmdate('Y-m-d', strtotime("$lastDate -60 days"));
    $prev30 = array_filter($rows, static fn($r) => $r['obs_date'] > $d60 && $r['obs_date'] <= $d30);
    $prevAvg = $prev30 ? array_sum(array_map(static fn($r) => (float)$r['value'], $prev30)) / count($prev30) : null;
    $avg30 = $avg($rows, $d30);
    $yearAgo = gmdate('Y-m-d', strtotime("$lastDate -1 year"));
    $ya = Db::one('SELECT value FROM observation_daily WHERE series_id = ? AND obs_date <= ? ORDER BY obs_date DESC LIMIT 1',
        [$m['id'], $yearAgo]);
    return [
        'id' => $m['id'], 'code' => $m['code'], 'name' => $m['name'], 'unit' => $m['unit'],
        'last' => (float)$last['value'], 'last_date' => $lastDate,
        'avg7' => $avg($rows, $d7), 'avg30' => $avg30,
        'chg30_pct' => ($avg30 !== null && $prevAvg) ? 100 * ($avg30 / $prevAvg - 1) : null,
        'year_ago' => $ya ? (float)$ya['value'] : null,
        'spark' => array_map(static fn($r) => [$r['obs_date'], (float)$r['value']], array_slice($rows, -120)),
    ];
};

return [
    'id' => 'overview',
    'title' => 'Overview',
    'order' => 10,
    'icon' => 'home',
    'script' => 'overview.js',
    'api' => [
        // Things to do (World Bank outlook due, stale editions, missing keys): worked out at each Update
        'reminders' => static function (): array {
            try {
                $v = Db::val("SELECT v FROM outlook_meta WHERE k = 'latest'");
            } catch (\Throwable $e) {
                return [];
            }
            $m = $v ? json_decode((string)$v, true) : null;
            return array_values(($m['reminders'] ?? []) ?: []);
        },
        'kpis' => static function () use ($kpi): array {
            $codes = ['UK.POWER.MID.BASE', 'UK.POWER.MID.PEAK', 'UK.GAS.SAP', 'OIL.BRENT', 'UK.WX.WINDPOWER',
                      'UK.GEN.SHARE.WIND', 'EU.CARBON.EUA', 'UK.CARBON.UKA', 'UK.POWER.SPARK.CLEAN'];
            $out = [];
            foreach ($codes as $c) {
                if ($k = $kpi($c)) $out[] = $k;
            }
            return $out;
        },
        // Forecasting-test verdicts from the latest run: series whose past improves the price forecast.
        'drivers' => static function (): array {
            $run = Db::one("SELECT id, started_at, summary FROM analysis_run WHERE kind='correlation_scan' AND status='ok'
                            ORDER BY started_at DESC LIMIT 1");
            if (!$run) return ['run' => null, 'rows' => [], 'counts' => []];
            $rows = Db::all("SELECT g.feature_series_id, s.code, s.name, s.category, g.freq, g.best_lag, g.coef_sum,
                                    g.q_value, g.oos_r2, g.oos_p, g.verdict
                             FROM granger_result g JOIN series s ON s.id = g.feature_series_id
                             WHERE g.run_id = ? AND g.verdict IN ('predictive','short history','in-sample only')
                             ORDER BY FIELD(g.verdict, 'predictive', 'short history', 'in-sample only'),
                                      g.oos_r2 IS NULL, g.oos_r2 DESC, g.q_value
                             LIMIT 12", [$run['id']]);
            // the same price in another unit is not a second driver
            $sameAs = ['UK.GAS.SAP.GBPMWH' => 'UK.GAS.SAP'];
            $codes = array_column($rows, 'code');
            $rows = array_values(array_filter($rows, static fn($r) => !isset($sameAs[$r['code']]) || !in_array($sameAs[$r['code']], $codes, true)));
            $counts = Db::all('SELECT verdict v, COUNT(*) n FROM granger_result WHERE run_id = ? AND verdict IS NOT NULL GROUP BY verdict', [$run['id']]);
            return ['run' => $run, 'rows' => array_slice($rows, 0, 8), 'counts' => array_column($counts, 'n', 'v')];
        },
    ],
];
