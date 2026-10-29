<?php
declare(strict_types=1);

use Ukpp\Config;
use Ukpp\Db;
use Ukpp\Series;

// Shared metadata used by every view (no navigation entry).
return [
    'id' => 'meta',
    'title' => 'Meta',
    'nav' => false,
    'order' => 0,
    'api' => [
        'info' => static function (): array {
            $target = Series::byCode((string)Config::get('site.target_code', 'UK.POWER.MID.BASE'));
            $targets = Db::all('SELECT id, code, name, unit FROM series WHERE is_target = 1 ORDER BY code');
            $cats = Db::all('SELECT category, COUNT(*) AS n FROM series WHERE is_active = 1 GROUP BY category ORDER BY category');
            $regions = Db::all("SELECT code, name, level, parent_code FROM region
                                WHERE level IN ('global','continent','subregion') ORDER BY FIELD(level,'global','continent','subregion'), name");
            $last = Db::one("SELECT MAX(finished_at) AS last_run, SUM(status='error') AS errors
                             FROM ingest_log WHERE started_at > NOW() - INTERVAL 2 DAY");
            $run = Db::one("SELECT id, started_at, summary FROM analysis_run
                            WHERE kind = 'correlation_scan' AND status = 'ok' ORDER BY started_at DESC LIMIT 1");
            return [
                'target' => $target, 'targets' => $targets, 'categories' => $cats, 'regions' => $regions,
                'freshness' => ['target_last_date' => $target['last_date'] ?? null,
                                'last_ingest' => $last['last_run'] ?? null, 'recent_errors' => (int)($last['errors'] ?? 0)],
                'latest_run' => $run,
                'counts' => [
                    'series' => (int)Db::val('SELECT COUNT(*) FROM series'),
                    'observations' => (int)Db::val('SELECT COUNT(*) FROM observation_daily'),
                    'projects' => (int)Db::val('SELECT COUNT(*) FROM project'),
                ],
            ];
        },
    ],
];
