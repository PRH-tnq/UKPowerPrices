<?php
declare(strict_types=1);

// Configuration for the LOCAL portal: the site runs on this PC (php -S 127.0.0.1:8088)
// and reaches the Krystal database through an SSH tunnel on 127.0.0.1.
//
// This file holds no secrets and is committed. Credentials live in local.settings.json at the
// project root, which is git-ignored. tools/local/ukpp.ps1 points UKPP_CONFIG at this file.

$file = dirname(__DIR__, 3) . '/local.settings.json';
if (!is_file($file)) {
    http_response_code(500);
    header('Content-Type: text/plain');
    exit("UKPP: local.settings.json not found at $file.\nCopy local.settings.example.json to local.settings.json and fill it in.\n");
}
// Notepad may save with a byte-order mark, which json_decode rejects.
$raw = preg_replace('/^\xEF\xBB\xBF/', '', (string)file_get_contents($file));
$s = json_decode((string)$raw, true);
if (!is_array($s)) {
    http_response_code(500);
    header('Content-Type: text/plain');
    exit('UKPP: local.settings.json is not valid JSON (' . json_last_error_msg() . ").\n"
        . "Use forward slashes in paths, e.g. C:/php/php.exe\n");
}
$db = (array)($s['database'] ?? []);
$portal = (array)($s['portal'] ?? []);

return [
    'db' => [
        'host'    => '127.0.0.1',
        'port'    => (int)($s['tunnel']['local_port'] ?? 3307),
        'name'    => (string)($db['name'] ?? ''),
        'user'    => (string)($db['user'] ?? ''),
        'pass'    => (string)($db['password'] ?? ''),
        'charset' => 'utf8mb4',
    ],
    // No web ingest in local mode: the pipeline writes straight to MySQL through the tunnel.
    'ingest_token' => '',
    'auth' => [
        // The server only listens on 127.0.0.1, so only this PC can reach it.
        // Set portal.require_login = true (and portal.users) to add a password anyway.
        'enabled'      => (bool)($portal['require_login'] ?? false),
        'users'        => (array)($portal['users'] ?? []),
        'session_name' => 'ukpp_local',
        'session_days' => 30,
    ],
    'site' => [
        'title'       => (string)($portal['title'] ?? 'UK Power Prices'),
        'base_url'    => '',
        'target_code' => 'UK.POWER.MID.BASE',
        'debug'       => (bool)($portal['debug'] ?? true),
    ],
    'modules_disabled' => [],
    // The portal runs on this PC, so it may start the pipeline ("Update all data" button).
    'local' => [
        'project_dir'     => dirname(__DIR__, 3),
        'refresh_enabled' => (bool)($portal['allow_refresh'] ?? true),
        // non-Windows only (tests): the shell command to run instead of pipeline/run_refresh.bat
        'refresh_command' => $portal['refresh_command'] ?? null,
    ],
];
