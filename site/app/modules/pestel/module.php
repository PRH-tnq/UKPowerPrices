<?php
declare(strict_types=1);

use Ukpp\Db;
use Ukpp\HttpError;

/*
 * PESTEL: the live, news-weighted PESTEL analysis (`ukpp pestel`, run by Update all data before the forecast)
 * and its effect on UKPP's forecast.
 */

$load = static function (?int $id): array {
    try {
        $run = $id ? Db::one('SELECT * FROM pestel_run WHERE id = ?', [$id])
                   : Db::one('SELECT * FROM pestel_run ORDER BY created_at DESC LIMIT 1');
    } catch (\Throwable $e) {
        return ['run' => null, 'error' => 'Needs database migration 008: run python -m ukpp sync once.'];
    }
    if (!$run) return ['run' => null];
    $rid = (int)$run['id'];
    $run['meta'] = json_decode((string)$run['meta_json'], true);
    unset($run['meta_json']);
    $items = Db::all('SELECT item_key, category, name, kind, origin, covers, selected, rank_no, weight, credibility, loudness,
                             n_articles, net_effect, share, n_items, confidence, scored_by, rationale, top_news
                      FROM pestel_item WHERE run_id = ? ORDER BY category, rank_no', [$rid]);
    foreach ($items as &$i) { $i['top_news'] = json_decode((string)$i['top_news'], true) ?: []; }
    unset($i);
    // UKPP central with and without the adjustment (latest forecast), by year
    $ukpp = [];
    $f = Db::one("SELECT id, params_json FROM analysis_run WHERE kind = 'forecast' AND status = 'ok' ORDER BY started_at DESC LIMIT 1");
    if ($f) {
        $p = json_decode((string)$f['params_json'], true) ?: [];
        $ukpp = ['pestel_run_uid' => $p['pestel']['run_uid'] ?? null, 'as_of' => $p['as_of'] ?? null,
                 'annual' => Db::all('SELECT scenario, YEAR(target_date) y, AVG(p50) p50, COUNT(*) n FROM forecast_point
                                      WHERE run_id = ? AND scenario IN ("central", "model_only") GROUP BY scenario, y
                                      HAVING n >= 300 ORDER BY y', [(int)$f['id']])];
    }
    $history = Db::all('SELECT r.id, r.created_at, r.method, t.year, t.adj FROM pestel_run r JOIN pestel_total t ON t.run_id = r.id
                        ORDER BY r.created_at, t.year');
    return ['run' => $run, 'items' => $items,
            'scores' => Db::all('SELECT item_key, year, lower, likely, upper FROM pestel_score WHERE run_id = ? ORDER BY item_key, year', [$rid]),
            'cat_year' => Db::all('SELECT category, year, lower, likely, upper, n_items, share FROM pestel_cat_year WHERE run_id = ? ORDER BY category, year', [$rid]),
            'totals' => Db::all('SELECT year, adj, band_up, band_down FROM pestel_total WHERE run_id = ? ORDER BY year', [$rid]),
            'runs' => Db::all('SELECT id, created_at, method, summary FROM pestel_run ORDER BY created_at DESC'),
            'history' => $history, 'ukpp' => $ukpp];
};

return [
    'id' => 'pestel',
    'title' => 'PESTEL',
    'order' => 37,
    'icon' => 'grid',
    'script' => 'pestel.js',
    'api' => [
        'latest' => static fn(): array => $load(null),
        'run' => static function () use ($load): array {
            $id = (int)($_GET['id'] ?? 0);
            if ($id <= 0) throw new HttpError('id required', 400);
            return $load($id);
        },
    ],
];
