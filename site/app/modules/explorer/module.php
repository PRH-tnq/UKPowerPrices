<?php
declare(strict_types=1);

use Ukpp\Db;
use Ukpp\Http;
use Ukpp\HttpError;
use Ukpp\Series;
use Ukpp\Stats;

return [
    'id' => 'explorer',
    'title' => 'Explorer',
    'order' => 20,
    'icon' => 'chart',
    'script' => 'explorer.js',
    'api' => [
        // Find series by text / category / region.
        'search' => static function (): array {
            $q = Http::str('q');
            $cat = Http::str('category');
            $region = Http::str('region', null, 48);
            $where = ['s.is_active = 1'];
            $p = [];
            if ($q) {
                foreach (preg_split('/\s+/', trim($q)) as $w) {
                    $where[] = '(s.code LIKE ? OR s.name LIKE ?)';
                    $p[] = "%$w%"; $p[] = "%$w%";
                }
            }
            if ($cat) { $where[] = 's.category = ?'; $p[] = $cat; }
            if ($region) { $where[] = 's.region_code = ?'; $p[] = $region; }
            $limit = Http::int('limit', 60, 1, 200);
            return Db::all('SELECT s.id, s.code, s.name, s.category, s.unit, s.region_code, s.native_freq, s.fill_method,
                                   s.first_date, s.last_date, s.n_obs, s.is_target
                            FROM series s WHERE ' . implode(' AND ', $where) . "
                            ORDER BY s.is_target DESC, (s.category = 'capacity'), s.code LIMIT $limit", $p);
        },

        // Multi-series data: ids=1,2&from=&to=&freq=D|W|M|Q|A&transform=level|diff|pct|yoy|yoy_pct|index100|zscore
        'data' => static function (): array {
            $ids = Http::ids('ids', 12);
            if (!$ids) throw new HttpError('ids required');
            $from = Http::date('from');
            $to = Http::date('to');
            $freq = Http::oneOf('freq', Series::FREQS, 'D');
            $tf = Http::oneOf('transform', Series::TRANSFORMS, 'level');
            $metas = Series::meta($ids);
            $out = [];
            foreach ($ids as $id) {
                if (!isset($metas[$id])) continue;
                $m = $metas[$id];
                $pts = Series::get($m, $from, $to, $freq, $tf);
                $data = [];
                foreach ($pts as $d => $v) $data[] = [$d, round($v, 6)];
                $out[] = ['id' => $id, 'code' => $m['code'], 'name' => $m['name'], 'unit' => $m['unit'],
                          'category' => $m['category'], 'source' => $m['source_name'] ?? null,
                          'attribution' => $m['attribution'] ?? null, 'fill' => $m['fill_method'], 'points' => $data];
            }
            return ['freq' => $freq, 'transform' => $tf, 'series' => $out];
        },

        // Scatter of target (y) against feature (x) measured `lag` days earlier.
        'scatter' => static function (): array {
            $x = Http::int('x');
            $y = Http::int('y');
            if (!$x || !$y) throw new HttpError('x and y required');
            $lag = Http::int('lag', 0, 0, 730);
            $tf = Http::oneOf('transform', ['level', 'diff', 'yoy'], 'level');
            $from = Http::date('from');
            $to = Http::date('to');
            $metas = Series::meta([$x, $y]);
            if (count($metas) < 2) throw new HttpError('unknown series', 404);
            $sx = Series::transform(Series::daily($metas[$x], $from, $to), $tf);
            $sy = Series::transform(Series::daily($metas[$y], $from, $to), $tf);
            [$dates, $ya, $xa] = Stats::align($sy, $sx);
            $pairs = [];
            $n = count($dates);
            for ($i = $lag; $i < $n; $i++) {
                if ($ya[$i] !== null && $xa[$i - $lag] !== null) {
                    $pairs[] = [$xa[$i - $lag], $ya[$i], $dates[$i]];
                }
            }
            $r = Stats::pearsonLag($ya, $xa, $lag);
            $k = min(60, max(5, intdiv(count($pairs), 10)));
            $ne = Stats::nEff($r['n'], Stats::acf($xa, $k), Stats::acf($ya, $k));
            $ols = Stats::ols(array_map(static fn($p) => [$p[0], $p[1]], $pairs));
            // thin very dense plots for the browser, keep every point's date for tooltips
            $step = max(1, (int)ceil(count($pairs) / 6000));
            $plot = $step > 1 ? array_values(array_filter($pairs, static fn($_, $i) => $i % $step === 0, ARRAY_FILTER_USE_BOTH)) : $pairs;
            return ['x' => $metas[$x], 'y' => $metas[$y], 'lag' => $lag, 'transform' => $tf,
                    'r' => $r['r'], 'n' => $r['n'], 'n_eff' => $ne, 'p' => Stats::pValue($r['r'], $ne),
                    'ols' => $ols, 'points' => $plot, 'thinned' => $step > 1];
        },
    ],
];
