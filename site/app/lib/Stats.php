<?php
declare(strict_types=1);

namespace Ukpp;

/**
 * Statistics for on-demand analysis in the browser: aligned correlation with
 * lead/lag, autocorrelation-adjusted significance (Pyper & Peterman 1998) and
 * simple OLS — consistent with the Python correlation engine.
 */
final class Stats
{
    /** Align two date-keyed series on calendar days -> [dates[], a[], b[]] with nulls for gaps. */
    public static function align(array $a, array $b): array
    {
        if (!$a || !$b) return [[], [], []];
        $start = max(array_key_first($a), array_key_first($b));
        $end = min(array_key_last($a), array_key_last($b));
        if ($start > $end) return [[], [], []];
        $dates = []; $xa = []; $xb = [];
        $d = new \DateTimeImmutable($start);
        $stop = new \DateTimeImmutable($end);
        while ($d <= $stop) {
            $k = $d->format('Y-m-d');
            $dates[] = $k;
            $xa[] = $a[$k] ?? null;
            $xb[] = $b[$k] ?? null;
            $d = $d->modify('+1 day');
        }
        return [$dates, $xa, $xb];
    }

    /** Pearson r of y[i] with x[i-lag] over pairwise-complete observations. */
    public static function pearsonLag(array $y, array $x, int $lag): array
    {
        $n = 0; $sx = $sy = $sxx = $syy = $sxy = 0.0;
        $len = count($y);
        for ($i = max(0, $lag); $i < $len; $i++) {
            $j = $i - $lag;
            if ($j < 0 || $j >= $len) continue;
            $yv = $y[$i]; $xv = $x[$j];
            if ($yv === null || $xv === null) continue;
            $n++; $sx += $xv; $sy += $yv; $sxx += $xv * $xv; $syy += $yv * $yv; $sxy += $xv * $yv;
        }
        if ($n < 3) return ['r' => null, 'n' => $n];
        $cov = $sxy - $sx * $sy / $n;
        $vx = $sxx - $sx * $sx / $n;
        $vy = $syy - $sy * $sy / $n;
        if ($vx <= 0 || $vy <= 0) return ['r' => null, 'n' => $n];
        return ['r' => $cov / sqrt($vx * $vy), 'n' => $n];
    }

    public static function acf(array $x, int $maxLag): array
    {
        $out = [];
        for ($k = 1; $k <= $maxLag; $k++) {
            $out[$k] = self::pearsonLag($x, $x, $k)['r'] ?? 0.0;
        }
        return $out;
    }

    public static function nEff(int $n, array $acfX, array $acfY): float
    {
        if ($n < 3) return (float)$n;
        $s = 0.0;
        foreach ($acfX as $j => $rx) {
            $ry = $acfY[$j] ?? 0.0;
            $s += (($n - $j) / $n) * $rx * $ry;
        }
        $inv = 1.0 / $n + (2.0 / $n) * $s;
        $ne = $inv > 0 ? 1.0 / $inv : (float)$n;
        return max(3.0, min((float)$n, $ne));
    }

    /** Two-sided p-value for correlation r with effective sample size ne. */
    public static function pValue(?float $r, float $ne): ?float
    {
        if ($r === null) return null;
        $df = max(1.0, $ne - 2.0);
        $r = max(-0.999999, min(0.999999, $r));
        $t = abs($r) * sqrt($df / (1 - $r * $r));
        // p = I_{df/(df+t^2)}(df/2, 1/2)
        return self::betaInc($df / ($df + $t * $t), $df / 2.0, 0.5);
    }

    /** Regularised incomplete beta I_x(a,b) (Numerical Recipes continued fraction). */
    public static function betaInc(float $x, float $a, float $b): float
    {
        if ($x <= 0.0) return 0.0;
        if ($x >= 1.0) return 1.0;
        $lbeta = self::lgamma($a + $b) - self::lgamma($a) - self::lgamma($b) + $a * log($x) + $b * log(1.0 - $x);
        if ($x < ($a + 1.0) / ($a + $b + 2.0)) {
            return exp($lbeta) * self::betacf($x, $a, $b) / $a;
        }
        return 1.0 - exp($lbeta) * self::betacf(1.0 - $x, $b, $a) / $b;
    }

    private static function betacf(float $x, float $a, float $b): float
    {
        $qab = $a + $b; $qap = $a + 1.0; $qam = $a - 1.0;
        $c = 1.0; $d = 1.0 - $qab * $x / $qap;
        if (abs($d) < 1e-300) $d = 1e-300;
        $d = 1.0 / $d; $h = $d;
        for ($m = 1; $m <= 300; $m++) {
            $m2 = 2 * $m;
            $aa = $m * ($b - $m) * $x / (($qam + $m2) * ($a + $m2));
            $d = 1.0 + $aa * $d; if (abs($d) < 1e-300) $d = 1e-300;
            $c = 1.0 + $aa / $c; if (abs($c) < 1e-300) $c = 1e-300;
            $d = 1.0 / $d; $h *= $d * $c;
            $aa = -($a + $m) * ($qab + $m) * $x / (($a + $m2) * ($qap + $m2));
            $d = 1.0 + $aa * $d; if (abs($d) < 1e-300) $d = 1e-300;
            $c = 1.0 + $aa / $c; if (abs($c) < 1e-300) $c = 1e-300;
            $d = 1.0 / $d; $del = $d * $c; $h *= $del;
            if (abs($del - 1.0) < 3e-12) break;
        }
        return $h;
    }

    private static function lgamma(float $x): float
    {
        // Lanczos approximation
        static $g = 7;
        static $c = [0.99999999999980993, 676.5203681218851, -1259.1392167224028, 771.32342877765313,
            -176.61502916214059, 12.507343278686905, -0.13857109526572012, 9.9843695780195716e-6,
            1.5056327351493116e-7];
        if ($x < 0.5) {
            return log(M_PI / abs(sin(M_PI * $x))) - self::lgamma(1.0 - $x);
        }
        $x -= 1.0;
        $a = $c[0];
        $t = $x + $g + 0.5;
        for ($i = 1; $i < $g + 2; $i++) {
            $a += $c[$i] / ($x + $i);
        }
        return 0.5 * log(2 * M_PI) + ($x + 0.5) * log($t) - $t + log($a);
    }

    /** OLS y = a + b x over pairs (for scatter plots). */
    public static function ols(array $pairs): ?array
    {
        $n = count($pairs);
        if ($n < 3) return null;
        $sx = $sy = $sxx = $sxy = 0.0;
        foreach ($pairs as [$x, $y]) { $sx += $x; $sy += $y; $sxx += $x * $x; $sxy += $x * $y; }
        $den = $n * $sxx - $sx * $sx;
        if ($den == 0.0) return null;
        $b = ($n * $sxy - $sx * $sy) / $den;
        return ['intercept' => ($sy - $b * $sx) / $n, 'slope' => $b];
    }
}
