<?php
declare(strict_types=1);

namespace Ukpp;

/**
 * Feature modules are discovered from app/modules/<id>/module.php.
 *
 * A module file returns an array:
 *   [
 *     'id'     => 'explorer',          // unique, [a-z0-9_]
 *     'title'  => 'Explorer',
 *     'order'  => 20,                   // nav position
 *     'nav'    => true,                 // show in the sidebar
 *     'icon'   => 'chart',              // see assets/js/core.js ICONS
 *     'script' => 'explorer.js',        // file in public_html/assets/modules/
 *     'api'    => [ 'action' => fn() => [...] ],   // served at api.php?r=<id>.<action>
 *   ]
 *
 * To add a feature: create app/modules/<id>/module.php and
 * public_html/assets/modules/<id>.js — nothing else needs to change.
 */
final class Modules
{
    private static ?array $all = null;

    public static function all(): array
    {
        if (self::$all !== null) return self::$all;
        $disabled = (array)Config::get('modules_disabled', []);
        $mods = [];
        foreach (glob(UKPP_APP . '/modules/*/module.php') ?: [] as $file) {
            $m = require $file;
            if (!is_array($m) || empty($m['id']) || !preg_match('/^[a-z0-9_]+$/', $m['id'])) {
                continue;
            }
            if (in_array($m['id'], $disabled, true)) continue;
            $m += ['title' => $m['id'], 'order' => 100, 'nav' => true, 'icon' => 'dot', 'script' => null, 'api' => []];
            $mods[$m['id']] = $m;
        }
        uasort($mods, static fn($a, $b) => $a['order'] <=> $b['order']);
        return self::$all = $mods;
    }

    /** Public descriptor list for the front end (no callables). */
    public static function manifest(): array
    {
        $out = [];
        foreach (self::all() as $m) {
            $out[] = ['id' => $m['id'], 'title' => $m['title'], 'order' => $m['order'], 'nav' => (bool)$m['nav'],
                      'icon' => $m['icon'], 'script' => $m['script']];
        }
        return $out;
    }

    public static function dispatch(string $route): mixed
    {
        if (!preg_match('/^([a-z0-9_]+)\.([a-z0-9_]+)$/', $route, $m)) {
            throw new HttpError('Bad route', 400);
        }
        $mod = self::all()[$m[1]] ?? null;
        $fn = $mod['api'][$m[2]] ?? null;
        if (!is_callable($fn)) {
            throw new HttpError("Unknown endpoint {$route}", 404);
        }
        return $fn();
    }
}
