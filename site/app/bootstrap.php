<?php
declare(strict_types=1);

/**
 * UK Power Prices — application bootstrap.
 * Lives ABOVE the webroot (e.g. ~/ukpp_app). public_html/index.php and api.php
 * locate this folder via public_html/paths.php.
 */

define('UKPP_APP', __DIR__);
define('UKPP_VERSION', '1.0.0');
// Build id written by tools/build_deploy.py — the deploy sentinel.
define('UKPP_BUILD', is_file(__DIR__ . '/build.php') ? (string)(require __DIR__ . '/build.php') : 'dev');

spl_autoload_register(static function (string $class): void {
    if (strncmp($class, 'Ukpp\\', 5) !== 0) {
        return;
    }
    $file = UKPP_APP . '/lib/' . str_replace('\\', '/', substr($class, 5)) . '.php';
    if (is_file($file)) {
        require $file;
    }
});

\Ukpp\Config::load(getenv('UKPP_CONFIG') ?: UKPP_APP . '/private/config.php');

if (!\Ukpp\Config::get('site.debug', false)) {
    ini_set('display_errors', '0');
}
error_reporting(E_ALL);
date_default_timezone_set('UTC');
