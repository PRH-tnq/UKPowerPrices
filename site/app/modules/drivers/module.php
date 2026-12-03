<?php
declare(strict_types=1);

use Ukpp\Db;
use Ukpp\Http;
use Ukpp\HttpError;
use Ukpp\Series;
use Ukpp\Stats;

$latestRun = static function (): ?int {
    $id = Db::val("SELECT id FROM analysis_run WHERE kind='correlation_scan' AND status='ok' ORDER BY started_at DESC LIMIT 1");
    return $id === null ? null : (int)$id;
};

return [
    'id' => 'drivers',
    'title' => 'Drivers & correlations',
    'order' => 30,
    'icon' => 'link',
    'script' => 'drivers.js',
    'api' => [
        'runs' => static fn(): array => Db::all("SELECT r.id, r.started_at, r.finished_at, r.summary, r.params_json,
                s.code AS target_code, s.name AS target_name
            FROM analysis_run r LEFT JOIN series s ON s.id = r.target_series_id
            WHERE r.kind = 'correlation_scan' ORDER BY r.started_at DESC LIMIT 50"),

        // Ranked results with filters. best=1 keeps the strongest lag per feature & transform.
        'results' => static function () use ($latestRun): array {
            $run = Http::int('run') ?: $latestRun();
            if (!$run) return ['run' => null, 'rows' => [], 'windows' => []];
            $window = Http::str('window', 'full', 24);
            $tf = Http::oneOf('transform', ['any', 'level', 'diff', 'anom', 'yoy'], 'any');
            $minLag = Http::int('min_lag', 0, 0, 365);
            $qMax = Http::float('q_max', 0.05);
            $minR = Http::float('min_abs_r', 0.0);
            $cat = Http::str('category');
            $q = Http::str('q');
            $best = Http::int('best', 1) === 1;
            $limit = Http::int('limit', 200, 1, 2000);
            $where = ['c.run_id = ?', 'c.window_code = ?', 'c.lag_days >= ?', 'ABS(c.pearson_r) >= ?'];
            $p = [$run, $window, $minLag, $minR];
            if ($qMax !== null && $qMax < 1) { $where[] = 'c.q_value <= ?'; $p[] = $qMax; }
            if ($tf !== 'any') { $where[] = 'c.transform = ?'; $p[] = $tf; }
            if ($cat) { $where[] = 's.category = ?'; $p[] = $cat; }
            if ($q) { $where[] = '(s.name LIKE ? OR s.code LIKE ?)'; $p[] = "%$q%"; $p[] = "%$q%"; }
            $w = implode(' AND ', $where);
            $inner = "SELECT c.feature_series_id, s.code, s.name, s.category, s.unit, s.region_code, c.transform,
                             c.lag_days, c.n_obs, c.n_eff, c.pearson_r, c.spearman_r, c.p_value, c.q_value,
                             ROW_NUMBER() OVER (PARTITION BY c.feature_series_id, c.transform ORDER BY ABS(c.pearson_r) DESC) rn
                      FROM correlation_result c JOIN series s ON s.id = c.feature_series_id WHERE $w";
            $sql = $best ? "SELECT * FROM ($inner) t WHERE rn = 1 ORDER BY ABS(pearson_r) DESC LIMIT $limit"
                         : "SELECT * FROM ($inner) t ORDER BY ABS(pearson_r) DESC LIMIT $limit";
            $windows = array_column(Db::all('SELECT DISTINCT window_code FROM correlation_result WHERE run_id = ?', [$run]),
                'window_code');
            $gr = [];
            foreach (Db::all('SELECT feature_series_id, freq, best_lag, p_value, q_value, oos_r2, oos_p, verdict
                              FROM granger_result WHERE run_id = ?', [$run]) as $g) {
                $gr[(int)$g['feature_series_id']] = $g;
            }
            $rows = Db::all($sql, $p);
            foreach ($rows as &$r) {
                $r['granger'] = $gr[(int)$r['feature_series_id']] ?? null;
            }
            return ['run' => Db::one('SELECT id, started_at, summary FROM analysis_run WHERE id = ?', [$run]),
                    'windows' => $windows, 'rows' => $rows];
        },

        // Granger tests for the run: every feature, at its own frequency, with the out-of-sample check.
        'granger' => static function () use ($latestRun): array {
            $run = Http::int('run') ?: $latestRun();
            if (!$run) return ['rows' => []];
            $all = Http::int('all', 0) === 1;
            $w = $all ? '' : " AND (g.verdict IN ('predictive','in-sample only','short history') OR (g.verdict IS NULL AND g.q_value < 0.05))";
            $rows = Db::all("SELECT g.feature_series_id, s.code, s.name, s.category, g.freq, g.best_lag, g.max_lag, g.n_obs,
                                    g.f_stat, g.p_value, g.q_value, g.coef_sum, g.stationary, g.oos_n, g.oos_r2, g.oos_p, g.verdict
                             FROM granger_result g JOIN series s ON s.id = g.feature_series_id
                             WHERE g.run_id = ?$w
                             ORDER BY FIELD(COALESCE(g.verdict, ''), 'predictive', 'in-sample only', 'short history', 'none', 'non-stationary', ''),
                                      g.oos_r2 IS NULL, g.oos_r2 DESC, g.q_value
                             LIMIT 1000", [$run]);
            $counts = Db::all('SELECT COALESCE(verdict, IF(q_value < 0.05, \'in-sample only\', \'none\')) v, COUNT(*) n
                               FROM granger_result WHERE run_id = ? GROUP BY v', [$run]);
            return ['rows' => $rows, 'counts' => array_column($counts, 'n', 'v')];
        },

        // Everything about one feature: lag profile per window/transform, rolling r, Granger.
        'feature' => static function () use ($latestRun): array {
            $run = Http::int('run') ?: $latestRun();
            $f = Http::int('feature');
            if (!$run || !$f) throw new HttpError('run and feature required');
            $meta = Series::meta([$f])[$f] ?? null;
            if (!$meta) throw new HttpError('unknown feature', 404);
            return [
                'feature' => $meta,
                'profile' => Db::all('SELECT transform, window_code, lag_days, pearson_r, spearman_r, q_value, n_eff
                                      FROM correlation_result WHERE run_id = ? AND feature_series_id = ?
                                      ORDER BY transform, window_code, lag_days', [$run, $f]),
                'rolling' => Db::all('SELECT transform, lag_days, obs_date, pearson_r FROM correlation_rolling
                                      WHERE run_id = ? AND feature_series_id = ? ORDER BY obs_date', [$run, $f]),
                'granger' => Db::one('SELECT * FROM granger_result WHERE run_id = ? AND feature_series_id = ?', [$run, $f]),
            ];
        },

        // On-demand lag scan between any two series (independent of stored runs).
        'pair' => static function (): array {
            $t = Http::int('target');
            $f = Http::int('feature');
            if (!$t || !$f) throw new HttpError('target and feature required');
            $tf = Http::oneOf('transform', ['level', 'diff', 'yoy'], 'diff');
            $from = Http::date('from');
            $to = Http::date('to');
            $maxLag = Http::int('max_lag', 30, 0, 365);
            $metas = Series::meta([$t, $f]);
            if (count($metas) < 2) throw new HttpError('unknown series', 404);
            $ys = Series::transform(Series::daily($metas[$t], $from, $to), $tf);
            $xs = Series::transform(Series::daily($metas[$f], $from, $to, true), $tf);   // feature dated by publication
            [$dates, $ya, $xa] = Stats::align($ys, $xs);
            if (count($dates) < 30) return ['rows' => [], 'n_days' => count($dates)];
            $k = min(60, max(5, intdiv(count($dates), 10)));
            $acfY = Stats::acf($ya, $k);
            $acfX = Stats::acf($xa, $k);
            $lags = array_values(array_unique(array_merge(range(0, min(14, $maxLag)),
                array_filter([21, 30, 45, 60, 90, 120, 180, 270, 365], static fn($l) => $l <= $maxLag))));
            $rows = [];
            foreach ($lags as $lag) {
                $r = Stats::pearsonLag($ya, $xa, $lag);
                $ne = Stats::nEff($r['n'], $acfX, $acfY);
                $rows[] = ['lag' => $lag, 'r' => $r['r'], 'n' => $r['n'], 'n_eff' => round($ne, 1),
                           'p' => Stats::pValue($r['r'], $ne)];
            }
            return ['target' => $metas[$t], 'feature' => $metas[$f], 'transform' => $tf,
                    'from' => $dates[0], 'to' => end($dates), 'rows' => $rows];
        },
    ],
];
