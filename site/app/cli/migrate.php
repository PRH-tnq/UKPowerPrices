<?php
declare(strict_types=1);
// Apply pending database migrations.
// On Krystal (cPanel Terminal or SSH):   cd ~/ukpp_app && /usr/local/bin/php cli/migrate.php
// Run this BEFORE deploying PHP that reads new columns.

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit("CLI only\n");
}
require dirname(__DIR__) . '/bootstrap.php';

$pending = \Ukpp\Migrations::pending();
if (!$pending) {
    echo "Nothing to do. Applied: " . implode(', ', \Ukpp\Migrations::applied()) . PHP_EOL;
    exit(0);
}
try {
    $ran = \Ukpp\Migrations::run(static fn(string $m) => print($m . PHP_EOL));
    echo 'Done: ' . implode(', ', $ran) . PHP_EOL;
} catch (\Throwable $e) {
    fwrite(STDERR, 'Migration failed: ' . $e->getMessage() . PHP_EOL);
    exit(1);
}
