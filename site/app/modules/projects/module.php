<?php
declare(strict_types=1);

use Ukpp\Cache;
use Ukpp\Db;
use Ukpp\Http;
use Ukpp\HttpError;

$milestones = ['first_mention', 'announced', 'discovery', 'planning_submitted', 'planning_refused',
    'planning_approved', 'planning_expired', 'appeal_lodged', 'appeal_granted', 'support_awarded', 'fid',
    'construction_start', 'construction_end', 'first_power', 'commissioned', 'production_start', 'cancelled',
    'decommissioned'];

/** Shared filter builder for search + summary. */
$filters = static function () use ($milestones): array {
    $w = ['1=1'];
    $p = [];
    if ($q = Http::str('q')) {
        if (mb_strlen($q) >= 3) {
            $w[] = 'MATCH(pr.name, pr.phase_name, pr.operator, pr.owners) AGAINST (? IN BOOLEAN MODE)';
            $p[] = implode(' ', array_map(static fn($t) => '+' . preg_replace('/[^\p{L}\p{N}_-]/u', '', $t) . '*',
                preg_split('/\s+/', trim($q))));
        } else {
            $w[] = 'pr.name LIKE ?';
            $p[] = "%$q%";
        }
    }
    foreach (['sector' => 'pr.sector', 'technology' => 'pr.technology', 'status' => 'pr.status',
              'country' => 'pr.country_iso3', 'region' => 'pr.region_code', 'subregion' => 'pr.subregion_code',
              'onshore_offshore' => 'pr.onshore_offshore', 'revenue_model' => 'pr.revenue_model',
              'nation' => 'pr.uk_nation'] as $k => $col) {
        $v = Http::str($k, null, 400);
        if ($v === null) continue;
        $vals = array_values(array_filter(array_map('trim', explode(',', $v))));
        if (!$vals) continue;
        $w[] = "$col IN (" . implode(',', array_fill(0, count($vals), '?')) . ')';
        array_push($p, ...$vals);
    }
    if ($src = Http::str('source')) {
        $w[] = 'pr.primary_source_id = (SELECT id FROM source WHERE code = ?)';
        $p[] = $src;
    }
    if (($min = Http::float('min_mw')) !== null) { $w[] = 'pr.capacity_mw >= ?'; $p[] = $min; }
    if (($max = Http::float('max_mw')) !== null) { $w[] = 'pr.capacity_mw <= ?'; $p[] = $max; }
    // milestone date window, e.g. ms=fid&ms_from=2015-01-01&ms_to=2020-12-31
    $ms = Http::str('ms');
    if ($ms && in_array($ms, $milestones, true)) {
        $sub = 'EXISTS (SELECT 1 FROM project_milestone m WHERE m.project_id = pr.id AND m.milestone = ? AND m.is_estimate = 0';
        $p[] = $ms;
        if ($f = Http::date('ms_from')) { $sub .= ' AND m.event_date >= ?'; $p[] = $f; }
        if ($t = Http::date('ms_to')) { $sub .= ' AND m.event_date <= ?'; $p[] = $t; }
        $w[] = $sub . ')';
    }
    return [implode(' AND ', $w), $p];
};

