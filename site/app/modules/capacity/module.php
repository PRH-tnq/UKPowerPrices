<?php
declare(strict_types=1);

use Ukpp\Cache;
use Ukpp\Db;
use Ukpp\Http;
use Ukpp\HttpError;
use Ukpp\Series;
use Ukpp\Tech;

return [
    'id' => 'capacity',
    'title' => 'Capacity & reserves',
    'order' => 50,
    'icon' => 'layers',
    'script' => 'capacity.js',
    'api' => [
        // What capacity series exist: regions and tech groups per metric.
        'options' => static function (): array {
            // series code = <STREAM>.<METRIC>.<TECH>.<REGION SEGMENT>; segment = region code with ':' -> '_'
            $rows = Db::all("SELECT s.code, s.region_code, r.name, r.level FROM series s
                             LEFT JOIN region r ON r.code = s.region_code
                             WHERE s.category IN ('capacity','reserves')");
            $regions = []; $techs = []; $metrics = [];
            foreach ($rows as $r) {
                $parts = explode('.', $r['code']);
                if (count($parts) < 4) continue;
                $metrics[$parts[0] . '.' . $parts[1]] = true;
                if ($parts[0] === 'CAP' || $parts[0] === 'CAPE') $techs[$parts[2]] = Tech::LABEL[$parts[2]] ?? $parts[2];
                $seg = implode('.', array_slice($parts, 3));
                $regions[$seg] = ['seg' => $seg, 'region_code' => $r['region_code'] ?? $seg,
                                  'name' => $r['name'] ?? $seg, 'level' => $r['level'] ?? 'country'];
            }
            $order = ['global' => 0, 'continent' => 1, 'subregion' => 2, 'country' => 3];
            $regionList = array_values($regions);
            usort($regionList, static fn($a, $b) => [$order[$a['level']] ?? 9, $a['name']] <=> [$order[$b['level']] ?? 9, $b['name']]);
            ksort($techs);
            return ['metrics' => array_keys($metrics), 'regions' => $regionList, 'techs' => $techs];
        },

        // Stacked time series: one line per tech group for metric+region.
        'stack' => static function (): array {
            $stream = Http::oneOf('stream', ['CAP', 'CAPE', 'RES'], 'CAP');
            $metric = Http::oneOf('metric', ['OPER', 'CONS', 'FID', 'PIPE', 'OP'], 'OPER');
            $region = Http::str('region', 'GLOBAL', 48);
            $freq = Http::oneOf('freq', ['M', 'Q', 'A'], 'M');
            $from = Http::date('from', '1995-01-01');
            $aggr = Http::int('aggregates', 0) === 1;
            if (!preg_match('/^[A-Z0-9_]+$/', $region)) throw new HttpError('bad region');
            $like = $stream === 'RES' ? "RES.$metric.%.$region" : "$stream.$metric.%.$region";
            $metas = Db::all("SELECT * FROM series WHERE code LIKE ? ORDER BY code", [$like]);
            $out = [];
            foreach ($metas as $m) {
                $parts = explode('.', $m['code']);
                $tech = $parts[2];
                if (!$aggr && in_array($tech, Tech::AGGREGATES, true)) continue;
                $pts = Series::resample(Series::daily($m, $from, null), $freq, 'last');
                $data = [];
                foreach ($pts as $d => $v) $data[] = [$d, round($v, 3)];
                $out[] = ['id' => (int)$m['id'], 'code' => $m['code'], 'tech' => $tech,
                          'label' => Tech::LABEL[$tech] ?? $tech, 'unit' => $m['unit'], 'description' => $m['description'],
                          'points' => $data];
            }
            return ['stream' => $stream, 'metric' => $metric, 'region' => $region, 'freq' => $freq, 'series' => $out];
        },

        // Live pipeline from the project table with the same source precedence as the rollups.
        'pipeline' => static function (): array {
            $region = Http::str('region', 'GLOBAL', 48);
            return Cache::remember('capacity.pipeline.v2|' . $region, static function () use ($region): array {
            $w = ['pr.capacity_mw IS NOT NULL'];
            $p = [];
            if ($region !== 'GLOBAL') {
                $level = Db::val('SELECT level FROM region WHERE code = ?', [$region]);
                $col = match ($level) { 'country' => 'pr.country_iso3', 'subregion' => 'pr.subregion_code', default => 'pr.region_code' };
                $w[] = "$col = ?";
                $p[] = $region;
            }
            $codes = [];
            foreach (Db::all('SELECT id, code FROM source') as $r) $codes[(int)$r['id']] = $r['code'];
            $rows = Db::all('SELECT pr.country_iso3, pr.primary_source_id, pr.technology, pr.status, COUNT(*) n, SUM(pr.capacity_mw) mw
                             FROM project pr
                             WHERE ' . implode(' AND ', $w) . '
                             GROUP BY pr.country_iso3, pr.primary_source_id, pr.technology, pr.status', $p);
            foreach ($rows as &$r) $r['src'] = $codes[(int)$r['primary_source_id']] ?? '?';
            unset($r);
            // keep only the preferred source per (country, tech group). DUKES stations always count and take no
            // part in the choice: at sync every other source's record of a DUKES station (GEM's units, REPD's hydro)
            // is merged into the DUKES record, so what is left of those sources is plant DUKES does not list.
            // Before 5 Dec 2026 DUKES ranked last here, so GB gas, oil, coal and hydro stations were dropped.
            $best = [];
            foreach ($rows as $r) {
                if ($r['src'] === 'DUKES') continue;
                $k = ($r['country_iso3'] ?? 'UNK') . '|' . Tech::group($r['technology']);
                $best[$k] = min($best[$k] ?? 99, Tech::priority($r['src']));
            }
            $agg = [];
            foreach ($rows as $r) {
                $g = Tech::group($r['technology']);
                $k = ($r['country_iso3'] ?? 'UNK') . '|' . $g;
                if ($r['src'] !== 'DUKES' && Tech::priority($r['src']) !== ($best[$k] ?? 99)) continue;
                $agg[$g][$r['status']]['n'] = ($agg[$g][$r['status']]['n'] ?? 0) + (int)$r['n'];
                $agg[$g][$r['status']]['mw'] = ($agg[$g][$r['status']]['mw'] ?? 0) + (float)$r['mw'];
            }
            $out = [];
            foreach ($agg as $g => $statuses) {
                foreach ($statuses as $s => $v) {
                    $out[] = ['tech' => $g, 'label' => Tech::LABEL[$g] ?? $g, 'status' => $s, 'n' => $v['n'], 'mw' => round($v['mw'], 1)];
                }
            }
            return ['region' => $region, 'rows' => $out];
            });
        },
    ],
];
