<?php
declare(strict_types=1);

namespace Ukpp;

/**
 * HTTPS ingest endpoint used by the local pipeline (sync.mode = "https").
 * Bearer-token protected; tables and columns are whitelisted against the
 * live schema; every write is a prepared, transactional upsert.
 */
final class Ingest
{
    private const TABLES = [
        'source', 'region', 'series', 'observation_daily', 'observation_hh', 'project', 'project_milestone',
        'project_attribute', 'project_link', 'ingest_log', 'analysis_run', 'correlation_result',
        'correlation_rolling', 'granger_result', 'forecast_point', 'forecast_skill', 'forecast_driver', 'news_item',
        'outlook_model', 'outlook_value', 'outlook_synthesis', 'outlook_meta', 'pestel_factor', 'pestel_effect',
        'pestel_run', 'pestel_item', 'pestel_score', 'pestel_cat_year', 'pestel_total', 'forecast_ledger', 'iea_weo',
        'forecast_hit', 'outlook_accuracy',
    ];
    private const DELETABLE = [
        'observation_daily' => ['series_id'],
        'project'           => ['primary_source_id', 'id'],
        'correlation_result' => ['run_id'],
        'correlation_rolling' => ['run_id'],
        'granger_result'    => ['run_id'],
        'forecast_point'    => ['run_id'],
        'analysis_run'      => ['id'],
        'outlook_model'     => ['code'],
        'outlook_value'     => ['model_code'],
        'outlook_synthesis' => ['year'],
        'pestel_factor'     => ['category'],
        'pestel_effect'     => ['category'],
        'pestel_run'        => ['id'],
        'iea_weo'           => ['scenario'],
    ];

    public static function handle(): never
    {
        if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
            throw new HttpError('POST required', 405);
        }
        $token = (string)Config::get('ingest_token', '');
        if (strlen($token) < 32 || str_starts_with($token, 'CHANGE_ME')) {
            throw new HttpError('Ingest disabled: set ingest_token in private/config.php', 503);
        }
        $hdr = $_SERVER['HTTP_AUTHORIZATION'] ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ?? '';
        if (!preg_match('/^Bearer\s+(\S+)$/', $hdr, $m) || !hash_equals($token, $m[1])) {
            throw new HttpError('Unauthorised', 401);
        }
        $allow = (array)Config::get('ingest_ip_allow', []);
        if ($allow && !in_array($_SERVER['REMOTE_ADDR'] ?? '', $allow, true)) {
            throw new HttpError('IP not allowed', 403);
        }
        $max = (int)Config::get('ingest_max_bytes', 32 * 1024 * 1024);
        $body = file_get_contents('php://input', false, null, 0, $max + 1);
        if ($body === false || strlen($body) > $max) {
            throw new HttpError('Payload too large', 413);
        }
        if (str_contains(strtolower($_SERVER['HTTP_CONTENT_ENCODING'] ?? ''), 'gzip')) {
            $body = gzdecode($body);
            if ($body === false || strlen($body) > $max * 8) {
                throw new HttpError('Bad gzip payload', 400);
            }
        }
        $req = json_decode($body, true, 64, JSON_BIGINT_AS_STRING);
        if (!is_array($req)) {
            throw new HttpError('Bad JSON', 400);
        }
        Http::json(['ok' => true] + match ($req['op'] ?? '') {
            'status'    => self::status(),
            'upsert'    => self::upsert($req),
            'delete_in' => self::deleteIn($req),
            default     => throw new HttpError('Unknown op', 400),
        });
    }

    private static function status(): array
    {
        $applied = Migrations::applied();
        sort($applied);
        $missing = array_map(static fn($f) => basename($f, '.sql'), Migrations::pending());
        return ['db' => Config::get('db.name'), 'applied' => $applied,
                'missing_migrations' => $missing, 'version' => UKPP_VERSION];
    }

    private static function columns(string $table): array
    {
        static $cache = [];
        if (!isset($cache[$table])) {
            $cache[$table] = array_column(Db::all("SHOW COLUMNS FROM `$table`"), 'Field');
        }
        return $cache[$table];
    }

    private static function upsert(array $req): array
    {
        $table = (string)($req['table'] ?? '');
        if (!in_array($table, self::TABLES, true)) {
            throw new HttpError("Table not allowed: $table", 400);
        }
        $cols = array_values((array)($req['cols'] ?? []));
        $keys = array_values((array)($req['keys'] ?? []));
        $rows = (array)($req['rows'] ?? []);
        $known = self::columns($table);
        foreach (array_merge($cols, $keys) as $c) {
            if (!is_string($c) || !in_array($c, $known, true)) {
                throw new HttpError("Unknown column $table.$c", 400);
            }
        }
        if (!$cols || !$rows) return ['rows' => 0];
        if (count($rows) > 20000) throw new HttpError('Too many rows in one batch', 413);
        $upd = array_values(array_diff($cols, $keys)) ?: [$cols[0]];
        $colSql = implode(',', array_map(static fn($c) => "`$c`", $cols));
        $updSql = implode(',', array_map(static fn($c) => "`$c`=VALUES(`$c`)", $upd));
        $nc = count($cols);
        $pdo = Db::pdo();
        $pdo->beginTransaction();
        try {
            $chunk = max(1, intdiv(60000, $nc));   // stay under the 65,535 placeholder limit
            $written = 0;
            foreach (array_chunk($rows, $chunk) as $part) {
                $ph = implode(',', array_fill(0, count($part), '(' . implode(',', array_fill(0, $nc, '?')) . ')'));
                $vals = [];
                foreach ($part as $r) {
                    if (!is_array($r) || count($r) !== $nc) throw new HttpError('Row width mismatch', 400);
                    foreach ($r as $v) $vals[] = is_bool($v) ? (int)$v : $v;
                }
                $st = $pdo->prepare("INSERT INTO `$table` ($colSql) VALUES $ph ON DUPLICATE KEY UPDATE $updSql");
                $st->execute($vals);
                $written += count($part);
            }
            $pdo->commit();
        } catch (\Throwable $e) {
            $pdo->rollBack();
            throw $e;
        }
        return ['rows' => $written];
    }

    private static function deleteIn(array $req): array
    {
        $table = (string)($req['table'] ?? '');
        $col = (string)($req['col'] ?? '');
        if (!in_array($col, self::DELETABLE[$table] ?? [], true)) {
            throw new HttpError("Delete not allowed on $table.$col", 400);
        }
        $values = array_values((array)($req['values'] ?? []));
        if (!$values) return ['rows' => 0];
        if (count($values) > 5000) throw new HttpError('Too many values', 413);
        [$ph, $vals] = Db::in($values);
        $st = Db::pdo()->prepare("DELETE FROM `$table` WHERE `$col` IN ($ph)");
        $st->execute($vals);
        return ['rows' => $st->rowCount()];
    }
}
