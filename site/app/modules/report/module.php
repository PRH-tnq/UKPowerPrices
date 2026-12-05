<?php
declare(strict_types=1);

use Ukpp\Db;
use Ukpp\HttpError;

/*
 * Report: everything the printable GB power price report needs, read in one go so every figure in it comes from
 * the same state of the database. The page (report.js) writes the narrative and draws the charts.
 */

$sid = static fn(string $code): int => (int)Db::val('SELECT id FROM series WHERE code = ?', [$code]);
$tryAll = static function (string $sql, array $p = []): array {
    try { return Db::all($sql, $p); } catch (\Throwable $e) { return []; }
};
$tryOne = static function (string $sql, array $p = []): ?array {
    try { return Db::one($sql, $p); } catch (\Throwable $e) { return null; }
};

return [
    'id' => 'report',
    'title' => 'Report',
    'order' => 95,
    'icon' => 'file',
    'script' => 'report.js',
    'api' => [
        'data' => static function () use ($sid, $tryAll, $tryOne): array {
            $run = Db::one("SELECT id, run_uid, started_at, summary, params_json FROM analysis_run
                            WHERE kind = 'forecast' AND status = 'ok' ORDER BY started_at DESC LIMIT 1");
            if (!$run) throw new HttpError('No forecast yet: press Update all data first.', 404);
            $rid = (int)$run['id'];
            $params = json_decode((string)$run['params_json'], true) ?: [];
            $asOf = (string)($params['as_of'] ?? gmdate('Y-m-d'));
            $target = $sid('UK.POWER.MID.BASE');

            // market: monthly statistics of the daily price since 2016, gas SAP monthly
            $monthly = Db::all('SELECT DATE_FORMAT(obs_date, "%Y-%m") m, AVG(value) mean, MIN(value) mn, MAX(value) mx,
                                       STDDEV_SAMP(value) sd, COUNT(*) n
                                FROM observation_daily WHERE series_id = ? AND obs_date >= "2016-01-01" AND obs_date <= ?
                                GROUP BY m ORDER BY m', [$target, $asOf]);
            $daily = Db::all('SELECT obs_date d, value v FROM observation_daily WHERE series_id = ? AND obs_date >= ? AND obs_date <= ?
                              ORDER BY obs_date', [$target, gmdate('Y-m-d', strtotime("$asOf -6 years")), $asOf]);
            $series = [];
            foreach (['UK.GAS.SAP.GBPMWH', 'UK.GEN.SHARE.WIND', 'UK.WX.WINDPOWER', 'UK.CPI.D7BT'] as $code) {
                $id = $sid($code);
                $series[$code] = $id ? Db::all('SELECT DATE_FORMAT(obs_date, "%Y-%m") m, AVG(value) v FROM observation_daily
                                                 WHERE series_id = ? AND obs_date >= "2016-01-01" AND obs_date <= ? GROUP BY m ORDER BY m',
                                                [$id, $asOf]) : [];
            }

            // forecast: monthly by scenario (from daily points), drivers, skill
            $fm = Db::all('SELECT scenario, DATE_FORMAT(target_date, "%Y-%m") m, AVG(p10) p10, AVG(p50) p50, AVG(p90) p90, COUNT(*) n
                           FROM forecast_point WHERE run_id = ? GROUP BY scenario, m ORDER BY scenario, m', [$rid]);
            $drivers = Db::all('SELECT * FROM forecast_driver WHERE run_id = ? AND scenario = "central" ORDER BY month', [$rid]);
            $skill = Db::all('SELECT model, horizon_days, n, mae, mae_naive, skill, coverage80 FROM forecast_skill WHERE run_id = ? ORDER BY model DESC, horizon_days', [$rid]);

            // drivers: strongest correlations (best transform per feature) and forecasting (Granger) verdicts
            $scan = $tryOne("SELECT id, started_at, summary FROM analysis_run WHERE kind = 'correlation_scan' AND status = 'ok' ORDER BY started_at DESC LIMIT 1");
            $corr = $gr = $grc = [];
            if ($scan) {
                $corr = $tryAll('SELECT * FROM (SELECT s.code, s.name, s.category, c.transform, c.window_code, c.lag_days, c.pearson_r, c.spearman_r,
                                        c.n_obs, c.n_eff, c.q_value, ROW_NUMBER() OVER (PARTITION BY c.feature_series_id ORDER BY ABS(c.pearson_r) DESC) rn
                                 FROM correlation_result c JOIN series s ON s.id = c.feature_series_id
                                 WHERE c.run_id = ? AND c.window_code = "full" AND c.q_value < 0.05 AND c.transform <> "level") t
                                 WHERE rn = 1 ORDER BY ABS(pearson_r) DESC LIMIT 15', [(int)$scan['id']]);
                $gr = $tryAll('SELECT s.code, s.name, s.category, g.freq, g.best_lag, g.coef_sum, g.oos_r2, g.oos_p, g.verdict, g.p_value
                               FROM granger_result g JOIN series s ON s.id = g.feature_series_id
                               WHERE g.run_id = ? AND g.verdict IN ("predictive", "in-sample only")
                               ORDER BY (g.verdict = "predictive") DESC, g.oos_r2 DESC LIMIT 15', [(int)$scan['id']]);
                $grc = array_column($tryAll('SELECT verdict v, COUNT(*) n FROM granger_result WHERE run_id = ? AND verdict IS NOT NULL GROUP BY verdict', [(int)$scan['id']]), 'n', 'v');
            }

            // projects: Great Britain (the UK without Northern Ireland, which is in the all-island market) by
            // technology and status; the UK as a whole until migration 010 has added uk_nation
            $projects = $tryAll('SELECT technology, status, COUNT(*) n, SUM(capacity_mw) mw FROM project
                                 WHERE country_iso3 = "GBR" AND (uk_nation IS NULL OR uk_nation <> "NIR")
                                   AND capacity_mw IS NOT NULL GROUP BY technology, status');
            $projectsArea = 'GB';
            if (!$projects) {
                $projects = $tryAll('SELECT technology, status, COUNT(*) n, SUM(capacity_mw) mw FROM project
                                     WHERE country_iso3 = "GBR" AND capacity_mw IS NOT NULL GROUP BY technology, status');
                $projectsArea = 'UK';
            }
            // official statistics the database is checked against (DUKES 5.11, 5.12, 5.15, 5.16): latest value of each
            $official = $tryAll('SELECT s.code, o.obs_date d, o.value v FROM series s
                                 JOIN observation_daily o ON o.series_id = s.id
                                 WHERE s.code LIKE "UK.DUKES.%"
                                   AND o.obs_date = (SELECT MAX(o2.obs_date) FROM observation_daily o2 WHERE o2.series_id = s.id)');
            // all solar in GB including rooftops (DESNZ), to show what the project lists leave out
            $solarAll = $tryOne('SELECT o.obs_date d, o.value v FROM observation_daily o JOIN series s ON s.id = o.series_id
                                 WHERE s.code = "UK.DESNZ.SOLAR.CAP" ORDER BY o.obs_date DESC LIMIT 1');

            // PESTEL
            $pestel = null;
            $pr = $tryOne('SELECT * FROM pestel_run ORDER BY created_at DESC LIMIT 1');
            if ($pr) {
                $pid = (int)$pr['id'];
                $pr['meta'] = json_decode((string)$pr['meta_json'], true);
                unset($pr['meta_json']);
                $items = Db::all('SELECT item_key, category, name, kind, selected, weight, credibility, n_articles, rationale, covers
                                  FROM pestel_item WHERE run_id = ? AND selected = 1 ORDER BY category, rank_no', [$pid]);
                $pestel = ['run' => $pr, 'items' => $items,
                           'scores' => Db::all('SELECT item_key, year, lower, likely, upper FROM pestel_score WHERE run_id = ?', [$pid]),
                           'cat_year' => Db::all('SELECT category, year, lower, likely, upper, n_items, share FROM pestel_cat_year WHERE run_id = ? ORDER BY year', [$pid]),
                           'totals' => Db::all('SELECT year, adj, band_up, band_down FROM pestel_total WHERE run_id = ? ORDER BY year', [$pid])];
            }

            // other forecasts and the synthesis
            $outlook = null;
            $mv = $tryOne("SELECT v FROM outlook_meta WHERE k = 'latest'");
            if ($mv) {
                $outlook = ['meta' => json_decode((string)$mv['v'], true),
                            'models' => Db::all('SELECT code, name, kind, provider, vintage, basis, in_synthesis, latest, stale FROM outlook_model'),
                            'annual' => Db::all('SELECT model_code, scenario, YEAR(period_start) y, value_real v FROM outlook_value
                                                 WHERE granularity = "A" AND scenario IN ("central", "forward", "low", "high")'),
                            'synthesis' => Db::all('SELECT * FROM outlook_synthesis ORDER BY year')];
            }

            // world context: IEA World Energy Outlook (projections table, not series)
            $iea = $tryAll('SELECT scenario, item, year, edition, name, unit, value FROM iea_weo');

            $sources = Db::all('SELECT src.code, src.name, src.publisher, src.licence, MAX(s.last_date) last_date, COUNT(*) n_series
                                FROM source src JOIN series s ON s.source_id = src.id
                                WHERE s.is_active = 1 AND s.last_date IS NOT NULL GROUP BY src.id ORDER BY src.name');
            $counts = ['series' => (int)Db::val('SELECT COUNT(*) FROM series WHERE is_active = 1'),
                       'observations' => (int)Db::val('SELECT COUNT(*) FROM observation_daily'),
                       'projects' => (int)($tryOne('SELECT COUNT(*) n FROM project')['n'] ?? 0)];

            return ['generated_at' => gmdate('Y-m-d H:i'), 'as_of' => $asOf,
                    'forecast' => ['run' => ['id' => $rid, 'started_at' => $run['started_at'], 'summary' => $run['summary'], 'params' => $params],
                                   'monthly' => $fm, 'drivers' => $drivers, 'skill' => $skill],
                    'market' => ['monthly' => $monthly, 'daily' => $daily, 'series' => $series],
                    'drivers' => ['scan' => $scan, 'correlations' => $corr, 'granger' => $gr, 'granger_counts' => $grc],
                    'projects' => $projects, 'projects_area' => $projectsArea, 'solar_all' => $solarAll, 'official' => $official,
                    'pestel' => $pestel, 'outlook' => $outlook, 'iea' => $iea,
                    'sources' => $sources, 'counts' => $counts];
        },
    ],
];
