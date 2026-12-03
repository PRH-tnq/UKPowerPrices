<?php
declare(strict_types=1);

use Ukpp\Config;
use Ukpp\HttpError;

/*
 * "Update all data": starts `python -m ukpp refresh` (pipeline/run_refresh.bat on Windows) in the background
 * and reports its progress from data/run/refresh_status.json. Only available in the local portal
 * (config 'local.refresh_enabled'); the hosted site never runs commands.
 */

$runDir = static function (): string {
    $root = (string)Config::get('local.project_dir', '');
    if ($root === '' || !Config::get('local.refresh_enabled', false)) {
        throw new HttpError('Updating from the portal is only available in the local portal', 403);
    }
    $dir = $root . '/data/run';
    if (!is_dir($dir)) @mkdir($dir, 0775, true);
    return $dir;
};

$readStatus = static function (string $dir): array {
    $f = $dir . '/refresh_status.json';
    if (!is_file($f)) return ['state' => 'never'];
    $s = json_decode((string)@file_get_contents($f), true);
    if (!is_array($s)) return ['state' => 'unknown'];
    $age = time() - (int)($s['updated_ts'] ?? 0);
    // a run that stopped reporting has died (window closed, PC slept): allow a new one
    if (($s['state'] ?? '') === 'starting' && $age > 300) {
        $s['state'] = 'error';
        $s['message'] = 'The update did not start. See data/run/refresh.log on your PC.';
    } elseif (($s['state'] ?? '') === 'running' && $age > 5400) {
        $s['state'] = 'error';
        $s['message'] = 'The update stopped responding. See data/run/refresh.log and data/reports/logs/pipeline.log.';
    }
    $s['age_seconds'] = $age;
    return $s;
};

return [
    'id' => 'refresh',
    'title' => 'Update',
    'nav' => false,
    'api' => [
        'status' => static function () use ($runDir, $readStatus): array {
            try {
                $dir = $runDir();
            } catch (HttpError $e) {
                return ['state' => 'disabled'];
            }
            return $readStatus($dir);
        },

        'start' => static function () use ($runDir, $readStatus): array {
            // a state-changing request: POST with a custom header, which another website cannot send
            if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST' || ($_SERVER['HTTP_X_UKPP_ACTION'] ?? '') !== 'refresh') {
                throw new HttpError('POST with X-UKPP-Action: refresh required', 405);
            }
            $dir = $runDir();
            $cur = $readStatus($dir);
            if (in_array($cur['state'] ?? '', ['starting', 'running'], true)) {
                return $cur + ['already_running' => true];
            }
            $now = time();
            $status = ['state' => 'starting', 'started_ts' => $now, 'updated_ts' => $now, 'finished_ts' => null,
                       'message' => 'Starting…', 'steps' => []];
            file_put_contents($dir . '/refresh_status.json', json_encode($status, JSON_PRETTY_PRINT));
            $root = (string)Config::get('local.project_dir');
            if (PHP_OS_FAMILY === 'Windows') {
                $bat = str_replace('/', '\\', $root . '/pipeline/run_refresh.bat');
                if (!is_file($bat)) throw new HttpError('pipeline/run_refresh.bat not found', 500);
                // minimised window, independent of this server; the batch file logs to data/run/refresh.log
                pclose(popen('start "UK Power Prices update" /MIN cmd /c ""' . $bat . '""', 'r'));
            } else {
                $cmd = (string)(Config::get('local.refresh_command')
                    ?: 'cd ' . escapeshellarg($root . '/pipeline') . ' && python3 -m ukpp refresh');
                exec('nohup sh -c ' . escapeshellarg($cmd) . ' > ' . escapeshellarg($dir . '/refresh.log') . ' 2>&1 &');
            }
            return $status;
        },
    ],
];
