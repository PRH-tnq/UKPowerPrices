<?php
declare(strict_types=1);

namespace Ukpp;

/** Minimal session login for a private analytics site. */
final class Auth
{
    public static function start(): void
    {
        if (session_status() === PHP_SESSION_ACTIVE) {
            return;
        }
        $days = (int)Config::get('auth.session_days', 14);
        $secure = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
            || (($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https');
        session_name((string)Config::get('auth.session_name', 'ukpp_sess'));
        session_set_cookie_params([
            'lifetime' => $days * 86400, 'path' => '/', 'secure' => $secure,
            'httponly' => true, 'samesite' => 'Lax',
        ]);
        ini_set('session.gc_maxlifetime', (string)($days * 86400));
        session_start();
    }

    public static function enabled(): bool
    {
        return (bool)Config::get('auth.enabled', true);
    }

    public static function user(): ?string
    {
        if (!self::enabled()) {
            return 'local';
        }
        self::start();
        return $_SESSION['ukpp_user'] ?? null;
    }

    public static function csrf(): string
    {
        self::start();
        if (empty($_SESSION['ukpp_csrf'])) {
            $_SESSION['ukpp_csrf'] = bin2hex(random_bytes(24));
        }
        return $_SESSION['ukpp_csrf'];
    }

    public static function login(string $user, string $pass, string $csrf): bool
    {
        self::start();
        if (!hash_equals($_SESSION['ukpp_csrf'] ?? '', $csrf)) {
            return false;
        }
        // simple throttle: 5 attempts per 10 minutes per session
        $now = time();
        $_SESSION['ukpp_attempts'] = array_values(array_filter($_SESSION['ukpp_attempts'] ?? [],
            static fn($t) => $t > $now - 600));
        if (count($_SESSION['ukpp_attempts']) >= 5) {
            return false;
        }
        $users = (array)Config::get('auth.users', []);
        $hash = $users[$user] ?? null;
        if (is_string($hash) && password_verify($pass, $hash)) {
            session_regenerate_id(true);
            $_SESSION['ukpp_user'] = $user;
            $_SESSION['ukpp_attempts'] = [];
            return true;
        }
        $_SESSION['ukpp_attempts'][] = $now;
        usleep(400000);
        return false;
    }

    public static function logout(): void
    {
        self::start();
        $_SESSION = [];
        session_destroy();
    }

    public static function requireUser(): string
    {
        $u = self::user();
        if ($u === null) {
            throw new HttpError('Not signed in', 401);
        }
        return $u;
    }
}
