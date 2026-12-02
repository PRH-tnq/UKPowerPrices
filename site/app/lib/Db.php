<?php
declare(strict_types=1);

namespace Ukpp;

use PDO;

final class Db
{
    private static ?PDO $pdo = null;

    public static function pdo(): PDO
    {
        if (self::$pdo === null) {
            $c = Config::get('db');
            $dsn = sprintf('mysql:host=%s;port=%d;dbname=%s;charset=%s',
                $c['host'], (int)($c['port'] ?? 3306), $c['name'], $c['charset'] ?? 'utf8mb4');
            try {
                self::$pdo = new PDO($dsn, $c['user'], $c['pass'], [
                    PDO::ATTR_ERRMODE            => PDO::ERRMODE_EXCEPTION,
                    PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
                    PDO::ATTR_EMULATE_PREPARES   => false,
                    PDO::ATTR_STRINGIFY_FETCHES  => false,
                    PDO::ATTR_TIMEOUT            => 15,
                ]);
            } catch (\PDOException $e) {
                if ((int)$e->getCode() === 2002 && in_array($c['host'], ['127.0.0.1', 'localhost'], true)
                    && (int)($c['port'] ?? 3306) !== 3306) {
                    throw new HttpError('Cannot reach the database: the SSH tunnel to Krystal is not open. '
                        . 'Close this window and start the portal again (Start Portal.bat).', 503);
                }
                throw $e;
            }
            self::$pdo->exec("SET time_zone = '+00:00'");
        }
        return self::$pdo;
    }

    public static function all(string $sql, array $params = []): array
    {
        $st = self::pdo()->prepare($sql);
        $st->execute($params);
        return $st->fetchAll();
    }

    public static function one(string $sql, array $params = []): ?array
    {
        $st = self::pdo()->prepare($sql);
        $st->execute($params);
        $row = $st->fetch();
        return $row === false ? null : $row;
    }

    public static function val(string $sql, array $params = []): mixed
    {
        $st = self::pdo()->prepare($sql);
        $st->execute($params);
        $v = $st->fetchColumn();
        return $v === false ? null : $v;
    }

    /** Build "?,?,?" for an IN list and return [placeholders, values]. */
    public static function in(array $values): array
    {
        $values = array_values($values);
        return [implode(',', array_fill(0, max(1, count($values)), '?')), $values ?: [null]];
    }
}
