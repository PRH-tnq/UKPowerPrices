<?php
declare(strict_types=1);
// Locates the application folder that sits ABOVE the webroot.
// Default cPanel layout:  ~/ukpp_app   and   ~/public_html[/subfolder]
// If yours differs, set the UKPP_APP_DIR environment variable or edit $candidates.

$candidates = array_filter([
    getenv('UKPP_APP_DIR') ?: null,
    dirname(__DIR__) . '/ukpp_app',
    dirname(__DIR__, 2) . '/ukpp_app',
    dirname(__DIR__, 3) . '/ukpp_app',
    dirname(__DIR__) . '/app',          // repository layout (site/app beside site/public_html)
]);
foreach ($candidates as $dir) {
    if (is_file($dir . '/bootstrap.php')) {
        require $dir . '/bootstrap.php';
        return;
    }
}
http_response_code(500);
header('Content-Type: text/plain');
exit("UKPP: application folder not found. See docs/DEPLOY_CHECKLIST.md.\n");
