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
        'kpis' => static function () use ($kpi): array {
            $codes = ['UK.POWER.MID.BASE', 'UK.POWER.MID.PEAK', 'UK.GAS.SAP', 'OIL.BRENT', 'UK.WX.WINDPOWER',
                      'UK.GEN.SHARE.WIND', 'EU.CARBON.EUA', 'UK.CARBON.UKA', 'UK.POWER.SPARK.CLEAN'];
            $out = [];
            foreach ($codes as $c) {
                if ($k = $kpi($c)) $out[] = $k;
            }
            return $out;
        },
        'drivers' => static function (): array {
            $run = Db::one("SELECT id, started_at, summary FROM analysis_run WHERE kind='correlation_scan' AND status='ok'
                            ORDER BY started_at DESC LIMIT 1");
            if (!$run) return ['run' => null, 'rows' => []];
            $rows = Db::all("SELECT * FROM (
                    SELECT c.feature_series_id, s.code, s.name, s.category, c.transform, c.lag_days, c.pearson_r, c.q_value,
                           ROW_NUMBER() OVER (PARTITION BY c.feature_series_id ORDER BY ABS(c.pearson_r) DESC) rn
                    FROM correlation_result c JOIN series s ON s.id = c.feature_series_id
                    WHERE c.run_id = ? AND c.window_code = 'full' AND c.transform IN ('diff','anom')
                      AND c.lag_days >= 1 AND c.q_value < 0.01 AND s.category <> 'power_price') t
                WHERE rn = 1 ORDER BY ABS(pearson_r) DESC LIMIT 8", [$run['id']]);
            return ['run' => $run, 'rows' => $rows];
        },
    ],
];
