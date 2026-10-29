<?php
declare(strict_types=1);

namespace Ukpp;

final class Config
{
    private static array $cfg = [];

    public static function load(string $path): void
    {
        if (!is_file($path)) {
            http_response_code(500);
            header('Content-Type: text/plain');
            exit("UKPP: configuration file missing. Copy private/config.example.php to private/config.php.\n");
        }
        $cfg = require $path;
        if (!is_array($cfg)) {
            http_response_code(500);
            exit("UKPP: configuration must return an array.\n");
        }
        self::$cfg = $cfg;
    }

    /** Dotted lookup: Config::get('db.host') */
    public static function get(string $key, mixed $default = null): mixed
    {
        $node = self::$cfg;
        foreach (explode('.', $key) as $part) {
            if (!is_array($node) || !array_key_exists($part, $node)) {
                return $default;
            }
            $node = $node[$part];
        }
        return $node;
    }
}
