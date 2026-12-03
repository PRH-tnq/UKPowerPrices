<?php
declare(strict_types=1);

namespace Ukpp;

/**
 * Time-series access: fetch, expand step series to daily, resample, transform.
 * Data shape everywhere: ordered array ['YYYY-MM-DD' => float].
 */
final class Series
{
    public const FREQS = ['D', 'W', 'M', 'Q', 'A'];
    public const TRANSFORMS = ['level', 'diff', 'pct', 'yoy', 'yoy_pct', 'index100', 'zscore'];

    public static function meta(array $ids): array
    {
        if (!$ids) return [];
        [$ph, $vals] = Db::in($ids);
        $rows = Db::all("SELECT s.*, src.code AS source_code, src.name AS source_name, src.attribution
                         FROM series s LEFT JOIN source src ON src.id = s.source_id WHERE s.id IN ($ph)", $vals);
        $out = [];
        foreach ($rows as $r) {
            $out[(int)$r['id']] = self::castMeta($r);
        }
        return $out;
    }

    public static function byCode(string $code): ?array
    {
        $r = Db::one('SELECT * FROM series WHERE code = ?', [strtoupper($code)]);
        return $r ? self::castMeta($r) : null;
    }

    private static function castMeta(array $r): array
    {
        $r['id'] = (int)$r['id'];
        $r['is_target'] = (int)$r['is_target'];
        $r['n_obs'] = $r['n_obs'] === null ? null : (int)$r['n_obs'];
        return $r;
    }

    /** Date from which a value was public (mirrors pipeline/ukpp/analysis/timing.py). */
    public static function availableOn(array $meta, string $date): string
    {
        $f = strtoupper((string)($meta['native_freq'] ?? 'D'));
        $d = new \DateTimeImmutable($date);
        if ($f === 'M') return $d->modify('last day of this month')->modify('+5 days')->format('Y-m-d');
        if ($f === 'Q') {
            $qEnd = (int)(ceil((int)$d->format('n') / 3) * 3);
            return $d->setDate((int)$d->format('Y'), $qEnd, 1)->modify('last day of this month')->modify('+30 days')->format('Y-m-d');
        }
        if ($f === 'A') return $d->modify('+180 days')->format('Y-m-d');
        $src = (int)($meta['source_id'] ?? 0);
        if ($src === 90 && in_array($meta['category'] ?? '', ['capacity', 'reserves'], true)) {
            return $d->modify('+183 days')->format('Y-m-d');
        }
        // daily series published after their day: SAP +1, National Gas allocations +2, NESO +1, GIE AGSI+ +1
        $delay = [5 => 1, 25 => 2, 26 => 1, 28 => 1][$src] ?? 0;
        return $delay ? $d->modify("+$delay days")->format('Y-m-d') : $date;
    }

    /** Daily values with the series' fill rule applied. $pointInTime dates each value by when it was public. */
    public static function daily(array $meta, ?string $from = null, ?string $to = null, bool $pointInTime = false): array
    {
        $id = (int)$meta['id'];
        $fill = $meta['fill_method'] ?? 'none';
        $shifted = $pointInTime && self::availableOn($meta, '2001-01-01') !== '2001-01-01';
        $params = [$id];
        $where = 'series_id = ?';
        // shifted series: fetch from earlier so values published inside the window are included
        $qFrom = $from && $shifted ? (new \DateTimeImmutable($from))->modify('-400 days')->format('Y-m-d') : $from;
        if ($qFrom) { $where .= ' AND obs_date >= ?'; $params[] = $qFrom; }
        if ($to)   { $where .= ' AND obs_date <= ?'; $params[] = $to; }
        $st = Db::pdo()->prepare("SELECT obs_date, value FROM observation_daily WHERE $where ORDER BY obs_date");
        $st->execute($params);
        $raw = [];
        while ($r = $st->fetch(\PDO::FETCH_NUM)) {
            $raw[$shifted ? self::availableOn($meta, $r[0]) : $r[0]] = (float)$r[1];
        }
        if ($shifted) {
            if ($to) $raw = array_filter($raw, static fn($k) => $k <= $to, ARRAY_FILTER_USE_KEY);
            if ($from) {
                $carry = null;
                foreach ($raw as $k => $v) { if ($k < $from) { $carry = $v; unset($raw[$k]); } }
                if ($carry !== null && $fill === 'ffill' && !isset($raw[$from])) $raw = [$from => $carry] + $raw;
            }
        }
        if ($fill === 'none') {
            return $raw;
        }
        // step series: carry in the last value before the window
        if ($fill === 'ffill' && $from && !$shifted) {
            $prev = Db::one('SELECT obs_date, value FROM observation_daily WHERE series_id = ? AND obs_date < ?
                             ORDER BY obs_date DESC LIMIT 1', [$id, $from]);
            if ($prev) {
                $raw = [$from => (float)$prev['value']] + $raw;
            }
        }
        if (!$raw) return [];
        $limit = $fill === 'ffill' ? PHP_INT_MAX : 5;
        $end = $to ?: gmdate('Y-m-d');
        if ($fill !== 'ffill') {
            $end = min($end, array_key_last($raw));
        }
        return self::expand($raw, array_key_first($raw), $end, $limit);
    }

    /** Forward-fill sparse points onto every calendar day, up to $limit days. */
    public static function expand(array $raw, string $start, string $end, int $limit): array
    {
        $out = [];
        $d = new \DateTimeImmutable($start);
        $stop = new \DateTimeImmutable($end);
        $last = null; $age = 0;
        while ($d <= $stop) {
            $k = $d->format('Y-m-d');
            if (array_key_exists($k, $raw)) {
                $last = $raw[$k]; $age = 0;
                $out[$k] = $last;
            } elseif ($last !== null && $age < $limit) {
                $age++;
                $out[$k] = $last;
            }
            $d = $d->modify('+1 day');
        }
        return $out;
    }

    public static function periodKey(string $date, string $freq): string
    {
        if ($freq === 'D') return $date;
        $t = strtotime($date . ' 00:00:00 UTC');
        return match ($freq) {
            'W' => gmdate('Y-m-d', $t - ((int)gmdate('N', $t) - 1) * 86400),
            'M' => substr($date, 0, 7) . '-01',
            'Q' => substr($date, 0, 4) . '-' . str_pad((string)(intdiv((int)substr($date, 5, 2) - 1, 3) * 3 + 1), 2, '0', STR_PAD_LEFT) . '-01',
            'A' => substr($date, 0, 4) . '-01-01',
            default => $date,
        };
    }

    public static function resample(array $daily, string $freq, string $agg = 'mean'): array
    {
        if ($freq === 'D' || !$daily) return $daily;
        $buckets = [];
        foreach ($daily as $d => $v) {
            $buckets[self::periodKey($d, $freq)][] = $v;
        }
        $out = [];
        foreach ($buckets as $k => $vals) {
            $out[$k] = match ($agg) {
                'sum'  => array_sum($vals),
                'last' => end($vals),
                'max'  => max($vals),
                'min'  => min($vals),
                default => array_sum($vals) / count($vals),
            };
        }
        return $out;
    }

    public static function transform(array $pts, string $tf, string $freq = 'D'): array
    {
        if ($tf === 'level' || !$pts) return $pts;
        $keys = array_keys($pts);
        $vals = array_values($pts);
        $n = count($vals);
        $out = [];
        switch ($tf) {
            case 'diff':
            case 'pct':
                for ($i = 1; $i < $n; $i++) {
                    if ($tf === 'diff') {
                        $out[$keys[$i]] = $vals[$i] - $vals[$i - 1];
                    } elseif ($vals[$i - 1] != 0.0) {
                        $out[$keys[$i]] = 100.0 * ($vals[$i] / $vals[$i - 1] - 1.0);
                    }
                }
                return $out;
            case 'yoy':
            case 'yoy_pct':
                foreach ($pts as $d => $v) {
                    $prev = $pts[self::yearBefore($d, $freq)] ?? null;
                    if ($prev === null) continue;
                    if ($tf === 'yoy') $out[$d] = $v - $prev;
                    elseif ($prev != 0.0) $out[$d] = 100.0 * ($v / $prev - 1.0);
                }
                return $out;
            case 'index100':
                $base = null;
                foreach ($pts as $d => $v) {
                    if ($base === null && $v != 0.0) $base = $v;
                    if ($base !== null) $out[$d] = 100.0 * $v / $base;
                }
                return $out;
            case 'zscore':
                $mean = array_sum($vals) / $n;
                $var = 0.0;
                foreach ($vals as $v) $var += ($v - $mean) ** 2;
                $sd = $n > 1 ? sqrt($var / ($n - 1)) : 0.0;
                foreach ($pts as $d => $v) $out[$d] = $sd > 0 ? ($v - $mean) / $sd : 0.0;
                return $out;
        }
        return $pts;
    }

    private static function yearBefore(string $d, string $freq): string
    {
        if ($freq === 'W') {
            return gmdate('Y-m-d', strtotime($d . ' UTC') - 52 * 7 * 86400);
        }
        $y = (int)substr($d, 0, 4) - 1;
        $md = substr($d, 4);
        if ($md === '-02-29') $md = '-02-28';
        return $y . $md;
    }

    /** Full pipeline used by the API: fetch -> resample -> transform. */
    public static function get(array $meta, ?string $from, ?string $to, string $freq, string $tf): array
    {
        $daily = self::daily($meta, $from, $to);
        $res = self::resample($daily, $freq, $meta['agg_method'] ?? 'mean');
        return self::transform($res, $tf, $freq);
    }
}
