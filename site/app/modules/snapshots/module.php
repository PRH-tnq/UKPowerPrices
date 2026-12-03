<?php
declare(strict_types=1);

use Ukpp\Db;
use Ukpp\HttpError;

/*
 * Saved snapshots: the whole model output as it stood - the forecast (every scenario, daily, with drivers and
 * skill), the PESTEL analysis, the synthesis of other forecasts and the CPI used for real/nominal - saved with a
 * label for later retrieval. Stored in the database (snapshot, snapshot_part; gzip JSON), so they survive new
 * runs, which only keep the latest 10 forecasts.
 */

$post = static function (string $action): array {
    // a state-changing request: POST with a custom header, which another website cannot send
    if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST' || ($_SERVER['HTTP_X_UKPP_ACTION'] ?? '') !== 'snapshots') {
        throw new HttpError("POST with X-UKPP-Action: snapshots required to $action", 405);
    }
    $b = json_decode((string)file_get_contents('php://input'), true);
    return is_array($b) ? $b : [];
};

$num = static fn($v) => $v === null ? null : round((float)$v, 4);

// Everything the pages show, collected from the live tables.
$collect = static function () use ($num): array {
    $run = Db::one("SELECT id, run_uid, started_at, summary, params_json FROM analysis_run
                    WHERE kind = 'forecast' AND status = 'ok' ORDER BY started_at DESC LIMIT 1");
    if (!$run) throw new HttpError('no forecast to save yet', 404);
    $rid = (int)$run['id'];
    $params = json_decode((string)$run['params_json'], true) ?: [];
    $points = [];
    foreach (Db::all('SELECT scenario s, target_date d, p10, p50, p90, w_short w FROM forecast_point WHERE run_id = ? ORDER BY scenario, target_date', [$rid]) as $r) {
        $points[$r['s']][] = [$r['d'], $num($r['p10']), $num($r['p50']), $num($r['p90']), $num($r['w'])];
    }
    $target = (int)Db::val("SELECT id FROM series WHERE code = 'UK.POWER.MID.BASE'");
    $asOf = (string)($params['as_of'] ?? gmdate('Y-m-d'));
    $hist = Db::all('SELECT obs_date d, value v FROM observation_daily WHERE series_id = ? AND obs_date > ? AND obs_date <= ? ORDER BY obs_date',
                    [$target, gmdate('Y-m-d', strtotime("$asOf -1095 days")), $asOf]);
    $forecast = ['run' => ['id' => $rid, 'run_uid' => $run['run_uid'], 'started_at' => $run['started_at'], 'summary' => $run['summary'],
                           'params' => $params],
                 'points' => $points,
                 'history' => array_map(static fn($r) => [$r['d'], $num($r['v'])], $hist),
                 'drivers' => Db::all('SELECT * FROM forecast_driver WHERE run_id = ? ORDER BY scenario, month', [$rid]),
                 'skill' => Db::all('SELECT model, horizon_days, n, mae, mae_naive, skill, coverage80 FROM forecast_skill WHERE run_id = ?', [$rid])];
    $pestel = null;
    try {
        $pr = Db::one('SELECT * FROM pestel_run ORDER BY created_at DESC LIMIT 1');
        if ($pr) {
            $pid = (int)$pr['id'];
            $pestel = ['run' => $pr,
                       'items' => Db::all('SELECT * FROM pestel_item WHERE run_id = ? ORDER BY category, rank_no', [$pid]),
                       'scores' => Db::all('SELECT item_key, year, lower, likely, upper FROM pestel_score WHERE run_id = ?', [$pid]),
                       'cat_year' => Db::all('SELECT category, year, lower, likely, upper, n_items, share FROM pestel_cat_year WHERE run_id = ?', [$pid]),
                       'totals' => Db::all('SELECT year, adj, band_up, band_down FROM pestel_total WHERE run_id = ? ORDER BY year', [$pid])];
        }
    } catch (\Throwable $e) { /* migration 008 not applied */ }
    $outlook = null;
    try {
        $mv = Db::val("SELECT v FROM outlook_meta WHERE k = 'latest'");
        if ($mv) {
            $outlook = ['meta' => json_decode((string)$mv, true),
                        'models' => Db::all('SELECT * FROM outlook_model'),
                        'annual' => Db::all('SELECT model_code, scenario, YEAR(period_start) y, value_real v FROM outlook_value WHERE granularity = "A"'),
                        'synthesis' => Db::all('SELECT * FROM outlook_synthesis ORDER BY year')];
        }
    } catch (\Throwable $e) { /* outlook not set up */ }
    $sid = (int)Db::val("SELECT id FROM series WHERE code = 'UK.CPI.D7BT'");
    $cpi = $sid ? Db::all('SELECT DATE_FORMAT(obs_date, "%Y-%m") m, value v FROM observation_daily WHERE series_id = ? ORDER BY obs_date', [$sid]) : [];
    // headline figures for the list
    $annual = [];
    foreach (($points['central'] ?? []) as [$d, $a, $b]) { $annual[substr($d, 0, 4)][] = $b; }
    $annual = array_map(static fn($v) => round(array_sum($v) / count($v), 1), array_filter($annual, static fn($v) => count($v) >= 300));
    $summary = ['as_of' => $asOf, 'ref_year' => (int)substr($asOf, 0, 4), 'central_annual' => array_slice($annual, 0, 6, true),
                'pestel' => $pestel ? ($pestel['run']['summary'] ?? null) : null,
                'synthesis_status' => $outlook ? ($outlook['meta']['status'] ?? null) : null,
                'forecast_summary' => $run['summary']];
    return ['summary' => $summary, 'forecast_run' => $rid, 'pestel_run' => $pestel ? (int)$pestel['run']['id'] : null,
            'parts' => ['forecast' => $forecast, 'pestel' => $pestel, 'outlook' => $outlook,
                        'cpi' => ['rows' => array_map(static fn($r) => [$r['m'], (float)$r['v']], $cpi),
                                  'future_inflation' => $outlook['meta']['future_inflation'] ?? 0.02]]];
};

return [
    'id' => 'snapshots',
    'title' => 'Snapshots',
    'order' => 90,
    'icon' => 'database',
    'script' => 'snapshots.js',
    'api' => [
        'list' => static function (): array {
            try {
                return ['rows' => Db::all('SELECT id, label, note, created_at, as_of, forecast_run, pestel_run, bytes, summary_json
                                           FROM snapshot ORDER BY created_at DESC')];
            } catch (\Throwable $e) {
                return ['rows' => [], 'error' => 'Snapshots need database migration 008: run python -m ukpp sync once.'];
            }
        },

        'get' => static function (): array {
            $id = (int)($_GET['id'] ?? 0);
            $s = Db::one('SELECT id, label, note, created_at, as_of, forecast_run, pestel_run, bytes, summary_json FROM snapshot WHERE id = ?', [$id]);
            if (!$s) throw new HttpError('snapshot not found', 404);
            $parts = [];
            foreach (Db::all('SELECT part, body FROM snapshot_part WHERE snapshot_id = ?', [$id]) as $p) {
                $parts[$p['part']] = json_decode((string)gzdecode((string)$p['body']), true);
            }
            return ['snapshot' => $s, 'parts' => $parts];
        },

        'save' => static function () use ($post, $collect): array {
            $b = $post('save');
            $label = trim(mb_substr((string)($b['label'] ?? ''), 0, 120));
            $c = $collect();
            if ($label === '') $label = 'Snapshot ' . gmdate('j M Y H:i') . ' (prices to ' . $c['summary']['as_of'] . ')';
            $note = mb_substr((string)($b['note'] ?? ''), 0, 1000);
            $pdo = Db::pdo();
            $pdo->beginTransaction();
            try {
                $blobs = [];
                $bytes = 0;
                foreach ($c['parts'] as $name => $data) {
                    if ($data === null) continue;
                    $blobs[$name] = gzencode(json_encode($data, JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION), 6);
                    $bytes += strlen($blobs[$name]);
                }
                $st = $pdo->prepare('INSERT INTO snapshot (label, note, created_at, as_of, forecast_run, pestel_run, bytes, summary_json)
                                     VALUES (?, ?, UTC_TIMESTAMP(), ?, ?, ?, ?, ?)');
                $st->execute([$label, $note ?: null, $c['summary']['as_of'], $c['forecast_run'], $c['pestel_run'], $bytes,
                              json_encode($c['summary'], JSON_UNESCAPED_UNICODE)]);
                $id = (int)$pdo->lastInsertId();
                $ins = $pdo->prepare('INSERT INTO snapshot_part (snapshot_id, part, body) VALUES (?, ?, ?)');
                foreach ($blobs as $name => $blob) {
                    $ins->bindValue(1, $id, \PDO::PARAM_INT);
                    $ins->bindValue(2, $name);
                    $ins->bindValue(3, $blob, \PDO::PARAM_LOB);
                    $ins->execute();
                }
                $pdo->commit();
            } catch (\Throwable $e) {
                $pdo->rollBack();
                throw $e;
            }
            return ['id' => $id, 'label' => $label, 'bytes' => $bytes];
        },

        'delete' => static function () use ($post): array {
            $b = $post('delete');
            $id = (int)($b['id'] ?? 0);
            $n = Db::pdo()->prepare('DELETE FROM snapshot WHERE id = ?');
            $n->execute([$id]);
            return ['deleted' => $n->rowCount()];
        },
    ],
];
