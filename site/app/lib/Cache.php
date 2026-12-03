<?php
declare(strict_types=1);

namespace Ukpp;

/**
 * Small result cache in the app_setting table, valid until the next pipeline run.
 * The data only changes when the pipeline syncs, and every sync writes ingest_log, so the
 * newest ingest_log id is the cache version: a sync invalidates everything at once.
 */
final class Cache
{
    private static ?string $version = null;

    private static function version(): string
    {
        if (self::$version === null) {
            self::$version = (string)(Db::val('SELECT MAX(id) FROM ingest_log') ?? '0');
        }
        return self::$version;
    }

    public static function remember(string $key, callable $fn): mixed
    {
        $k = 'cache:' . substr(sha1($key), 0, 32);
        $ver = self::version();
        $row = Db::one('SELECT v FROM app_setting WHERE k = ?', [$k]);
        if ($row) {
            $hit = json_decode((string)$row['v'], true);
            if (is_array($hit) && ($hit['ver'] ?? null) === $ver) {
                return $hit['data'];
            }
        }
        $data = $fn();
        $json = json_encode(['ver' => $ver, 'data' => $data], JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION);
        if ($json !== false && strlen($json) < 60000) {          // app_setting.v is TEXT (64 KB)
            Db::pdo()->prepare('REPLACE INTO app_setting (k, v) VALUES (?, ?)')->execute([$k, $json]);
        }
        return $data;
    }
}
