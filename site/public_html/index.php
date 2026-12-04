<?php
declare(strict_types=1);

require __DIR__ . '/paths.php';

use Ukpp\Auth;
use Ukpp\Config;
use Ukpp\Modules;

$title = (string)Config::get('site.title', 'UK Power Prices');
$e = static fn(string $s): string => htmlspecialchars($s, ENT_QUOTES, 'UTF-8');

// --- login / logout -----------------------------------------------------------
if (isset($_GET['logout'])) {
    Auth::logout();
    header('Location: ./');
    exit;
}
$loginError = null;
if (Auth::enabled() && ($_SERVER['REQUEST_METHOD'] ?? '') === 'POST' && isset($_POST['username'])) {
    if (Auth::login((string)$_POST['username'], (string)($_POST['password'] ?? ''), (string)($_POST['csrf'] ?? ''))) {
        header('Location: ./');
        exit;
    }
    $loginError = 'Sign-in failed. Check your details and try again.';
}
$user = Auth::user();
$v = UKPP_VERSION;
header('X-Frame-Options: DENY');
header('Referrer-Policy: same-origin');
header("Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'");

if ($user === null):
    $csrf = Auth::csrf(); ?>
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title><?= $e($title) ?> — sign in</title>
<link rel="stylesheet" href="assets/css/app.css?v=<?= $v ?>">
</head>
<body class="login-page">
<form class="login-card" method="post" autocomplete="on">
  <div class="brand"><span class="brand-mark" aria-hidden="true"></span><?= $e($title) ?></div>
  <p class="muted">Private analytics workspace</p>
  <?php if ($loginError): ?><p class="error" role="alert"><?= $e($loginError) ?></p><?php endif; ?>
  <label>Username<input name="username" required autocomplete="username"></label>
  <label>Password<input name="password" type="password" required autocomplete="current-password"></label>
  <input type="hidden" name="csrf" value="<?= $e($csrf) ?>">
  <button type="submit" class="btn primary">Sign in</button>
</form>
</body>
</html>
<?php
    exit;
endif;

$modules = Modules::manifest();
$boot = [
    'title' => $title,
    'user' => $user,
    'authEnabled' => Auth::enabled(),
    'target' => Config::get('site.target_code', 'UK.POWER.MID.BASE'),
    'modules' => $modules,
    'version' => $v,
];
?>
<!doctype html>
<html lang="en">
<head>
<!-- ukpp-build: <?= $e(UKPP_BUILD) ?> -->
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title><?= $e($title) ?></title>
<link rel="stylesheet" href="assets/css/app.css?v=<?= $v ?>">
</head>
<body>
<div class="app">
  <aside class="sidebar" id="sidebar">
    <div class="brand"><span class="brand-mark" aria-hidden="true"></span><span><?= $e($title) ?></span></div>
    <nav id="nav" aria-label="Sections"></nav>
    <div class="sidebar-foot">
      <button class="btn ghost small" id="themeToggle" type="button" title="Toggle light/dark">Theme</button>
      <?php if (Auth::enabled()): ?><a class="btn ghost small" href="?logout=1">Sign out</a><?php endif; ?>
      <div class="muted tiny">v<?= $e($v) ?> · build <?= $e(UKPP_BUILD) ?></div>
    </div>
  </aside>
  <main class="main">
    <header class="topbar">
      <button class="btn ghost small menu-btn" id="menuBtn" type="button" aria-label="Menu">Menu</button>
      <h1 id="pageTitle">Loading…</h1>
      <div class="topbar-right" id="freshness"></div>
      <div class="topbar-actions" id="topbarActions"></div>
    </header>
    <section id="view" class="view" aria-live="polite"></section>
  </main>
</div>
<script id="boot" type="application/json"><?= json_encode($boot, JSON_HEX_TAG | JSON_HEX_AMP | JSON_UNESCAPED_SLASHES) ?></script>
<script src="assets/vendor/chart.umd.min.js?v=<?= $v ?>"></script>
<script src="assets/vendor/chartjs-adapter-date-fns.bundle.min.js?v=<?= $v ?>"></script>
<script src="assets/vendor/hammer.min.js?v=<?= $v ?>"></script>
<script src="assets/vendor/chartjs-plugin-zoom.min.js?v=<?= $v ?>"></script>
<script src="assets/js/core.js?v=<?= $v ?>"></script>
<?php foreach ($modules as $m): if (!empty($m['script'])): ?>
<script src="assets/modules/<?= $e($m['script']) ?>?v=<?= $v ?>"></script>
<?php endif; endforeach; ?>
<script src="assets/js/start.js?v=<?= $v ?>"></script>
</body>
</html>