/** Best actual date per milestone for a set of project ids. */
$datesFor = static function (array $ids): array {
    if (!$ids) return [];
    $ph = implode(',', array_fill(0, count($ids), '?'));
    $rows = Db::all("SELECT project_id, milestone, event_date, date_precision, is_estimate,
                            FIELD(date_precision,'day','month','quarter','year') AS pr
                     FROM project_milestone WHERE project_id IN ($ph)
                     ORDER BY project_id, milestone, is_estimate, pr, event_date", $ids);
    $out = [];
    foreach ($rows as $r) {
        $pid = (string)$r['project_id'];
        if (!isset($out[$pid][$r['milestone']])) {
            $out[$pid][$r['milestone']] = ['date' => $r['event_date'], 'precision' => $r['date_precision'],
                                           'estimate' => (int)$r['is_estimate']];
        }
    }
    return $out;
};

/** Source codes by id: joined in PHP, because joining `source` in SQL made MariaDB scan every project. */
$sourceCodes = static function (): array {
    static $map = null;
    if ($map === null) {
        $map = [];
        foreach (Db::all('SELECT id, code FROM source') as $r) $map[(int)$r['id']] = $r['code'];
    }
    return $map;
};

$sorts = [
    'capacity' => 'pr.capacity_mw IS NULL, pr.capacity_mw DESC',
    'name' => 'pr.name ASC',
    'country' => 'pr.country_iso3 ASC, pr.name ASC',
    'updated' => 'pr.updated_at DESC',
    'reserves' => 'pr.reserves_oil_mmbbl IS NULL, pr.reserves_oil_mmbbl DESC',
];

return [
    'id' => 'projects',
    'title' => 'Projects',
    'order' => 40,
    'icon' => 'grid',
    'script' => 'projects.js',
    'api' => [
        'search' => static function () use ($filters, $datesFor, $sorts, $sourceCodes): array {
            [$w, $p] = $filters();
            $page = Http::int('page', 1, 1, 100000);
            $per = Http::int('per_page', 50, 10, 200);
            $sort = $sorts[Http::str('sort', 'capacity')] ?? $sorts['capacity'];
            $from = 'FROM project pr';
            $total = (int)Db::val("SELECT COUNT(*) $from WHERE $w", $p);
            $rows = Db::all("SELECT pr.id, pr.uid, pr.name, pr.phase_name, pr.sector, pr.technology, pr.status,
                                    pr.country_iso3, pr.region_code, pr.capacity_value, pr.capacity_unit, pr.capacity_mw,
                                    pr.storage_mwh, pr.reserves_oil_mmbbl, pr.reserves_gas_bcm, pr.operator,
                                    pr.revenue_model, pr.primary_source_id
                             $from WHERE $w ORDER BY $sort LIMIT $per OFFSET " . (($page - 1) * $per), $p);
            $dates = $datesFor(array_map(static fn($r) => $r['id'], $rows));
            $codes = $sourceCodes();
            foreach ($rows as &$r) {
                $r['source_code'] = $codes[(int)$r['primary_source_id']] ?? '?';
                $r['id'] = (string)$r['id'];          // BIGINT: keep exact in JavaScript
                $r['dates'] = $dates[$r['id']] ?? new stdClass();
            }
            return ['total' => $total, 'page' => $page, 'per_page' => $per, 'rows' => $rows];
        },

        'summary' => static function () use ($filters): array {
            [$w, $p] = $filters();
            return Cache::remember('projects.summary|' . $w . '|' . json_encode($p), static function () use ($w, $p): array {
            $from = 'FROM project pr';
            $byStatus = Db::all("SELECT pr.status, COUNT(*) n, SUM(pr.capacity_mw) mw $from WHERE $w GROUP BY pr.status", $p);
            $byTech = Db::all("SELECT pr.technology, COUNT(*) n, SUM(pr.capacity_mw) mw $from WHERE $w
                               GROUP BY pr.technology ORDER BY mw DESC", $p);
            // one pass over the milestone index for all four lifecycle events
            $rows = Db::all("SELECT m.milestone, YEAR(m.event_date) y, COUNT(*) n, SUM(pr.capacity_mw) mw
                             FROM project_milestone m JOIN project pr ON pr.id = m.project_id
                             WHERE m.milestone IN ('commissioned','fid','construction_start','first_mention')
                               AND m.is_estimate = 0 AND $w
                             GROUP BY m.milestone, y ORDER BY y", $p);
            $years = ['commissioned' => [], 'fid' => [], 'construction_start' => [], 'first_mention' => []];
            foreach ($rows as $r) {
                $years[$r['milestone']][] = ['y' => $r['y'], 'n' => $r['n'], 'mw' => $r['mw']];
            }
            return ['by_status' => $byStatus, 'by_tech' => $byTech, 'by_year' => $years];
            });
        },

        'get' => static function () use ($datesFor): array {
            $id = Http::str('id', null, 24);
            if (!$id || !ctype_digit($id)) throw new HttpError('id required');
            $pr = Db::one('SELECT pr.*, src.code AS source_code, src.name AS source_name, src.attribution, src.licence
                           FROM project pr JOIN source src ON src.id = pr.primary_source_id WHERE pr.id = ?', [$id]);
            if (!$pr) throw new HttpError('not found', 404);
            $pr['id'] = (string)$pr['id'];
            $ms = Db::all('SELECT m.milestone, m.event_date, m.date_precision, m.is_estimate, m.note, s.code AS source_code
                           FROM project_milestone m JOIN source s ON s.id = m.source_id
                           WHERE m.project_id = ? ORDER BY m.event_date', [$id]);
            $attrs = Db::all('SELECT a.attr_key, a.value_text, a.value_num, a.unit, s.code AS source_code
                              FROM project_attribute a JOIN source s ON s.id = a.source_id
                              WHERE a.project_id = ? ORDER BY a.attr_key', [$id]);
            $phases = [];
            if (!empty($pr['parent_uid'])) {
                $phases = Db::all('SELECT CAST(id AS CHAR) id, name, phase_name, status, capacity_mw FROM project
                                   WHERE parent_uid = ? ORDER BY phase_name LIMIT 100', [$pr['parent_uid']]);
            }
            return ['project' => $pr, 'milestones' => $ms, 'attributes' => $attrs, 'phases' => $phases];
        },

        'facets' => static function (): array {
            // UK nation (ENG, SCT, WLS, NIR; migration 010): empty until the column exists
            $nation = static function (): array {
                try {
                    return Db::all('SELECT uk_nation v, COUNT(*) n FROM project WHERE uk_nation IS NOT NULL GROUP BY uk_nation ORDER BY n DESC');
                } catch (\Throwable $e) { return []; }
            };
            return Cache::remember('projects.facets.v2', static fn(): array => [
                'nation' => $nation(),
                'sector' => Db::all('SELECT sector v, COUNT(*) n FROM project GROUP BY sector ORDER BY n DESC'),
                'technology' => Db::all('SELECT technology v, COUNT(*) n FROM project GROUP BY technology ORDER BY n DESC'),
                'status' => Db::all('SELECT status v, COUNT(*) n FROM project GROUP BY status ORDER BY n DESC'),
                'region' => Db::all('SELECT region_code v, COUNT(*) n FROM project WHERE region_code IS NOT NULL
                                     GROUP BY region_code ORDER BY n DESC'),
                'country' => Db::all('SELECT p.country_iso3 v, r.name label, COUNT(*) n FROM project p
                                      LEFT JOIN region r ON r.code = p.country_iso3
                                      WHERE p.country_iso3 IS NOT NULL GROUP BY p.country_iso3, r.name ORDER BY n DESC LIMIT 250'),
                'source' => Db::all('SELECT s.code v, s.name label, COUNT(*) n FROM project p JOIN source s ON s.id = p.primary_source_id
                                     GROUP BY s.code, s.name ORDER BY n DESC'),
            ]);
        },
    ],
];
