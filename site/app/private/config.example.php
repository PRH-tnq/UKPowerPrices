<?php
// UK Power Prices — site configuration.
// Copy to ukpp_app/private/config.php on the server (ABOVE the webroot) and fill in.
// Never commit the real file.

return [
    'db' => [
        'host'    => 'localhost',
        'port'    => 3306,
        'name'    => 'CPANELUSER_ukpp',
        'user'    => 'CPANELUSER_ukpp',
        'pass'    => 'CHANGE_ME',
        'charset' => 'utf8mb4',
    ],

    // Shared secret for the pipeline's HTTPS sync (sync.https.token in config.toml).
    // Generate:  php -r "echo bin2hex(random_bytes(32)), PHP_EOL;"
    'ingest_token' => 'CHANGE_ME_64_HEX_CHARS',
    // Optional: only accept ingest from these IPs (empty = any IP with the token).
    'ingest_ip_allow' => [],
    // Max decoded request size for one ingest batch (bytes).
    'ingest_max_bytes' => 32 * 1024 * 1024,

    // Site login. Generate a hash:  php -r "echo password_hash('your-password', PASSWORD_DEFAULT), PHP_EOL;"
    'auth' => [
        'enabled' => true,
        'users'   => [
            'phil' => '$2y$10$REPLACE_WITH_PASSWORD_HASH',
        ],
        'session_name' => 'ukpp_sess',
        'session_days' => 14,
    ],

    'site' => [
        'title'       => 'UK Power Prices',
        'base_url'    => '',             // '' = same origin; set if behind a sub-path
        'target_code' => 'UK.POWER.MID.BASE',
        'debug'       => false,          // true shows PHP errors in API responses — never on production
    ],

    // Modules to hide even if present in app/modules (by id).
    'modules_disabled' => [],
];
