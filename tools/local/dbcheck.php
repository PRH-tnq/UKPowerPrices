<?php
declare(strict_types=1);
// Used by `ukpp-local check`: log in to the database through the tunnel and report what is there.
// Exit codes: 0 ok, 2 cannot connect.

$cfg = require dirname(__DIR__, 2) . '/site/app/private/config.local.php';
$d = $cfg['db'];
try {
    $pdo = new PDO(
        sprintf('mysql:host=%s;port=%d;dbname=%s;charset=utf8mb4', $d['host'], $d['port'], $d['name']),
        $d['user'], $d['pass'],
        [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_TIMEOUT => 15]
    );
} catch (PDOException $e) {
    fwrite(STDERR, $e->getMessage() . "\n");
    exit(2);
}
$tables = $pdo->query('SHOW TABLES')->fetchAll(PDO::FETCH_COLUMN);
echo 'server=' . $pdo->query('SELECT VERSION()')->fetchColumn() . "\n";
echo 'tables=' . count($tables) . "\n";
$migrations = in_array('schema_migrations', $tables, true)
    ? $pdo->query('SELECT version FROM schema_migrations ORDER BY version')->fetchAll(PDO::FETCH_COLUMN)
    : [];
echo 'migrations=' . implode(',', $migrations) . "\n";
if (in_array('observation_daily', $tables, true)) {
    echo 'observations=' . $pdo->query('SELECT COUNT(*) FROM observation_daily')->fetchColumn() . "\n";
    echo 'projects=' . $pdo->query('SELECT COUNT(*) FROM project')->fetchColumn() . "\n";
}
