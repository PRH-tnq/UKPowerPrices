<?php
declare(strict_types=1);

require __DIR__ . '/paths.php';

use Ukpp\Auth;
use Ukpp\Http;
use Ukpp\HttpError;
use Ukpp\Ingest;
use Ukpp\Modules;

$route = (string)($_GET['r'] ?? '');

try {
    if ($route === 'ingest') {
        Ingest::handle();                       // token-authenticated, no session
    }
    if ($route === 'health') {
        Http::json(['ok' => true, 'version' => UKPP_VERSION, 'build' => UKPP_BUILD, 'time' => gmdate('c')]);
    }
    Auth::requireUser();
    session_write_close();                      // release the session lock for parallel API calls
    Http::json(['ok' => true, 'data' => Modules::dispatch($route)]);
} catch (HttpError $e) {
    Http::json(['ok' => false, 'error' => $e->getMessage()], $e->status);
} catch (\Throwable $e) {
    error_log('UKPP API ' . $route . ': ' . $e->getMessage() . ' @ ' . $e->getFile() . ':' . $e->getLine());
    $msg = \Ukpp\Config::get('site.debug', false) ? $e->getMessage() : 'Server error';
    Http::json(['ok' => false, 'error' => $msg], 500);
}
