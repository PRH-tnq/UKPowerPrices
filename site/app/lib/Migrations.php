<?php
declare(strict_types=1);

namespace Ukpp;

final class Migrations
{
    /** Server layout: ukpp_app/migrations. Repository layout: db/migrations. */
    public static function dir(): string
    {
        foreach ([UKPP_APP . '/migrations', dirname(UKPP_APP, 2) . '/db/migrations'] as $d) {
            if (is_dir($d)) return $d;
        }
        return UKPP_APP . '/migrations';
    }

    public static function files(): array
    {
        $f = glob(self::dir() . '/*.sql') ?: [];
        sort($f);
        return $f;
    }

    public static function applied(): array
    {
        try {
            return array_column(Db::all('SELECT version FROM schema_migrations'), 'version');
        } catch (\Throwable) {
            return [];
        }
    }

    public static function pending(): array
    {
        $done = self::applied();
        return array_values(array_filter(self::files(), static fn($f) => !in_array(basename($f, '.sql'), $done, true)));
    }

    public static function run(callable $log): array
    {
        $ran = [];
        foreach (self::pending() as $file) {
            $log('applying ' . basename($file));
            $sql = preg_replace('/(^|\s)--\s.*$/m', '', (string)file_get_contents($file));   // full-line and trailing comments
            foreach (array_filter(array_map('trim', explode(';', $sql))) as $stmt) {
                Db::pdo()->exec($stmt);
            }
            $ran[] = basename($file, '.sql');
        }
        return $ran;
    }
}
