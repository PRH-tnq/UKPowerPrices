<?php
declare(strict_types=1);

use Ukpp\Db;

return [
    'id' => 'sources',
    'title' => 'Data sources',
    'order' => 90,
    'icon' => 'database',
    'script' => 'sources.js',
    'api' => [
        'list' => static function (): array {
            $sources = Db::all('SELECT s.*, (SELECT COUNT(*) FROM series x WHERE x.source_id = s.id) AS n_series,
                                       (SELECT COUNT(*) FROM project p WHERE p.primary_source_id = s.id) AS n_projects,
                                       (SELECT MAX(x.last_date) FROM series x WHERE x.source_id = s.id) AS last_date
                                FROM source s ORDER BY s.id');
            $jobs = Db::all('SELECT l.job, l.status, l.rows_written, l.message, l.started_at, l.finished_at
                             FROM ingest_log l JOIN (SELECT job, MAX(id) mid FROM ingest_log GROUP BY job) t ON t.mid = l.id
                             ORDER BY l.job');
            $series = Db::all('SELECT category, COUNT(*) n, MIN(first_date) first_date, MAX(last_date) last_date, SUM(n_obs) obs
                               FROM series GROUP BY category ORDER BY category');
            return ['sources' => $sources, 'jobs' => $jobs, 'categories' => $series];
        },
        'series' => static fn(): array => Db::all('SELECT s.id, s.code, s.name, s.category, s.unit, s.native_freq,
                s.fill_method, s.region_code, s.first_date, s.last_date, s.n_obs, src.code AS source_code
            FROM series s LEFT JOIN source src ON src.id = s.source_id ORDER BY s.category, s.code LIMIT 5000'),
    ],
];
