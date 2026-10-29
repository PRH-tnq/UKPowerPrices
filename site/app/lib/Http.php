<?php
declare(strict_types=1);

namespace Ukpp;

final class Http
{
    public static function json(mixed $data, int $status = 200): never
    {
        http_response_code($status);
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        header('X-Content-Type-Options: nosniff');
        echo json_encode($data, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION
            | JSON_INVALID_UTF8_SUBSTITUTE);
        exit;
    }

    public static function str(string $key, ?string $default = null, int $max = 200): ?string
    {
        $v = $_GET[$key] ?? $_POST[$key] ?? null;
        if ($v === null || $v === '') {
            return $default;
        }
        return mb_substr((string)$v, 0, $max);
    }

    public static function int(string $key, ?int $default = null, ?int $min = null, ?int $max = null): ?int
    {
        $v = $_GET[$key] ?? $_POST[$key] ?? null;
        if ($v === null || $v === '' || !is_numeric($v)) {
            return $default;
        }
        $i = (int)$v;
        if ($min !== null) $i = max($min, $i);
        if ($max !== null) $i = min($max, $i);
        return $i;
    }

    public static function float(string $key, ?float $default = null): ?float
    {
        $v = $_GET[$key] ?? null;
        return ($v === null || $v === '' || !is_numeric($v)) ? $default : (float)$v;
    }

    /** Comma list of integers. */
    public static function ids(string $key, int $max = 20): array
    {
        $raw = (string)($_GET[$key] ?? '');
        $out = [];
        foreach (explode(',', $raw) as $p) {
            if (ctype_digit(trim($p))) {
                $out[] = (int)trim($p);
            }
        }
        return array_slice(array_values(array_unique($out)), 0, $max);
    }

    public static function date(string $key, ?string $default = null): ?string
    {
        $v = $_GET[$key] ?? null;
        if ($v === null || $v === '') return $default;
        return preg_match('/^\d{4}-\d{2}-\d{2}$/', (string)$v) ? (string)$v : $default;
    }

    public static function oneOf(string $key, array $allowed, string $default): string
    {
        $v = $_GET[$key] ?? $default;
        return in_array($v, $allowed, true) ? $v : $default;
    }
}
