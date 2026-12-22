<?php
declare(strict_types=1);

define('KZF_RUNTIME', getenv('KZF_WEB_RUNTIME') ?: '/run/kienzlefon-webinterface');
define('KZF_STATE', KZF_RUNTIME . '/state.json');
define('KZF_PASSWORD_HASH', KZF_RUNTIME . '/password.hash');
define('KZF_INBOX', KZF_RUNTIME . '/inbox');
define('KZF_STATUS', KZF_RUNTIME . '/status');
define('KZF_AUDIO', KZF_RUNTIME . '/audio');

function json_response(array $value, int $status = 200): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

function read_json_file(string $path): ?array
{
    if (!is_file($path) || !is_readable($path)) {
        return null;
    }
    $contents = file_get_contents($path);
    if ($contents === false) {
        return null;
    }
    $value = json_decode($contents, true, 64, JSON_INVALID_UTF8_SUBSTITUTE);
    return is_array($value) ? $value : null;
}

function h(mixed $value): string
{
    return htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function csrf_token(): string
{
    if (!isset($_SESSION['csrf']) || !is_string($_SESSION['csrf'])) {
        $_SESSION['csrf'] = bin2hex(random_bytes(32));
    }
    return $_SESSION['csrf'];
}

function require_csrf(): void
{
    $provided = $_SERVER['HTTP_X_CSRF_TOKEN'] ?? $_POST['csrf'] ?? '';
    if (!is_string($provided) || !hash_equals(csrf_token(), $provided)) {
        json_response(['ok' => false, 'error' => 'Ungültige Sicherheitsprüfung.'], 403);
    }
}

function login_throttle(int $mode): array
{
    $fallback = [
        'attempts' => (int)($_SESSION['attempts'] ?? 0),
        'blocked_until' => (int)($_SESSION['blocked_until'] ?? 0),
        'updated_at' => time(),
    ];
    $directory = KZF_RUNTIME . '/sessions';
    if (!is_dir($directory) || !is_writable($directory)) {
        if ($mode > 0) {
            $fallback['attempts']++;
            if ($fallback['attempts'] >= 5) {
                $fallback['blocked_until'] = time() + min(300, 15 * ($fallback['attempts'] - 4));
            }
        } elseif ($mode < 0) {
            $fallback['attempts'] = 0;
            $fallback['blocked_until'] = 0;
        }
        $_SESSION['attempts'] = $fallback['attempts'];
        $_SESSION['blocked_until'] = $fallback['blocked_until'];
        return $fallback;
    }
    $address = (string)($_SERVER['REMOTE_ADDR'] ?? 'unbekannt');
    $path = $directory . '/login-' . hash('sha256', $address) . '.json';
    $handle = @fopen($path, 'c+');
    if ($handle === false || !flock($handle, LOCK_EX)) {
        if (is_resource($handle)) {
            fclose($handle);
        }
        return $fallback;
    }
    @chmod($path, 0600);
    try {
        rewind($handle);
        $stored = json_decode(stream_get_contents($handle) ?: '{}', true);
        $value = is_array($stored) ? $stored : [];
        $attempts = (int)($value['attempts'] ?? 0);
        $blockedUntil = (int)($value['blocked_until'] ?? 0);
        $updatedAt = (int)($value['updated_at'] ?? 0);
        if ($updatedAt < time() - 900) {
            $attempts = 0;
            $blockedUntil = 0;
        }
        if ($mode > 0) {
            $attempts++;
            if ($attempts >= 5) {
                $blockedUntil = time() + min(300, 15 * ($attempts - 4));
            }
        } elseif ($mode < 0) {
            $attempts = 0;
            $blockedUntil = 0;
        }
        $result = ['attempts' => $attempts, 'blocked_until' => $blockedUntil, 'updated_at' => time()];
        ftruncate($handle, 0);
        rewind($handle);
        fwrite($handle, json_encode($result, JSON_UNESCAPED_SLASHES) . "\n");
        fflush($handle);
        return $result;
    } finally {
        flock($handle, LOCK_UN);
        fclose($handle);
    }
}

function queue_job(array $payload): string
{
    if (!is_dir(KZF_INBOX) || !is_writable(KZF_INBOX)) {
        throw new RuntimeException('Der sichere Auftragsordner ist nicht verfügbar.');
    }
    if (count(glob(KZF_INBOX . '/job-*.json') ?: []) >= 64) {
        throw new RuntimeException('Die Auftragswarteschlange ist voll. Bitte später erneut versuchen.');
    }
    $allowed = [
        'save', 'save_commander', 'control_link', 'save_phone', 'delete_phone', 'save_line', 'delete_line',
        'save_routing_policy', 'set_local_member', 'preview_google_rate', 'save_google_rate',
        'record',
        'activate_candidate',
        'regenerate_prompt',
        'save_override_preset',
        'record_override_preset',
        'delete_override_preset',
    ];
    if (!isset($payload['action']) || !in_array($payload['action'], $allowed, true)) {
        throw new RuntimeException('Diese Aktion ist nicht freigegeben.');
    }
    $jobId = bin2hex(random_bytes(16));
    $payload['id'] = $jobId;
    $temporary = KZF_INBOX . '/.' . $jobId . '.tmp';
    $target = KZF_INBOX . '/job-' . $jobId . '.json';
    $encoded = json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    if ($encoded === false || strlen($encoded) > 262144) {
        throw new RuntimeException('Der Auftrag ist zu groß oder ungültig.');
    }
    $previousMask = umask(0077);
    try {
        $handle = @fopen($temporary, 'x+b');
    } finally {
        umask($previousMask);
    }
    if ($handle === false) {
        throw new RuntimeException('Der Auftrag konnte nicht sicher angelegt werden.');
    }
    try {
        if (fwrite($handle, $encoded . "\n") !== strlen($encoded) + 1) {
            throw new RuntimeException('Der Auftrag konnte nicht geschrieben werden.');
        }
        fflush($handle);
        if (function_exists('fsync')) {
            fsync($handle);
        }
    } catch (Throwable $error) {
        @unlink($temporary);
        throw $error;
    } finally {
        fclose($handle);
    }
    if (!in_array($payload['action'], ['save_commander', 'save_phone', 'save_line'], true)) {
        chmod($temporary, 0640);
    }
    if (!rename($temporary, $target)) {
        @unlink($temporary);
        throw new RuntimeException('Der Auftrag konnte nicht freigegeben werden.');
    }
    return $jobId;
}

function practice_or_loopback_ipv4(string $address): bool
{
    if (filter_var($address, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) === false) {
        return false;
    }
    [$first, $second] = array_map('intval', explode('.', $address));
    return $first === 127 || $first === 10 || ($first === 192 && $second === 168)
        || ($first === 172 && $second >= 16 && $second <= 31);
}

$secureCookie = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off');
if (is_dir(KZF_RUNTIME . '/sessions')) {
    session_save_path(KZF_RUNTIME . '/sessions');
}
session_name('KZFADMIN');
session_set_cookie_params([
    'lifetime' => 0,
    'path' => '/',
    'secure' => $secureCookie,
    'httponly' => true,
    'samesite' => 'Strict',
]);
ini_set('session.use_strict_mode', '1');
ini_set('session.use_only_cookies', '1');
session_start();

$nonce = base64_encode(random_bytes(18));
header("Content-Security-Policy: default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'nonce-{$nonce}'; script-src 'nonce-{$nonce}'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'");
header('Referrer-Policy: no-referrer');
header('X-Content-Type-Options: nosniff');
header('X-Frame-Options: DENY');
header('Permissions-Policy: camera=(), microphone=(), geolocation=()');
header('Cache-Control: no-store');
if ($secureCookie) {
    header('Strict-Transport-Security: max-age=31536000');
}

$state = read_json_file(KZF_STATE);
$stateAvailable = is_array($state);
$authRequired = ($state['auth_required'] ?? true) !== false;
$authReady = $stateAvailable && (bool)($state['auth_ready'] ?? false);
$currentPasswordHash = ($authRequired && is_readable(KZF_PASSWORD_HASH))
    ? trim((string)file_get_contents(KZF_PASSWORD_HASH))
    : '';
$currentAuthTag = $currentPasswordHash !== '' ? hash('sha256', $currentPasswordHash) : '';
$expectedAddress = $stateAvailable ? (string)($state['network']['listen'] ?? '') : '';
$serverMode = $stateAvailable ? (string)($state['network']['server'] ?? '') : '';
$localAddress = (string)($_SERVER['SERVER_ADDR'] ?? '');
if ($serverMode === 'standalone' && $localAddress === '') {
    // Der eingebaute PHP-Server setzt SERVER_ADDR nicht. Da der Installer ihn
    // an eine numerische Adresse bindet, enthaelt SERVER_NAME hier die feste
    // Listener-Adresse und nicht den vom Client gelieferten Host-Header.
    $localAddress = (string)($_SERVER['SERVER_NAME'] ?? '');
}
if (!$authRequired) {
    $peer = (string)($_SERVER['REMOTE_ADDR'] ?? '');
    $wireguard = ($state['network']['wireguard_interface'] ?? '') !== '';
    $practiceAccess = practice_or_loopback_ipv4($localAddress) && practice_or_loopback_ipv4($peer)
        && (!str_starts_with($localAddress, '127.') || str_starts_with($peer, '127.'));
    if ($expectedAddress === '' || !hash_equals($expectedAddress, $localAddress) || (!$wireguard && !$practiceAccess)) {
        http_response_code(403);
        exit('Der Zugriff ohne Kennwort ist für diese Verbindung gesperrt.');
    }
}
$authenticated = !$authRequired || (
    !empty($_SESSION['authenticated'])
    && $currentAuthTag !== ''
    && isset($_SESSION['auth_tag'])
    && is_string($_SESSION['auth_tag'])
    && hash_equals($currentAuthTag, $_SESSION['auth_tag'])
);
$loginError = '';

if ($_SERVER['REQUEST_METHOD'] === 'POST' && isset($_POST['login'])) {
    $now = time();
    $throttle = login_throttle(0);
    $blockedUntil = (int)$throttle['blocked_until'];
    if ($blockedUntil > $now) {
        $loginError = 'Bitte warten Sie kurz, bevor Sie es erneut versuchen.';
    } elseif (!$authReady || !is_readable(KZF_PASSWORD_HASH)) {
        $loginError = 'Der Passwortschutz ist noch nicht vollständig eingerichtet.';
    } else {
        $password = isset($_POST['password']) && is_string($_POST['password']) ? $_POST['password'] : '';
        if ($currentPasswordHash !== '' && password_verify($password, $currentPasswordHash)) {
            session_regenerate_id(true);
            $_SESSION['authenticated'] = true;
            $_SESSION['auth_tag'] = $currentAuthTag;
            login_throttle(-1);
            header('Location: ' . strtok($_SERVER['REQUEST_URI'] ?? '/', '?'));
            exit;
        }
        login_throttle(1);
        usleep(250000);
        $loginError = 'Das Kennwort ist nicht korrekt.';
    }
}

if ($_SERVER['REQUEST_METHOD'] === 'POST' && isset($_POST['logout'])) {
    if (!hash_equals(csrf_token(), (string)($_POST['csrf'] ?? ''))) {
        http_response_code(403);
        exit('Ungültige Sicherheitsprüfung.');
    }
    $_SESSION = [];
    session_destroy();
    header('Location: ' . strtok($_SERVER['REQUEST_URI'] ?? '/', '?'));
    exit;
}

if (isset($_GET['api'])) {
    if (!$authenticated) {
        json_response(['ok' => false, 'error' => 'Anmeldung erforderlich.'], 401);
    }
    if ($_GET['api'] === 'telefonie' && $_SERVER['REQUEST_METHOD'] === 'GET') {
        $book = read_json_file(KZF_RUNTIME . '/telefonie.json');
        if (!$book) json_response(['error' => 'Bitte den Kienzlefon-Installer für die Telefonieeinrichtung ausführen.'], 503);
        // Never send all SIP secrets to a browser opening the directory.
        foreach ($book['phones'] as &$phone) unset($phone['password']);
        unset($phone);
        json_response($book);
    }
    if ($_GET['api'] === 'sip-password' && $_SERVER['REQUEST_METHOD'] === 'POST') {
        require_csrf();
        $book = read_json_file(KZF_RUNTIME . '/telefonie.json');
        if (!$authReady || !$book || !isset($book['revision']) || ($book['revision'] !== ($_POST['revision'] ?? null))) {
            json_response(['error' => 'Bitte die Nebenstellen neu laden.'], 409);
        }
        foreach ($book['phones'] as $phone) {
            if ($phone['extension'] === ($_POST['extension'] ?? null) && $phone['kind'] === 'sip'
                && isset($phone['password']) && $phone['password'] !== '') {
                json_response(['password' => $phone['password']]);
            }
        }
        json_response(['error' => 'Kein SIP-Passwort für diese Nebenstelle verfügbar.'], 404);
    }
    if ($_GET['api'] === 'audio') {
        if ($_SERVER['REQUEST_METHOD'] !== 'GET' || !$stateAvailable) {
            http_response_code(404);
            exit;
        }
        $kind = isset($_GET['kind']) && is_string($_GET['kind']) ? $_GET['kind'] : '';
        $name = isset($_GET['name']) && is_string($_GET['name']) ? $_GET['name'] : '';
        $filename = '';
        if (in_array($kind, ['active', 'candidate'], true) && preg_match('/^[a-z][a-z0-9_]{0,63}$/', $name)) {
            foreach (($state['sources'] ?? []) as $source) {
                if (($source['name'] ?? '') !== $name) {
                    continue;
                }
                $flag = $kind === 'active' ? 'active_preview' : 'candidate_preview';
                if (!empty($source[$flag])) {
                    $filename = $kind . '-' . $name . '.wav';
                }
                break;
            }
        } elseif (in_array($kind, ['preset_tts', 'preset_manual'], true) && preg_match('/^[a-f0-9]{32}$/', $name)) {
            foreach (($state['override_presets'] ?? []) as $preset) {
                if (($preset['id'] ?? '') !== $name) {
                    continue;
                }
                $flag = $kind === 'preset_tts' ? 'tts_preview' : 'manual_preview';
                if (!empty($preset[$flag])) {
                    $prefix = $kind === 'preset_tts' ? 'preset-tts-' : 'preset-manual-';
                    $filename = $prefix . $name . '.wav';
                }
                break;
            }
        } elseif ($kind === 'google' && preg_match('/^[a-f0-9]{32}$/D', $name)) {
            $filename = 'google-' . $name . '.wav';
        } elseif ($kind === 'hold_music' && !empty($state['hold_music']['preview'])) {
            $filename = 'hold-music.wav';
        }
        $path = $filename !== '' ? KZF_AUDIO . '/' . $filename : '';
        if ($path === '' || !is_file($path) || is_link($path) || !is_readable($path)) {
            http_response_code(404);
            exit;
        }
        $size = filesize($path);
        session_write_close();
        header('Content-Type: audio/wav');
        header('Content-Disposition: inline');
        header('Cache-Control: private, no-store');
        if (is_int($size)) {
            header('Content-Length: ' . $size);
        }
        readfile($path);
        exit;
    }
    if ($_GET['api'] === 'state') {
        if (!$stateAvailable) {
            json_response(['ok' => false, 'error' => 'Statusdatei ist nicht verfügbar.'], 503);
        }
        json_response(['ok' => true, 'state' => $state]);
    }
    if ($_GET['api'] === 'status') {
        $jobId = isset($_GET['job']) && is_string($_GET['job']) ? $_GET['job'] : '';
        if (!preg_match('/^[a-f0-9]{32}$/', $jobId)) {
            json_response(['ok' => false, 'error' => 'Ungültige Auftragsnummer.'], 400);
        }
        $status = read_json_file(KZF_STATUS . '/' . $jobId . '.json');
        json_response(['ok' => true, 'status' => $status]);
    }
    if ($_GET['api'] === 'job' && $_SERVER['REQUEST_METHOD'] === 'POST') {
        require_csrf();
        $body = file_get_contents('php://input');
        if ($body === false || strlen($body) > 262144) {
            json_response(['ok' => false, 'error' => 'Ungültiger Auftrag.'], 400);
        }
        $payload = json_decode($body, true, 32, JSON_INVALID_UTF8_SUBSTITUTE);
        if (!is_array($payload)) {
            json_response(['ok' => false, 'error' => 'Ungültiges JSON.'], 400);
        }
        try {
            $answer = ['ok' => true];
            if (($payload['action'] ?? '') === 'control_link') {
                if (!$authReady) {
                    throw new RuntimeException('Die Administration ist noch nicht vollständig eingerichtet.');
                }
                if (($payload['operation'] ?? '') === 'issue') {
                    // Passwordless sessions already passed the configured LAN, loopback or WireGuard check.
                    if ($authRequired && !$secureCookie && !in_array($_SERVER['REMOTE_ADDR'] ?? '', ['127.0.0.1','::1'], true)) {
                        throw new RuntimeException('Kopplungscode nur über HTTPS oder lokal abrufen.');
                    }
                    $answer['invite'] = bin2hex(random_bytes(16));
                    $payload['code_sha256'] = hash('sha256', $answer['invite']);
                }
            }
            $answer['job_id'] = queue_job($payload);
            json_response($answer, 202);
        } catch (Throwable $error) {
            json_response(['ok' => false, 'error' => $error->getMessage()], 409);
        }
    }
    json_response(['ok' => false, 'error' => 'Unbekannte Schnittstelle.'], 404);
}

$csrf = csrf_token();
$days = [
    'montag' => 'Montag',
    'dienstag' => 'Dienstag',
    'mittwoch' => 'Mittwoch',
    'donnerstag' => 'Donnerstag',
    'freitag' => 'Freitag',
    'samstag' => 'Samstag',
    'sonntag' => 'Sonntag',
];
$scheduleLabels = [
    'oeffnungszeiten' => 'Öffnungszeiten',
    'telefonzeiten' => 'Telefonzeiten',
    'apothekenzeiten' => 'Zeiten care_service',
    'fachstellenzeiten' => 'Zeiten professional_urgent',
];
$scheduleDescriptions = [
    'oeffnungszeiten' => 'Reguläre Öffnungszeiten der Praxis.',
    'telefonzeiten' => 'Zeiten für die persönliche Erreichbarkeit der Praxis.',
    'apothekenzeiten' => 'Apotheke, Pflegeheim oder Pflegedienst · bestehender Apotheken- und Versorgungsweg über pharmacy_queue / 8803.',
    'fachstellenzeiten' => 'Arzt oder Arztpraxis, Krankenhaus, Rettungsdienst oder Notarzt · bestehender Prioritätsweg über super_priority / 8804 und, sofern aktiviert, das rote Telefon.',
];
$groupLabels = [
    'hauptansagen' => 'Hauptansagen',
    'zeiten_und_menue' => 'Zeiten und Menüführung',
    'datenerfassung' => 'Datenerfassung',
    'abschluss_und_fehler' => 'Abschluss und Fehlerfälle',
    'warteschlange' => 'Warteschlangenansagen',
    'interne_verwaltung' => 'Interne Verwaltung',
    'weitere_ansagen' => 'Weitere Ansagen',
];
$positionLabels = [
    'statt_begruessung' => 'Anstelle der Begrüßungsansage',
    'vor_begruessung' => 'Vor der Begrüßungsansage',
    'nach_begruessung' => 'Nach der Begrüßungsansage',
];
$qwenVoiceLabels = [
    'ryan' => 'Ryan',
    'vivian' => 'Vivian',
    'serena' => 'Serena',
    'aiden' => 'Aiden',
    'eric' => 'Eric',
    'dylan' => 'Dylan',
    'uncle_fu' => 'Uncle Fu',
    'ono_anna' => 'Ono Anna',
    'sohee' => 'Sohee',
];
$practiceTimezone = new DateTimeZone('Europe/Berlin');
if ($stateAvailable) {
    try {
        $practiceTimezone = new DateTimeZone((string)($state['timezone'] ?? 'Europe/Berlin'));
    } catch (Throwable) {
        $practiceTimezone = new DateTimeZone('Europe/Berlin');
    }
}
$practiceNow = new DateTimeImmutable('now', $practiceTimezone);
$parseLocalDate = static function (mixed $value) use ($practiceTimezone): ?DateTimeImmutable {
    if (!is_string($value) || trim($value) === '') {
        return null;
    }
    try {
        return new DateTimeImmutable($value, $practiceTimezone);
    } catch (Throwable) {
        return null;
    }
};
$presetRuntimeStatus = [];
$effectivePresetId = '';
$effectivePriority = -1;
foreach (($state['override_presets'] ?? []) as $preset) {
    $identifier = (string)($preset['id'] ?? '');
    $validFrom = $parseLocalDate($preset['valid_from'] ?? '');
    $expiresAt = $parseLocalDate($preset['expires_at'] ?? '');
    $past = $expiresAt !== null && $practiceNow >= $expiresAt;
    $future = $validFrom !== null && $practiceNow < $validFrom;
    $validNow = !empty($preset['active']) && !$past && !$future;
    $priority = (int)($preset['priority'] ?? 0);
    if ($validNow && ($effectivePresetId === '' || $priority > $effectivePriority)) {
        $effectivePresetId = $identifier;
        $effectivePriority = $priority;
    }
    $presetRuntimeStatus[$identifier] = ['past' => $past, 'future' => $future];
}
$legacyExpiresAt = $parseLocalDate($state['override']['expires_at'] ?? '');
$legacyPast = $legacyExpiresAt !== null && $practiceNow >= $legacyExpiresAt;
$legacyValid = !empty($state['override']['active']) && !$legacyPast;
$legacyEffective = $effectivePresetId === '' && $legacyValid;
$currentOverrideName = '';
if ($effectivePresetId !== '') {
    foreach (($state['override_presets'] ?? []) as $preset) {
        if (($preset['id'] ?? '') === $effectivePresetId) {
            $currentOverrideName = (string)($preset['name'] ?? 'Sonderansage');
            break;
        }
    }
} elseif ($legacyEffective) {
    $currentOverrideName = 'Bisherige Sonderansage';
}
$sourcesByName = [];
foreach (($state['sources'] ?? []) as $source) {
    $sourcesByName[(string)($source['name'] ?? '')] = $source;
}
$treeGroups = [
    'Eingang' => ['greeting_open', 'greeting_closed', 'emergency', 'urgent_help'],
    'Klassisches Hauptmenü' => $state['menu_order'] ?? ['menu_intro', 'menu_open', 'menu_closed', 'opening_hours_choice', 'pharmacy_access', 'specialist_access', 'phone_hours'],
    'Persönlicher Praxiskontakt' => ['callback_direct', 'callback_full', 'callback_timeout'],
    'Gemeinsame Datenerfassung' => ['recording_hint', 'first_name', 'last_name', 'birth_date', 'callback_number'],
    'Taste 2 · Rezept' => ['first_medication', 'next_medication', 'medication_choice', 'prescription_information'],
    'Taste 3 · Überweisung' => ['specialty', 'referral_reason'],
    'Taste 4 · Termin' => ['appointment'],
    'Taste 5 · Rückruf oder sonstiges Anliegen' => ['submenu_five', 'callback_reason', 'other'],
    'Durchstellung und internes Ziel' => ['pharmacy_agent', 'specialist_agent', 'blocked_destination'],
    'Keine Taste und Abschluss' => ['no_selection_open', 'no_selection_closed', 'completed'],
    'Weiteres Anliegen' => ['more_concern', 'concern_types'],
    'Fehler und Fallback' => ['invalid', 'whisper_failure', 'personal_data_fallback'],
];
$conditionalModeNames = ['greeting_open', 'greeting_closed', 'emergency'];
$modeLabels = [
    'immer' => 'Immer',
    'offen' => 'Nur geöffnet',
    'zu' => 'Nur geschlossen',
    'deaktiviert' => 'Deaktiviert',
];
$productName = (string)($state['product']['name'] ?? 'kienzlefon.de');
$productVersion = (string)($state['product']['version'] ?? '2.5.4');
$productAuthor = (string)($state['product']['author'] ?? 'Dr. Thomas Kienzle');
$productUrl = (string)($state['product']['url'] ?? 'https://kienzlefon.de');
?>
<!doctype html>
<html lang="de">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="robots" content="noindex,nofollow">
    <title>Kienzlefon Administration</title>
    <style nonce="<?= h($nonce) ?>">
        :root { color-scheme: light; --ink:#17212b; --muted:#647180; --line:#dce2e7; --paper:#fff; --soft:#f4f6f7; --nav:#12263a; --accent:#007b72; --accent-dark:#005e57; --warn:#a24a00; --danger:#a32626; --ok:#26734d; --radius:14px; }
        * { box-sizing:border-box; }
        body { margin:0; background:var(--soft); color:var(--ink); font:15px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }
        button,input,textarea,select { font:inherit; }
        button { cursor:pointer; }
        .shell { min-height:100vh; display:grid; grid-template-columns:245px minmax(0,1fr); }
        aside { background:var(--nav); color:#fff; padding:26px 18px; position:sticky; top:0; height:100vh; display:flex; flex-direction:column; overflow-y:auto; }
        .brand { display:flex; gap:12px; align-items:center; margin:0 8px 30px; }
        .brand-mark { width:38px; height:38px; border-radius:11px; display:grid; place-items:center; background:#e6fbf7; color:var(--accent-dark); font-weight:800; }
        .brand strong { display:block; font-size:17px; }
        .brand span { color:#aebcca; font-size:12px; }
        nav { display:grid; gap:7px; }
        nav button { border:0; border-radius:10px; padding:11px 12px; background:transparent; color:#dbe5ec; text-align:left; }
        nav button:hover,nav button.active { background:#203b52; color:#fff; }
        .special-numbers { margin-top:auto; padding-top:24px; }
        .special-numbers h2 { border-top:1px solid #3b5062; padding-top:14px; margin:0 0 8px; font-size:15px; }
        .special-numbers dl { display:grid; grid-template-columns:max-content minmax(0,1fr); gap:5px 10px; margin:0; font-size:13px; }
        .special-numbers dt { font-weight:650; font-variant-numeric:tabular-nums; }
        .special-numbers dd { margin:0; color:#dbe5ec; }
        .aside-foot { margin-top:18px; color:#aebcca; font-size:12px; }
        .aside-foot a { color:#dbe5ec; }
        main { padding:34px clamp(20px,4vw,58px) 60px; max-width:1500px; width:100%; }
        .topline { display:flex; justify-content:space-between; gap:20px; align-items:flex-start; margin-bottom:28px; }
        h1 { margin:0; font-size:clamp(25px,3vw,34px); letter-spacing:-.03em; }
        h2 { margin:0 0 15px; font-size:20px; }
        h3 { margin:0 0 9px; font-size:16px; }
        p { margin:0 0 12px; }
        .muted { color:var(--muted); }
        .page { display:none; }
        .page.active { display:block; }
        .grid { display:grid; gap:18px; }
        .grid.two { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .card { background:var(--paper); border:1px solid var(--line); border-radius:var(--radius); padding:20px; box-shadow:0 4px 20px rgba(18,38,58,.04); }
        .status { display:flex; gap:12px; align-items:center; }
        .status-dot { width:11px; height:11px; border-radius:50%; background:var(--ok); box-shadow:0 0 0 5px #e3f3ea; flex:0 0 auto; }
        .status-dot.busy { background:var(--warn); box-shadow:0 0 0 5px #fff0df; }
        .status-dot.error { background:var(--danger); box-shadow:0 0 0 5px #fde7e7; }
        .metric { font-size:28px; font-weight:750; letter-spacing:-.03em; }
        .toolbar { display:flex; flex-wrap:wrap; gap:10px; align-items:center; justify-content:space-between; margin:0 0 16px; }
        .button { border:1px solid transparent; border-radius:9px; padding:9px 14px; background:var(--accent); color:#fff; font-weight:650; }
        .button:hover { background:var(--accent-dark); }
        .button.secondary { background:#fff; color:var(--ink); border-color:var(--line); }
        .button.danger { background:#fff; color:var(--danger); border-color:#eccaca; }
        .button.small { padding:6px 9px; font-size:13px; }
        .field { display:grid; gap:7px; margin-bottom:16px; }
        label { font-weight:650; }
        input[type=text],input[type=password],input[type=number],input[type=datetime-local],textarea,select { width:100%; border:1px solid #cbd4db; border-radius:9px; padding:10px 11px; background:#fff; color:var(--ink); }
        textarea { resize:vertical; min-height:96px; }
        input:focus,textarea:focus,select:focus,button:focus-visible { outline:3px solid rgba(0,123,114,.22); outline-offset:1px; border-color:var(--accent); }
        .field-row { display:grid; grid-template-columns:120px minmax(0,1fr) auto; gap:12px; align-items:center; padding:9px 0; border-bottom:1px solid #edf0f2; }
        .field-row:last-child { border-bottom:0; }
        .hint { color:var(--muted); font-size:13px; }
        details { border:1px solid var(--line); border-radius:12px; background:#fff; margin:12px 0; }
        details summary { padding:15px 18px; font-weight:700; cursor:pointer; }
        details .details-body { padding:0 18px 18px; }
        .recording-bar { display:grid; grid-template-columns:minmax(220px,1fr) minmax(180px,260px); gap:18px; align-items:end; margin-bottom:18px; }
        .announcement-card { border-top:1px solid #edf0f2; padding:20px 0; }
        .announcement-card:first-of-type { border-top:0; }
        .announcement-head { display:flex; justify-content:space-between; gap:16px; align-items:flex-start; margin-bottom:13px; }
        .announcement-head h4 { margin:0 0 4px; font-size:16px; }
        .announcement-status { display:flex; flex-wrap:wrap; gap:7px; justify-content:flex-end; }
        .announcement-fields { display:grid; gap:12px; }
        .tts-preview { background:#f7f9fa; border:1px solid var(--line); border-radius:9px; padding:11px 12px; color:#43515e; }
        .announcement-controls { display:flex; flex-wrap:wrap; gap:9px; align-items:end; margin-top:14px; }
        .announcement-controls .source-control { min-width:190px; flex:1 1 190px; }
        .announcement-controls .button { margin-bottom:1px; }
        .audio-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(230px,1fr)); gap:10px; margin-top:14px; }
        .audio-item { display:grid; gap:6px; min-width:0; }
        .audio-item audio { width:100%; height:38px; }
        .preset-grid { display:grid; gap:14px; margin-top:16px; }
        .preset-card { border:1px solid var(--line); border-left-width:5px; border-radius:11px; padding:16px; }
        .preset-card.status-active { border-left-color:var(--ok); background:#fbfffc; }
        .preset-card.status-inactive,.preset-card.status-past { border-left-color:#87939e; background:#f7f8f9; }
        .preset-head { display:flex; justify-content:space-between; gap:14px; align-items:flex-start; }
        .preset-head h4 { margin:0 0 3px; }
        .preset-text { white-space:pre-wrap; background:#f7f9fa; border-radius:8px; padding:9px 11px; margin-top:11px; }
        .planning-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:0 16px; margin-top:16px; }
        .badge { display:inline-flex; align-items:center; border-radius:999px; padding:3px 8px; font-size:12px; font-weight:650; background:#e6f4f2; color:var(--accent-dark); }
        .badge.muted-badge { background:#edf0f2; color:#596672; }
        .badge.status-active { background:#dff2e7; color:#1f6845; }
        .badge.status-inactive,.badge.status-past { background:#e5e9ec; color:#4c5964; }
        .checkbox { display:flex; gap:9px; align-items:center; font-weight:500; }
        .checkbox input { width:18px; height:18px; accent-color:var(--accent); }
        .flash { position:fixed; right:22px; bottom:22px; width:min(420px,calc(100vw - 44px)); padding:15px 17px; background:var(--nav); color:#fff; border-radius:12px; box-shadow:0 16px 50px rgba(0,0,0,.25); display:none; z-index:20; }
        .flash.show { display:block; }
        .flash.error { background:#741d1d; }
        .login { min-height:100vh; display:grid; place-items:center; padding:20px; }
        .login-card { width:min(430px,100%); background:#fff; border:1px solid var(--line); border-radius:18px; padding:28px; box-shadow:0 18px 60px rgba(18,38,58,.13); }
        .login-card .brand { color:var(--ink); margin:0 0 24px; }
        .error-box { background:#fff0f0; color:#781f1f; border:1px solid #eccaca; border-radius:9px; padding:10px 12px; margin-bottom:15px; }
        .empty { padding:28px; text-align:center; color:var(--muted); }
        .tree-stage { position:relative; margin:0 0 20px 18px; padding:0 0 0 28px; border-left:2px solid #cfe2df; }
        .tree-stage::before { content:""; position:absolute; left:-7px; top:4px; width:12px; height:12px; border-radius:50%; background:var(--accent); }
        .tree-stage h3 { margin-bottom:12px; }
        .tree-node { display:grid; grid-template-columns:minmax(0,1fr) minmax(170px,240px); gap:14px; align-items:center; background:var(--paper); border:1px solid var(--line); border-radius:11px; padding:14px; margin-bottom:9px; }
        .tree-node-title { border:0; background:transparent; color:var(--ink); padding:0; text-align:left; font-weight:700; }
        .tree-node-title:hover { color:var(--accent-dark); }
        .tree-node-controls { display:flex; align-items:center; justify-content:flex-end; gap:9px; }
        .tree-node-controls select { min-width:150px; }
        .tree-node audio { grid-column:1/-1; width:100%; height:38px; }
        .tree-decision { display:grid; grid-template-columns:1fr auto 1fr; gap:16px; align-items:center; background:#eaf6f4; border-radius:11px; padding:15px; margin-bottom:10px; }
        .tree-decision-center { color:var(--muted); text-align:center; }
        .tree-route { display:grid; gap:9px; }
        .tree-route-row { display:grid; grid-template-columns:140px minmax(0,1fr); gap:12px; padding:10px 0; border-bottom:1px solid #edf0f2; }
        .tree-route-row:last-child { border-bottom:0; }
        .product-footer { color:var(--muted); font-size:12px; text-align:center; margin-top:32px; }
        .product-footer a { color:var(--accent-dark); }
        .login-product { color:var(--muted); font-size:12px; text-align:center; margin-top:22px; }
        .mt18 { margin-top:18px; }
        .mb18 { margin-bottom:18px; }
        @media (max-width:900px) { .shell{grid-template-columns:1fr}.grid.two,.recording-bar,.planning-grid{grid-template-columns:1fr}aside{position:static;height:auto;padding:14px}.brand{margin:0 4px 12px}nav{grid-template-columns:repeat(5,minmax(105px,1fr));overflow-x:auto}nav button{text-align:center;padding:9px 5px;font-size:13px}.aside-foot{display:none}main{padding:24px 16px 50px}.field-row,.tree-node,.tree-decision,.tree-route-row{grid-template-columns:1fr}.tree-node-controls{justify-content:flex-start;flex-wrap:wrap}.tree-decision-center{text-align:left}.topline{display:block}.topline form{margin-top:12px}.announcement-head,.preset-head{display:block}.announcement-status{justify-content:flex-start;margin-top:8px} }
    .book-list { display:grid; gap:9px; margin:18px 0; }
        .book-row { display:flex; flex-wrap:wrap; gap:8px 18px; align-items:center; padding:14px; border:1px solid #d6e0e5; border-radius:12px; background:white; }
        .book-row strong { min-width:140px; }
        .book-row span { flex:1 1 190px; overflow-wrap:anywhere; }
        .book-row button,.book-editor button[type=button] { padding:8px 12px; border:1px solid #cbd4db; border-radius:8px; background:white; color:var(--ink); cursor:pointer; }
        .book-row button:hover,.book-editor button[type=button]:hover { background:#edf6f6; }
        .book-editor { padding:18px; border:1px solid #cbd4db; border-radius:12px; background:white; }
        .book-fields { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,245px),1fr)); gap:15px; margin:14px 0; align-items:end; }
        .book-editor [hidden] {display:none!important}
    </style>
</head>
<body>
<?php if (!$authenticated): ?>
<div class="login">
    <form class="login-card" method="post" autocomplete="on">
        <div class="brand"><div class="brand-mark">K</div><div><strong>Kienzlefon</strong><span>Administration</span></div></div>
        <h1>Anmelden</h1>
        <p class="muted">Geben Sie das in der Kienzlefon-Konfiguration hinterlegte Administratorkennwort ein.</p>
        <?php if (!$stateAvailable): ?><div class="error-box">Die Verwaltungsdienste sind noch nicht verfügbar.</div><?php endif; ?>
        <?php if ($loginError !== ''): ?><div class="error-box"><?= h($loginError) ?></div><?php endif; ?>
        <div class="field"><label for="password">Kennwort</label><input id="password" type="password" name="password" required autofocus autocomplete="current-password"></div>
        <button class="button" type="submit" name="login" value="1">Anmelden</button>
        <div class="login-product">Kienzlefon <?= h($productVersion) ?> · <a href="<?= h($productUrl) ?>"><?= h($productName) ?></a> · von <?= h($productAuthor) ?></div>
    </form>
</div>
<?php elseif (!$stateAvailable): ?>
<div class="login"><div class="login-card"><h1>Nicht verfügbar</h1><p>Der sichere Verwaltungsstatus konnte nicht gelesen werden. Bitte prüfen Sie den Webinterface-Dienst.</p><div class="login-product">Kienzlefon <?= h($productVersion) ?> · <a href="<?= h($productUrl) ?>"><?= h($productName) ?></a> · von <?= h($productAuthor) ?></div></div></div>
<?php else: ?>
<div class="shell">
    <aside>
        <div class="brand"><div class="brand-mark">K</div><div><strong>Kienzlefon</strong><span><?= h($state['practice'] ?? 'Administration') ?></span></div></div>
        <nav aria-label="Hauptnavigation">
            <button type="button" data-page="overview" class="active">Übersicht</button>
            <button type="button" data-page="times">Zeiten</button>
            <button type="button" data-page="calltree">Anrufsbaum</button>
            <button type="button" data-page="phones">Nebenstellen</button>
            <button type="button" data-page="lines">Eingangsrufnummern</button>
            <?php if (is_array($state['routing_policy'] ?? null)): ?><button type="button" data-page="routing">Rufgruppen</button><?php endif; ?>
            <button type="button" data-page="prompts">Ansagen</button>
            <button type="button" data-page="override">Sonderansage</button>
        </nav>
        <section class="special-numbers" aria-labelledby="special-numbers-title">
            <h2 id="special-numbers-title">Sonderrufnummern</h2>
            <dl>
                <dt>777</dt><dd>Ansagenverwaltung</dd>
                <dt>8800</dt><dd>Praxiseingang mit Zeitregeln</dd>
                <dt>8801</dt><dd>Klassisches Telefonmenü</dd>
                <dt>8802</dt><dd><?= ($state['contact']['contact_mode'] ?? 'queue') === 'callback' ? 'Kurze Rückrufaufnahme' : 'Praxiswarteschlange' ?></dd>
                <dt>8803</dt><dd>Praxiswarteschlange mit hoher Priorität</dd>
                <dt>8804</dt><dd>Fachstellenruf (ROT)</dd>
                <dt>8805</dt><dd>Wartemusik-Hörprobe<?= empty($state['hold_music']['installed']) ? ' (nicht installiert)' : '' ?></dd>
                <dt>ab 8810</dt><dd>KI-Nebenstellen<?= empty($state['assistant']['configured']) ? ' (nicht eingerichtet)' : '' ?></dd>
            </dl>
        </section>
        <div class="aside-foot">Kienzlefon <?= h($productVersion) ?><br><a href="<?= h($productUrl) ?>"><?= h($productName) ?></a> · von <?= h($productAuthor) ?></div>
    </aside>
    <main>
        <div class="topline">
            <div><h1>Kienzlefon Administration</h1><p class="muted">Änderungen gelten ab dem nächsten neu eingehenden Anruf.</p></div>
            <?php if ($authRequired): ?><form method="post"><input type="hidden" name="csrf" value="<?= h($csrf) ?>"><button class="button secondary" type="submit" name="logout" value="1">Abmelden</button></form><?php endif; ?>
        </div>

        <section id="page-overview" class="page active" aria-labelledby="overview-title">
            <h2 id="overview-title">Übersicht</h2>
            <div class="card mb18"><label for="practice-name">Praxisname für die Ansagen</label>
                <input type="text" id="practice-name" maxlength="160" value="<?= h($state['practice'] ?? '') ?>">
                <button type="button" class="button secondary" id="save-practice">Praxisname speichern</button>
            </div>
            <div class="grid two">
                <div class="card"><div class="status"><span class="status-dot"></span><div><strong>Ansagen bereit</strong><div class="muted">Automatische Erzeugung: <?= ($state['tts']['engine'] ?? 'kokoro') === 'qwen' ? 'Qwen3-TTS · ' . h($qwenVoiceLabels[$state['tts']['qwen_voice'] ?? ''] ?? ($state['tts']['qwen_voice'] ?? '')) : (($state['tts']['engine'] ?? 'kokoro') === 'kokoro' ? 'Kokoro · Thorsten' : (($state['tts']['engine'] ?? 'kokoro') === 'google' ? 'Google Cloud TTS · Chirp 3 HD' : 'Piper')) ?></div></div></div></div>
                <div class="card"><div class="muted">Erreichbarkeit</div><div class="metric"><?= h(($state['network']['listen'] ?? '') . ':' . ($state['network']['port'] ?? '')) ?></div>
                    <span class="badge"><?= $authRequired ? 'Kennwortschutz' : 'Ohne Kennwort' ?></span>
                    <?php if (!$authRequired): ?><p class="hint">Jeder mit Zugriff kann die Anlage vollständig verwalten, SIP-Passwörter anzeigen und T2med verbinden.</p><?php endif; ?>
                </div>
                <div class="card"><div class="muted">Konfigurierbare Ansagetexte</div><div class="metric"><?= count($state['prompts'] ?? []) ?></div></div>
                <div class="card"><div class="muted">Aufnahmefähige Nebenstellen</div><div class="metric"><?= count($state['extensions'] ?? []) ?></div></div>
            </div>
            <div class="card mt18"><h3>Temporäre Sonderansage</h3><p><?= $currentOverrideName !== '' ? 'Derzeit wird „' . h($currentOverrideName) . '“ verwendet.' : 'Derzeit ist keine Sonderansage gültig.' ?></p><button class="button secondary" type="button" data-go="override">Sonderansagen öffnen</button></div>
            <div class="card mt18">
                <h3>KI-Assistent</h3>
                <?php if (!empty($state['assistant']['configured'])): ?>
                <p>Status: <strong><?= !empty($state['assistant']['enabled']) ? 'Ein' : 'Aus' ?></strong></p>
                <div class="field"><label class="checkbox"><input id="assistant-enabled" type="checkbox" <?= !empty($state['assistant']['enabled']) ? 'checked' : '' ?>>KI-Assistent für neue Anrufe aktiv</label><span class="hint">Die technische Anbindung und laufende Gespräche bleiben beim Ausschalten erhalten.</span></div>
                <button class="button" type="button" id="save-assistant">KI-Assistent speichern</button>
                <?php else: ?>
                <p>Status: <strong>Nicht eingerichtet</strong></p>
                <p class="muted">Der KI-Assistent kann erst eingeschaltet werden, nachdem die technische KI-Anbindung eingerichtet wurde.</p>
                <?php endif; ?>
            </div>
            <?php $link = $state['control_link'] ?? null;
            if (isset($link['error'])): ?><p><?= h($link['error']) ?></p>
            <?php elseif (is_array($link)): $net = $link['options'];
                $labels = ['directory'=>'Nebenstellenübersicht', 'read'=>'Gespräche lesen', 'dial'=>'Wählen',
                    'transfer'=>'Vermitteln', 'routing'=>'Rufgruppen für alle Nutzer der Praxis-App schalten', 'live'=>'Live-Zähler',
                    'statistics'=>'Anrufstatistik'];
                $linkChecks = static function (array $checked, array $choices) use ($labels): void {
                    foreach ($choices as $id): ?>
                    <label class="check"><input type="checkbox" data-right="<?= h($id) ?>" <?= in_array($id, $checked, true) ? 'checked' : '' ?>> <?= h($labels[$id]) ?></label>
                <?php endforeach; }; ?>
            <section class="card mt18" id="control-link">
                <h3>T2med · Control v2</h3>
                <button class="button secondary" type="button" id="link-refresh">Zugänge aktualisieren</button>
                <p>Anlage <?= h($link['pbx_id']) ?> · <?= $link['ready'] ? 'Netzwerkbindung bestätigt' : 'Netzwerkbindung ausstehend' ?></p>
                <details <?= !$net ? 'open' : '' ?>><summary>Netzwerkschnittstelle und Quell-IP</summary>
                    <form id="link-network" class="mt18">
                        <label>Lokale Bind-IP<select name="bind">
                        <?php foreach ($link['interfaces'] as $ip => $name): ?>
                            <option value="<?= h($ip) ?>" <?= $ip === ($net['bind'] ?? '') ? 'selected' : '' ?>><?= h($name . ' · ' . $ip) ?></option>
                        <?php endforeach; ?>
                        </select></label>
                        <label>Erlaubte Quell-IP der Middleware<input required name="source" value="<?= h($net['source'] ?? '127.0.0.1') ?>"></label>
                        <label>Port<input type="number" min="1024" max="65535" required name="port" value="<?= (int)($net['port'] ?? 8767) ?>"></label>
                        <label class="check"><input name="tls" type="checkbox" <?= !empty($net['tls']) ? 'checked' : '' ?>> TLS verschlüsselt die Verbindung. Außerhalb von Loopback ist TLS erforderlich.</label>
                        <button class="button secondary" type="submit">Netzwerkbindung speichern</button>
                    </form>
                </details>
                <?php if ($net): ?>
                <p><?= h(($net['tls'] ? 'HTTPS' : 'HTTP lokal') . ' · ' . $net['bind'] . ' · Port ' . $net['port'] . ' · Quelle ' . $net['source']) ?></p>
                <?php if ($net['fingerprint']): ?><p>SHA-256 des Zertifikats<br><code style="overflow-wrap:anywhere"><?= h($net['fingerprint']) ?></code></p><?php endif; ?>
                <details><summary>Neue Middleware verbinden</summary>
                    <form id="link-invite"><p>Freigaben für die neue Installation auswählen. Ein neuer Code ersetzt den vorherigen unbenutzten Code.</p>
                    <?php $linkChecks(array_keys($labels), array_keys($labels)); ?>
                    <label class="check"><input type="checkbox" name="directory_allowed" checked> App-Telefonie für alle aktuellen und künftigen Nebenstellen erlauben</label>
                    <button class="button" type="submit">Einmalcode erzeugen</button></form>
                </details>
                <?php foreach ($link['entries'] as $entry):
                    $active = ($entry['phone_access']['mode'] ?? '') === 'directory'; ?>
                <details class="mt18">
                    <summary><?= h($entry['installation_id']) ?> · <?= $entry['enabled'] ? 'Freigegeben' : 'Gesperrt' ?></summary>
                    <form class="link-account" data-installation="<?= h($entry['installation_id']) ?>" data-revision="<?= h($entry['revision']) ?>">
                    <p>Letzte bestätigte Verbindungsprüfung · <?= $entry['checked_at'] ? h(date('d.m.Y H:i:s', $entry['checked_at'])) : 'noch ausstehend' ?></p>
                    <fieldset data-scopes><legend>Freigaben der Installation</legend><?php $linkChecks($entry['permissions'], array_keys($labels)); ?></fieldset>
                    <label class="check"><input type="checkbox" name="directory_allowed" <?= !empty($entry['directory_allowed']) ? 'checked' : '' ?>> App-Telefonie für alle aktuellen und künftigen Nebenstellen erlauben</label>
                    <p class="hint"><?= empty($entry['enabled']) || empty($entry['phone_access']['permissions']) ?
                        'App-Telefonie gesperrt.' :
                        ($active ? 'Telefonwahl nach Nebenstellennummer.' :
                         'Telefonwahl ausstehend. In der Middleware die Verbindung prüfen und die Umstellung bestätigen.') ?></p>
                    <button class="button" value="approve">Freigaben speichern</button>
                    <button class="button secondary" value="<?= $entry['enabled'] ? 'block' : 'unblock' ?>"><?= $entry['enabled'] ? 'Sperren' : 'Entsperren' ?></button>
                    <button class="button secondary" value="revoke">Zugang widerrufen</button>
                    <?php if ($link['legacy'] && $entry['enabled']): ?>
                    <button class="button secondary" value="retire">Alte Middleware-Zugänge stilllegen</button>
                    <?php endif; ?>
                    </form>
                </details>
                <?php endforeach; endif; ?>
            </section>
            <?php endif; ?>
            <?php if (is_array($state['commander'] ?? null)): $commander = $state['commander']; ?>
            <form class="card mt18" id="commander-settings" method="post">
                <h3>Kienzledoku-Commander</h3>
                <div class="field"><label class="checkbox"><input type="checkbox" id="commander-enabled" <?= $commander['enabled'] ? 'checked' : '' ?>>Commander für die Spracherkennung verwenden</label></div>
                <div class="planning-grid">
                    <div class="field"><label for="commander-ip">IP-Adresse des Commanders</label>
                        <input type="text" id="commander-ip" value="<?= h($commander['ip']) ?>" spellcheck="false" autocapitalize="none"></div>
                    <div class="field"><label for="commander-token">Bearer-Token (optional)</label>
                        <input type="password" id="commander-token" autocomplete="new-password" aria-describedby="commander-token-hint">
                        <span class="hint" id="commander-token-hint">Leer lassen, um den Token der gewählten IP beizubehalten.</span></div>
                </div>
                <?php if ($commander['token_set']): ?>
                <div class="field"><label class="checkbox"><input type="checkbox" id="commander-remove-token">Gespeicherten Token für <?= h($commander['ip']) ?> entfernen</label></div>
                <?php endif; ?>
                <button class="button" type="submit">Commander-Einstellungen speichern</button>
            </form>
            <?php endif; ?>
            <div class="card mt18">
                <h3>Wartemusik</h3>
                <p class="muted">Installationsstatus: <strong><?= !empty($state['hold_music']['installed']) ? 'installiert' : 'nicht installiert' ?></strong><?= !empty($state['hold_music']['preview_extension']) ? ' · interne Hörprobe ' . h($state['hold_music']['preview_extension']) : '' ?></p>
                <?php if (!empty($state['hold_music']['installed'])): ?>
                <div class="planning-grid">
                    <div class="field"><label for="hold-music-mode">Wiedergabe in Warteschlangen</label><select id="hold-music-mode" data-default="<?= h($state['hold_music']['default_mode'] ?? 'musik') ?>"><option value="klingelzeichen" <?= ($state['hold_music']['mode'] ?? '') === 'klingelzeichen' ? 'selected' : '' ?>>Klingelzeichen</option><option value="musik" <?= ($state['hold_music']['mode'] ?? '') === 'musik' ? 'selected' : '' ?>>Melodie</option></select></div>
                    <?php if (!empty($state['hold_music']['preview'])): ?><div class="audio-item"><label>Melodie anhören</label><audio controls preload="none" src="?api=audio&amp;kind=hold_music"></audio></div><?php endif; ?>
                </div>
                <button class="button" type="button" id="save-hold-music">Wartemusik speichern</button>
                <?php else: ?><p>Die optionale Musik kann bei einer Installer-Aktualisierung eingerichtet werden. Bis dahin bleibt das Klingelzeichen aktiv.</p><?php endif; ?>
            </div>
        </section>

        <section id="page-times" class="page" aria-labelledby="times-title">
            <div class="toolbar"><div><h2 id="times-title">Zeiten</h2><p class="muted">Mehrere Zeiträume durch Komma trennen, zum Beispiel 08:00-12:00, 14:00-17:00.</p></div><button class="button" type="button" id="save-times">Zeiten speichern</button></div>
            <?php foreach ($scheduleLabels as $section => $label): ?>
            <div class="card mb18"><h3><?= h($label) ?></h3><p class="hint"><?= h($scheduleDescriptions[$section] ?? '') ?></p>
                <?php foreach ($days as $day => $dayLabel): $ranges = $state['schedules'][$section][$day] ?? []; $defaults = $state['schedule_defaults'][$section][$day] ?? []; ?>
                <div class="field-row"><label for="<?= h($section . '-' . $day) ?>"><?= h($dayLabel) ?></label><input type="text" id="<?= h($section . '-' . $day) ?>" data-schedule="<?= h($section) ?>" data-day="<?= h($day) ?>" data-default="<?= h(implode(', ', $defaults)) ?>" value="<?= h(implode(', ', $ranges)) ?>" placeholder="geschlossen"><button class="button secondary small reset-input" type="button">Auf Standard</button></div>
                <?php endforeach; ?>
            </div>
            <?php endforeach; ?>
        </section>

        <section id="page-calltree" class="page" aria-labelledby="calltree-title">
            <div class="toolbar"><div><h2 id="calltree-title">Anrufsbaum</h2><p class="muted">Tasten und Ansagen für den Anrufablauf. Eine leere Taste deaktiviert die Auswahl.</p></div><button class="button" type="button" id="save-calltree">Anrufsbaum speichern</button></div>

            <div class="tree-stage">
                <h3>1 · Eingang</h3>
                <?php foreach (($treeGroups['Eingang'] ?? []) as $name): if (!isset($sourcesByName[$name])) continue; $source = $sourcesByName[$name]; $mode = (string)($source['mode'] ?? 'immer'); ?>
                <article class="tree-node">
                    <div><button class="tree-node-title" type="button" <?= !empty($source['active_preview']) ? 'data-tree-play="tree-audio-' . h($name) . '"' : 'disabled' ?>><?= h($source['label'] ?? $name) ?></button><div class="hint"><?= h($name) ?> · <?= ($source['source'] ?? 'tts') === 'manuell' ? 'manuelle Aufnahme' : 'TTS' ?></div></div>
                    <div class="tree-node-controls">
                        <?php if (in_array($name, $conditionalModeNames, true)): ?><label for="tree-mode-<?= h($name) ?>">Wiedergabe</label><select id="tree-mode-<?= h($name) ?>" data-prompt-mode="<?= h($name) ?>" data-default="<?= h($source['default_mode'] ?? 'immer') ?>"><?php foreach ($modeLabels as $value => $modeLabel): ?><option value="<?= h($value) ?>" <?= $mode === $value ? 'selected' : '' ?>><?= h($modeLabel) ?></option><?php endforeach; ?></select>
                        <?php else: ?><label class="checkbox"><input type="checkbox" data-prompt-enabled="<?= h($name) ?>" data-default="<?= ($source['default_mode'] ?? 'immer') === 'deaktiviert' ? '0' : '1' ?>" <?= $mode !== 'deaktiviert' ? 'checked' : '' ?>>Ansage aktiv</label><?php endif; ?>
                    </div>
                    <?php if (!empty($source['active_preview'])): ?><audio id="tree-audio-<?= h($name) ?>" controls preload="none" src="?api=audio&amp;kind=active&amp;name=<?= h($name) ?>"></audio><?php endif; ?>
                </article>
                <?php endforeach; ?>
            </div>

            <div class="tree-stage">
                <h3>2 · Kienzlefon AI</h3>
                <div class="tree-decision"><div><strong>AI-Slot verfügbar</strong><div class="hint">Gültiger Claim und gültige Lease → Übergabe ohne zusätzliche Ansage</div></div><div class="tree-decision-center">Kapazität prüfen</div><div><strong>Nicht verfügbar</strong><div class="hint">Ohne zusätzliche Ansage → klassisches Hauptmenü</div></div></div>
            </div>

            <?php $treeIndex = 3; foreach ($treeGroups as $groupLabel => $names): if ($groupLabel === 'Eingang') continue; ?>
            <div class="tree-stage">
                <h3><?= h((string)$treeIndex) ?> · <?= h($groupLabel) ?></h3>
                <?php if ($groupLabel === 'Persönlicher Praxiskontakt' && isset($state['contact'])): $contact = $state['contact']; ?>
                <div id="contact-settings">
                    <p class="hint">Gilt für die Praxistaste, bei fehlender Auswahl während der Telefonzeiten sowie für 8802 und direkte Eingänge zur normalen Warteschlange. Hohe Priorität, Apotheken und ROT bleiben ausgenommen.</p>
                    <label>Ziel für persönlichen Kontakt
                        <select id="contact-mode">
                            <option value="queue">Warteschlange</option>
                            <option value="callback" <?= $contact['contact_mode'] === 'callback' ? 'selected' : '' ?>>Ausschließlich kurze Rückrufaufnahme</option>
                        </select>
                    </label>
                    <fieldset id="contact-limits"><legend>Automatisch zur Rückrufaufnahme wechseln</legend>
                        <label class="checkbox"><input type="checkbox" id="contact-limit-on" <?= $contact['callback_limit_enabled'] ? 'checked' : '' ?>>Bei voller Warteschlange</label>
                        <label>Maximale Anzahl Wartender<input type="number" id="contact-limit" min="1" max="99" required value="<?= (int)$contact['callback_limit'] ?>"></label>
                        <p class="hint">Die Grenze muss unter dem technischen Maximum liegen. Bereits Wartende behalten ihren Platz.</p>
                        <label class="checkbox"><input type="checkbox" id="contact-timeout-on" <?= $contact['callback_timeout_enabled'] ? 'checked' : '' ?>>Nach Ablauf der Wartezeit</label>
                        <label>Wartezeit in Sekunden<input type="number" id="contact-timeout" min="1" max="86400" required value="<?= (int)$contact['callback_timeout'] ?>"></label>
                    </fieldset>
                    <label class="checkbox"><input type="checkbox" id="contact-empty" <?= $contact['callback_without_message'] ? 'checked' : '' ?>>Auch ohne Nachricht wird ein Rückruf erzeugt</label>
                    <p class="hint">Dafür muss eine Rückrufnummer vorliegen. Die ausführliche Rückrufbitte im Untermenü bleibt verfügbar.</p>
                </div>
                <?php endif; ?>
                <?php $sortable = $groupLabel === 'Klassisches Hauptmenü'; ?>
                <?php if ($sortable): ?><p>Ansagen mit der Maus ziehen oder mit den Pfeilen verschieben.</p><div data-sort-list="menu_order"><?php endif; ?>
                <?php foreach ($names as $name): if (!isset($sourcesByName[$name])) continue; $source = $sourcesByName[$name]; $mode = (string)($source['mode'] ?? 'immer'); ?>
                <article class="tree-node" <?= $sortable ? 'draggable="true" data-sort-item="' . h($name) . '"' : '' ?>>
                    <?php if ($sortable): ?><div><button type="button" data-move="-1" aria-label="Ansage nach oben">↑</button> <button type="button" data-move="1" aria-label="Ansage nach unten">↓</button></div><?php endif; ?>
                    <div><button class="tree-node-title" type="button" <?= !empty($source['active_preview']) ? 'data-tree-play="tree-audio-' . h($name) . '"' : 'disabled' ?>><?= h($source['label'] ?? $name) ?></button><div class="hint"><?= h($name) ?> · <?= ($source['source'] ?? 'tts') === 'manuell' ? 'manuelle Aufnahme' : 'TTS' ?></div></div>
                    <div class="tree-node-controls"><label class="checkbox"><input type="checkbox" data-prompt-enabled="<?= h($name) ?>" data-default="<?= ($source['default_mode'] ?? 'immer') === 'deaktiviert' ? '0' : '1' ?>" <?= $mode !== 'deaktiviert' ? 'checked' : '' ?>>Ansage aktiv</label></div>
                    <?php if (!empty($source['active_preview'])): ?><audio id="tree-audio-<?= h($name) ?>" controls preload="none" src="?api=audio&amp;kind=active&amp;name=<?= h($name) ?>"></audio><?php endif; ?>
                </article>
                <?php endforeach; ?>
                <?php if ($sortable): ?></div>
                <details><summary>Reihenfolge der gesprochenen Tasten im Menütext</summary>
                    <p>Eine Änderung erzeugt den offenen und geschlossenen Menütext aus den zugewiesenen Tasten. Jede Taste behält ihre Nummer.</p>
                    <div data-sort-list="menu_choices">
                    <?php $choiceLabels = ['praxis'=>'Praxiswarteschlange','rezept'=>'Rezept','ueberweisung'=>'Überweisung','termin'=>'Termin','weitere'=>'Rückruf oder sonstiges Anliegen'];
                    foreach (($state['menu_choices'] ?? array_keys($choiceLabels)) as $choice): ?>
                        <div draggable="true" data-sort-item="<?= h($choice) ?>" class="tree-route-row">
                            <span><?= h($choiceLabels[$choice]) ?></span><span><button type="button" data-move="-1" aria-label="Nach oben">↑</button> <button type="button" data-move="1" aria-label="Nach unten">↓</button></span>
                        </div>
                    <?php endforeach; ?></div>
                </details>
                <details open><summary>Tasten und Ziele</summary><div class="details-body tree-route">
                    <?php $keySections = [
                        'Hauptmenü' => ['ki' => 'KI-Assistent', 'praxis' => 'Persönlicher Praxiskontakt',
                            'rezept' => 'Rezept', 'ueberweisung' => 'Überweisung', 'termin' => 'Termin',
                            'weitere' => 'Rückruf oder sonstiges Anliegen', 'oeffnungszeiten' => 'Öffnungszeiten',
                            'apotheke' => 'Apotheke', 'rot' => 'ROT'],
                        'Untermenü Rückruf oder Anliegen' => ['rueckruf' => 'Rückrufbitte', 'sonstiges' => 'Sonstiges Anliegen'],
                        'Weitere Medikamente' => ['weiteres_medikament' => 'Weiteres Medikament', 'rezept_fertig' => 'Bestellung abschließen'],
                        'Weitere Anliegen' => ['weiteres_anliegen' => 'Weiteres Anliegen', 'anliegen_fertig' => 'Aufnahme abschließen'],
                    ]; ?>
                    <?php foreach ($keySections as $section => $choices): ?>
                    <h4><?= h($section) ?></h4>
                    <?php foreach ($choices as $key => $label): if (!array_key_exists($key, $state['ivr_keys'] ?? [])) continue; ?>
                    <label class="tree-route-row"><span><?= h($label) ?></span>
                        <input data-ivr-key="<?= h($key) ?>" maxlength="1" pattern="[0-9*#]?" size="2" value="<?= h($state['ivr_keys'][$key]) ?>">
                    </label>
                    <?php endforeach; endforeach; ?>
                    <div class="tree-route-row"><strong>Keine Taste</strong><span>Nach zwei Durchläufen folgt während der Telefonzeiten der persönliche Praxiskontakt, sonst die Nachrichtenaufnahme.</span></div>
                </div></details>
                <?php endif; ?>
            </div>
            <?php $treeIndex++; endforeach; ?>
        </section>

        <?php foreach (['phones' => ['Nebenstellen', 'Nebenstelle'], 'lines' => ['Eingangsrufnummern', 'Rufnummer']] as $key => $labels): ?>
        <section id="page-<?= h($key) ?>" class="page">
            <div class="toolbar"><h2><?= h($labels[0]) ?></h2>
                <button class="button" type="button" id="new-<?= h($key) ?>"><?= h($labels[1]) ?> anlegen</button>
            </div>
            <div id="list-<?= h($key) ?>" class="book-list"></div>
            <form hidden class="book-editor" id="edit-<?= h($key) ?>" autocomplete="off"></form>
        </section>
        <?php endforeach; ?>
        <?php if (is_array($state['routing_policy'] ?? null)): $policy = $state['routing_policy']; ?>
        <section id="page-routing" class="page" aria-labelledby="routing-title">
            <div class="toolbar"><div><h2 id="routing-title">Rufgruppen</h2><p class="muted">Grundeinstellungen und Rechte für Normal und ROT.</p></div><button class="button" type="button" id="save-routing-policy">Rufgruppen speichern</button></div>
            <label class="checkbox"><input type="checkbox" id="routing-remote" <?= !empty($policy['remote_enabled']) ? 'checked' : '' ?>> Änderungen aus App und Middleware erlauben</label>
            <p class="hint">Für die Fernsteuerung gelten zusätzlich die Schaltrechte unter „T2med · Control v2“. Die Telefonwahl bleibt davon unabhängig.</p>
            <?php foreach (($policy['members'] ?? []) as $extension => $routes): ?>
                <details><summary><?= h($policy['labels'][$extension] ?? 'Telefon') ?> <?= h((string)$extension) ?></summary>
                    <div class="details-body planning-grid">
                    <label>Gerätename <input type="text" data-phone-name="<?= h((string)$extension) ?>" maxlength="128" required value="<?= h($policy['labels'][$extension] ?? '') ?>"></label>

                    <?php foreach (['normal' => 'Normal', 'specialist' => 'ROT'] as $route => $label): $member = $routes[$route]; ?>
                        <fieldset data-routing-extension="<?= h((string)$extension) ?>" data-routing-route="<?= h($route) ?>"><legend><?= h($label) ?></legend>
                            <?php foreach (['eligible' => 'Für diese Rufgruppe zugelassen', 'default_member' => 'Teilnahme als Standard', 'can_enable' => 'Hinzufügen aus App oder Middleware erlauben', 'can_disable' => 'Entfernen aus App oder Middleware erlauben'] as $key => $description): ?>
                                <label class="checkbox"><input type="checkbox" data-routing-key="<?= h($key) ?>" <?= !empty($member[$key]) ? 'checked' : '' ?>> <?= h($description) ?></label>
                            <?php endforeach; ?>
                            <?php $live = $state['routing_participation'] ?? null;
                            if ($live !== null): $present = in_array((string)$extension, $live['members'][$route] ?? [], true); ?>
                                <p>Zuletzt bestätigte Teilnahme: <strong><?= $present ? 'aktiv' : 'inaktiv' ?></strong>
                                <button type="button" class="button secondary small" data-local-member="<?= $present ? '0' : '1' ?>"
                                    <?= empty($member['eligible']) || ($present && count($live['members'][$route]) === 1) ? 'disabled' : '' ?>><?= $present ? 'Jetzt abmelden' : 'Jetzt anmelden' ?></button></p>
                            <?php endif; ?>
                            <?php if ($route === 'normal'): ?><label>Rufstufe <input type="number" min="0" max="1000" required data-routing-key="penalty" value="<?= h((string)$member['penalty']) ?>"></label><?php endif; ?>
                        </fieldset>
                    <?php endforeach; ?>
                    </div>
                </details>
            <?php endforeach; ?>
        </section>
        <?php endif; ?>

        <section id="page-prompts" class="page" aria-labelledby="prompts-title">
            <div class="toolbar"><div><h2 id="prompts-title">Ansagen</h2><p class="muted">Texte und aktive Audioquelle werden gemeinsam gespeichert.</p></div><button class="button" type="button" id="save-prompts">Ansagen speichern</button></div>
            <div class="card mb18">
                <h3>Automatische Spracherzeugung</h3>
                <?php if (!empty($state['tts']['google_available'])): ?>
                <fieldset><legend>Google-Stimme testen</legend>
                    <label for="google-rate">Sprechtempo für <?= h($state['tts']['google_voice']) ?> (0,25 bis 2,0)</label>
                    <input id="google-rate" type="number" min="0.25" max="2" step="0.01"
                        value="<?= h($state['tts']['google_rate']) ?>" data-voice="<?= h($state['tts']['google_voice']) ?>">
                    <button type="button" class="button secondary" data-rate-action="preview_google_rate">Beispielansage erzeugen</button>
                    <button type="button" class="button secondary" data-rate-action="save_google_rate">Tempo speichern</button>
                    <audio id="google-sample" controls hidden></audio>
                    <p class="hint">Die Hörprobe verwendet einen festen Beispieltext. Mit „Ansagen speichern“ übernehmen Sie das gespeicherte Tempo in die Telefonansagen.</p>
                </fieldset>
                <?php endif; ?>
                <p class="muted">Erzeugungsmodell und Sprecher gelten global für sämtliche automatisch erzeugten TTS-Ansagen.</p>
                <div class="planning-grid">
                    <div class="field">
                        <label for="tts-engine">Erzeugungsmodell</label>
                        <select id="tts-engine" data-default="<?= h($state['tts']['defaults']['engine'] ?? 'kokoro') ?>">
                            <option value="kokoro" <?= ($state['tts']['engine'] ?? 'kokoro') === 'kokoro' ? 'selected' : '' ?> <?= empty($state['tts']['kokoro_available']) && ($state['tts']['engine'] ?? '') !== 'kokoro' ? 'disabled' : '' ?>>Kokoro · Thorsten (Standard)<?= empty($state['tts']['kokoro_available']) ? ' – nicht verfügbar' : '' ?></option>
                            <option value="piper" <?= ($state['tts']['engine'] ?? 'kokoro') === 'piper' ? 'selected' : '' ?>>Piper</option>
                            <option value="google" <?= ($state['tts']['engine'] ?? '') === 'google' ? 'selected' : '' ?> <?= empty($state['tts']['google_available']) && ($state['tts']['engine'] ?? '') !== 'google' ? 'disabled' : '' ?>>Google Cloud TTS · Chirp 3 HD<?= empty($state['tts']['google_available']) ? ' – nicht eingerichtet' : '' ?></option>
                            <option value="qwen" <?= ($state['tts']['engine'] ?? '') === 'qwen' ? 'selected' : '' ?> <?= empty($state['tts']['qwen_available']) && ($state['tts']['engine'] ?? '') !== 'qwen' ? 'disabled' : '' ?>>Qwen3-TTS 0.6B CustomVoice<?= empty($state['tts']['qwen_available']) ? ' – nicht verfügbar' : '' ?></option>
                        </select>
                        <button class="button secondary small reset-select" type="button">Auf Standard</button>
                    </div>
                    <div class="field">
                        <label for="qwen-voice">Qwen-Sprecher</label>
                        <select id="qwen-voice" data-default="<?= h($state['tts']['defaults']['qwen_voice'] ?? 'ryan') ?>">
                            <?php foreach (($state['tts']['qwen_voices'] ?? array_keys($qwenVoiceLabels)) as $voice): ?><option value="<?= h($voice) ?>" <?= ($state['tts']['qwen_voice'] ?? 'ryan') === $voice ? 'selected' : '' ?>><?= h($qwenVoiceLabels[$voice] ?? $voice) ?> (<?= h($voice) ?>)</option><?php endforeach; ?>
                        </select>
                        <button class="button secondary small reset-select" type="button">Auf Standard</button>
                    </div>
                </div>
                <p class="hint">Ein Wechsel von Modell oder Sprecher erzeugt beim Speichern alle TTS-Ansagen neu. Manuelle Aufnahmen bleiben erhalten und werden nicht gelöscht.</p>
                <?php if (empty($state['tts']['qwen_available'])): ?><div class="error-box">Qwen3-TTS kann erst gewählt werden, nachdem der geprüfte Offline-Installer vollständig eingerichtet wurde.</div><?php endif; ?>
            </div>
            <div class="card recording-bar">
                <div><h3>Aufnahmen über eine Nebenstelle</h3><p class="hint">Die hier gewählte Nebenstelle gilt für den Aufnahmeknopf direkt bei jeder Ansage.</p></div>
                <div class="field"><label for="record-extension">Aufnahme-Nebenstelle</label><select id="record-extension" <?= empty($state['extensions']) ? 'disabled' : '' ?>><?php foreach (($state['extensions'] ?? []) as $extension): ?><option value="<?= h($extension) ?>"><?= h($extension) ?></option><?php endforeach; ?></select></div>
            </div>
            <?php foreach ($groupLabels as $group => $groupLabel):
                $items = array_values(array_filter(
                    $state['sources'] ?? [],
                    fn($item) => ($item['name'] ?? '') !== 'override' && ($item['group'] ?? '') === $group
                ));
                if (!$items) continue;
                $primaryGroup = $group === 'hauptansagen';
            ?>
            <?php if ($primaryGroup): ?><div class="card mb18"><h3>Häufig verwendete Hauptansagen</h3><?php else: ?><details><summary><?= h($groupLabel) ?> · <?= count($items) ?></summary><div class="details-body"><?php endif; ?>
                <?php foreach ($items as $source): $fields = $source['fields'] ?? []; ?>
                <article class="announcement-card" data-announcement="<?= h($source['name']) ?>">
                    <div class="announcement-head">
                        <div><h4><?= h($source['label']) ?></h4><div class="hint"><?= !empty($source['candidate_available']) ? 'Neue Aufnahme wartet auf Aktivierung' : (!empty($source['manual_available']) ? 'Manuelle Aufnahme vorhanden' : 'Noch keine manuelle Aufnahme') ?></div></div>
                        <div class="announcement-status"><span class="badge"><?= ($source['source'] ?? '') === 'manuell' ? 'Manuell aktiv' : 'TTS aktiv' ?></span><?php if (!empty($source['candidate_available'])): ?><span class="badge muted-badge">Kandidat vorhanden</span><?php endif; ?></div>
                    </div>
                    <div class="announcement-fields">
                        <?php if (count($fields) > 1): ?><div><label>Aktuell erzeugter TTS-Sprechtext</label><div class="tts-preview"><?= h($source['tts_text'] ?? '') ?></div></div><?php endif; ?>
                        <?php foreach ($fields as $field): ?><div class="field"><div class="prompt-head"><label for="prompt-<?= h($field['name']) ?>"><?= count($fields) === 1 ? 'TTS-Text' : h($field['label']) ?></label><button class="button secondary small reset-prompt" type="button">Auf Standard</button></div><textarea id="prompt-<?= h($field['name']) ?>" data-prompt="<?= h($field['name']) ?>" data-default="<?= h($field['default']) ?>"><?= h($field['value']) ?></textarea></div><?php endforeach; ?>
                    </div>
                    <?php if (!empty($source['active_preview']) || !empty($source['candidate_preview'])): ?><div class="audio-grid">
                        <?php if (!empty($source['active_preview'])): ?><div class="audio-item"><label>Derzeit verwendete Ansage anhören</label><audio controls preload="none" src="?api=audio&amp;kind=active&amp;name=<?= h($source['name']) ?>"></audio></div><?php endif; ?>
                        <?php if (!empty($source['candidate_preview'])): ?><div class="audio-item"><label>Neue Aufnahme anhören</label><audio controls preload="none" src="?api=audio&amp;kind=candidate&amp;name=<?= h($source['name']) ?>"></audio></div><?php endif; ?>
                    </div><?php endif; ?>
                    <div class="announcement-controls">
                        <div class="source-control"><label for="source-<?= h($source['name']) ?>">Aktive Audioquelle</label><select id="source-<?= h($source['name']) ?>" data-source="<?= h($source['name']) ?>"><option value="tts" <?= ($source['source'] ?? '') === 'tts' ? 'selected' : '' ?>>Automatisch (TTS)</option><option value="manuell" <?= ($source['source'] ?? '') === 'manuell' ? 'selected' : '' ?> <?= empty($source['manual_available']) ? 'disabled' : '' ?>>Manuelle Aufnahme</option></select></div>
                        <button class="button secondary use-tts" data-prompt="<?= h($source['name']) ?>" type="button">Auf TTS umschalten</button>
                        <?php if (($source['source'] ?? 'tts') === 'tts' && ($state['tts']['engine'] ?? 'kokoro') === 'qwen'): ?><button class="button secondary regenerate-tts" data-prompt="<?= h($source['name']) ?>" type="button">Noch einmal neu generieren</button><?php endif; ?>
                        <button class="button record-announcement" data-prompt="<?= h($source['name']) ?>" data-extension-select="record-extension" type="button" <?= empty($state['extensions']) ? 'disabled' : '' ?>>Genau diese Ansage aufnehmen</button>
                        <?php if (!empty($source['candidate_available'])): ?><button class="button activate-candidate" data-prompt="<?= h($source['name']) ?>" type="button">Neue Aufnahme aktivieren</button><?php endif; ?>
                    </div>
                </article>
                <?php endforeach; ?>
            <?php if ($primaryGroup): ?></div><?php else: ?></div></details><?php endif; ?>
            <?php endforeach; ?>
        </section>

        <section id="page-override" class="page" aria-labelledby="override-title">
            <div class="toolbar"><div><h2 id="override-title">Sonderansagen planen</h2><p class="muted">Von allen aktiven und gerade gültigen Ansagen wird ausschließlich die mit der höchsten Priorität abgespielt.</p></div></div>
            <?php
                $legacyActive = !empty($state['override']['active']) && !$legacyPast;
                $legacyStatusClass = $legacyPast ? 'status-past' : ($legacyActive ? 'status-active' : 'status-inactive');
                $legacyStatusText = $legacyPast ? 'Vergangenheit' : ($legacyActive ? ($legacyEffective ? 'Aktiv – wird aktuell angesagt' : 'Aktiv') : 'Inaktiv');
            ?>
            <div class="card">
                <div class="toolbar"><div><h3>Bisherige einzelne Sonderansage</h3><p class="hint">Dieser Bereich bleibt als kompatibler Fallback erhalten. Für mehrstufige Planung verwenden Sie die gespeicherten Sonderansagen darunter.</p></div><div class="announcement-status"><span class="badge <?= h($legacyStatusClass) ?>"><?= h($legacyStatusText) ?></span><button class="button" type="button" id="save-override">Einzelansage speichern</button></div></div>
                <div class="field"><label class="checkbox"><input id="override-active" type="checkbox" data-default="<?= !empty($state['override']['defaults']['active']) ? '1' : '0' ?>" <?= !empty($state['override']['active']) ? 'checked' : '' ?>>Sonderansage aktiv</label><button class="button secondary small reset-check" type="button">Auf Standard</button></div>
                <div class="field"><label for="override-text">TTS-Text der Sonderansage</label><textarea id="override-text" data-default="<?= h($state['override']['defaults']['announcement'] ?? '') ?>"><?= h($state['override']['announcement'] ?? '') ?></textarea><button class="button secondary small reset-textarea" type="button">Auf Standard</button></div>
                <div class="field"><label for="override-expiry">Optionales Ablaufdatum mit Uhrzeit</label><input id="override-expiry" type="datetime-local" data-default="<?= h($state['override']['defaults']['expires_at'] ?? '') ?>" value="<?= h($state['override']['expires_at'] ?? '') ?>"><button class="button secondary small reset-input" type="button">Auf Standard</button></div>
                <div class="field"><label for="override-position">Position im Anrufablauf</label><select id="override-position" data-default="<?= h($state['override']['defaults']['position'] ?? 'statt_begruessung') ?>"><option value="statt_begruessung" <?= ($state['override']['position'] ?? '') === 'statt_begruessung' ? 'selected' : '' ?>>Anstelle der Begrüßungsansage</option><option value="vor_begruessung" <?= ($state['override']['position'] ?? '') === 'vor_begruessung' ? 'selected' : '' ?>>Vor der Begrüßungsansage</option><option value="nach_begruessung" <?= ($state['override']['position'] ?? '') === 'nach_begruessung' ? 'selected' : '' ?>>Nach der Begrüßungsansage</option></select><button class="button secondary small reset-select" type="button">Auf Standard</button></div>
                <div class="field"><label class="checkbox"><input id="override-block" type="checkbox" data-default="<?= !empty($state['override']['defaults']['block_phone_hours']) ? '1' : '0' ?>" <?= !empty($state['override']['block_phone_hours']) ? 'checked' : '' ?>>Normale Telefonzeiten sperren</label><button class="button secondary small reset-check" type="button">Auf Standard</button></div>
                <?php if (!empty($state['override']['active_preview']) || !empty($state['override']['candidate_preview'])): ?><div class="audio-grid">
                    <?php if (!empty($state['override']['active_preview'])): ?><div class="audio-item"><label>Derzeit verwendete Sonderansage anhören</label><audio controls preload="none" src="?api=audio&amp;kind=active&amp;name=override"></audio></div><?php endif; ?>
                    <?php if (!empty($state['override']['candidate_preview'])): ?><div class="audio-item"><label>Neue Sonderansage anhören</label><audio controls preload="none" src="?api=audio&amp;kind=candidate&amp;name=override"></audio></div><?php endif; ?>
                </div><?php endif; ?>
                <div class="announcement-controls">
                    <div class="source-control"><label for="override-source">Aktive Audioquelle</label><select id="override-source"><option value="tts" <?= ($state['override']['source'] ?? '') === 'tts' ? 'selected' : '' ?>>Automatisch (TTS)</option><option value="manuell" <?= ($state['override']['source'] ?? '') === 'manuell' ? 'selected' : '' ?> <?= empty($state['override']['manual_available']) ? 'disabled' : '' ?>>Manuelle Aufnahme</option></select></div>
                    <div class="source-control"><label for="override-record-extension">Aufnahme-Nebenstelle</label><select id="override-record-extension" <?= empty($state['extensions']) ? 'disabled' : '' ?>><?php foreach (($state['extensions'] ?? []) as $extension): ?><option value="<?= h($extension) ?>"><?= h($extension) ?></option><?php endforeach; ?></select></div>
                    <button class="button secondary" id="use-override-tts" type="button">Auf TTS umschalten</button>
                    <?php if (($state['override']['source'] ?? 'tts') === 'tts' && ($state['tts']['engine'] ?? 'kokoro') === 'qwen'): ?><button class="button secondary regenerate-tts" data-prompt="override" type="button">Noch einmal neu generieren</button><?php endif; ?>
                    <button class="button record-announcement" data-prompt="override" data-extension-select="override-record-extension" type="button" <?= empty($state['extensions']) ? 'disabled' : '' ?>>Genau diese Sonderansage aufnehmen</button>
                    <?php if (!empty($state['override']['candidate_available'])): ?><button class="button activate-candidate" data-prompt="override" type="button">Neue Sonderansage aktivieren</button><?php endif; ?>
                </div>
            </div>
            <div class="card mt18">
                <h3>Geplante und gespeicherte Sonderansagen</h3>
                <p class="muted">TTS, manuelle WAV, aktive Quelle und Zeitplanung bleiben pro Eintrag erhalten. Aktive Einträge benötigen unterschiedliche Prioritäten von 0 bis 1000.</p>
                <div class="field"><label for="override-preset-name">Name, zum Beispiel Weihnachten oder Quartalsanfang</label><input id="override-preset-name" type="text" maxlength="100" autocomplete="off"></div>
                <div class="planning-grid">
                    <div class="field"><label class="checkbox"><input id="override-preset-active" type="checkbox">Für neue Anrufe berücksichtigen</label></div>
                    <div class="field"><label for="override-preset-priority">Priorität</label><input id="override-preset-priority" type="number" min="0" max="1000" step="1" value="100"><span class="hint">Eine höhere Zahl hat Vorrang.</span></div>
                    <div class="field"><label for="override-preset-valid-from">Gültig ab, optional</label><input id="override-preset-valid-from" type="datetime-local"></div>
                    <div class="field"><label for="override-preset-expiry">Gültig bis, optional</label><input id="override-preset-expiry" type="datetime-local"></div>
                    <div class="field"><label for="override-preset-position">Position im Anrufablauf</label><select id="override-preset-position"><option value="statt_begruessung">Anstelle der Begrüßungsansage</option><option value="vor_begruessung">Vor der Begrüßungsansage</option><option value="nach_begruessung">Nach der Begrüßungsansage</option></select></div>
                    <div class="field"><label class="checkbox"><input id="override-preset-block" type="checkbox">Normale Telefonzeiten sperren</label><span class="hint">Bei einer Begrüßungsansage wird dann die Geschlossen-Ansage verwendet; der ärztliche Bereitschaftsdienst bleibt aktiv.</span></div>
                    <div class="field"><label for="override-preset-source">Zu verwendende Audioquelle</label><select id="override-preset-source"><option value="tts">Automatisch (TTS)</option><option value="manuell" <?= empty($state['override']['manual_available']) && empty($state['override']['candidate_available']) ? 'disabled' : '' ?>>Manuelle Aufnahme</option></select><span class="hint">Bei einem neuen Eintrag wird die vorhandene aktuelle Aufnahme beziehungsweise der neue Aufnahme-Kandidat mitgespeichert.</span></div>
                </div>
                <div class="announcement-controls">
                    <button class="button secondary" type="button" id="save-override-preset">Planung speichern</button>
                    <button class="button" type="button" id="record-new-override-preset" <?= empty($state['extensions']) ? 'disabled' : '' ?>>Neue Sonderansage aufnehmen</button>
                    <button class="button secondary" type="button" id="clear-override-preset">Neue Eingabe beginnen</button>
                </div>
                <?php if (empty($state['override_presets'])): ?><div class="empty">Noch keine Sonderansage gespeichert.</div><?php else: ?><div class="preset-grid">
                    <?php foreach (($state['override_presets'] ?? []) as $preset):
                        $runtimeStatus = $presetRuntimeStatus[(string)($preset['id'] ?? '')] ?? ['past' => false, 'future' => false];
                        $isPast = $runtimeStatus['past'];
                        $isFuture = $runtimeStatus['future'];
                        $isEffective = ($preset['id'] ?? '') === $effectivePresetId;
                        $isActive = !empty($preset['active']) && !$isPast;
                        $statusClass = $isPast ? 'status-past' : ($isActive ? 'status-active' : 'status-inactive');
                        $statusText = $isPast ? 'Vergangenheit' : ($isActive ? ($isEffective ? 'Aktiv – wird aktuell angesagt' : ($isFuture ? 'Aktiv – beginnt künftig' : 'Aktiv')) : 'Inaktiv');
                    ?>
                    <article class="preset-card <?= h($statusClass) ?>">
                        <div class="preset-head"><div><h4><?= h($preset['name']) ?></h4><div class="hint">Priorität <?= h($preset['priority']) ?> · <?= h($positionLabels[$preset['position'] ?? ''] ?? 'Unbekannte Position') ?> · <?= !empty($preset['block_phone_hours']) ? 'Telefonzeiten gesperrt' : 'Telefonzeiten bleiben gültig' ?></div><div class="hint">Gültig ab: <?= h($preset['valid_from'] ?: 'sofort') ?> · bis: <?= h($preset['expires_at'] ?: 'unbegrenzt') ?></div></div><div class="announcement-status"><span class="badge <?= h($statusClass) ?>"><?= h($statusText) ?></span><span class="badge"><?= ($preset['source'] ?? 'tts') === 'manuell' ? 'WAV gewählt' : 'TTS gewählt' ?></span></div></div>
                        <div class="preset-text"><?= h($preset['announcement']) ?></div>
                        <div class="audio-grid">
                            <?php if (!empty($preset['tts_preview'])): ?><div class="audio-item"><label>TTS anhören</label><audio controls preload="none" src="?api=audio&amp;kind=preset_tts&amp;name=<?= h($preset['id']) ?>"></audio></div><?php endif; ?>
                            <?php if (!empty($preset['manual_preview'])): ?><div class="audio-item"><label>Aufnahme anhören</label><audio controls preload="none" src="?api=audio&amp;kind=preset_manual&amp;name=<?= h($preset['id']) ?>"></audio></div><?php endif; ?>
                        </div>
                        <div class="announcement-controls">
                            <button class="button secondary load-preset" data-preset-id="<?= h($preset['id']) ?>" data-preset-source="tts" type="button">Mit TTS bearbeiten</button>
                            <?php if (($preset['source'] ?? 'tts') === 'tts' && ($state['tts']['engine'] ?? 'kokoro') === 'qwen'): ?><button class="button secondary regenerate-tts" data-prompt="<?= h($preset['prompt_name'] ?? ('override_' . $preset['id'])) ?>" type="button">TTS noch einmal neu generieren</button><?php endif; ?>
                            <?php if (!empty($preset['manual_available'])): ?><button class="button secondary load-preset" data-preset-id="<?= h($preset['id']) ?>" data-preset-source="manuell" type="button">Mit WAV bearbeiten</button><?php endif; ?>
                            <button class="button secondary rerecord-preset" data-preset-id="<?= h($preset['id']) ?>" type="button" <?= empty($state['extensions']) ? 'disabled' : '' ?>>Neu aufnehmen</button>
                            <button class="button danger delete-preset" data-preset-id="<?= h($preset['id']) ?>" type="button">Löschen</button>
                        </div>
                    </article>
                    <?php endforeach; ?>
                </div><?php endif; ?>
            </div>
        </section>
        <footer class="product-footer">Kienzlefon <?= h($productVersion) ?> · <a href="<?= h($productUrl) ?>"><?= h($productName) ?></a> · von <?= h($productAuthor) ?></footer>
    </main>
</div>
<div id="flash" class="flash" role="status" aria-live="polite"><strong id="flash-title"></strong><div id="flash-detail"></div></div>
<script nonce="<?= h($nonce) ?>">
const csrf = <?= json_encode($csrf, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT) ?>;
const overridePresets = <?= json_encode($state['override_presets'] ?? [], JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT) ?>;
const terminalCodes = new Set(['einstellungen_aktuell','ansagen_aktuell','ansagenerzeugung_fehlgeschlagen','aufnahme_gespeichert','aufnahme_verworfen','nebenstelle_nicht_erreichbar','vorlage_gespeichert','vorlage_geloescht','auftrag_abgelehnt']);
let selectedManualPreset = '';
let editingPresetId = '';
const flash = document.getElementById('flash');
function showFlash(title, detail = '', error = false) { document.getElementById('flash-title').textContent = title; document.getElementById('flash-detail').textContent = detail; flash.classList.toggle('error', error); flash.classList.add('show'); }
let directory;
let bookRequest = 0;
const routeLabels = {entry:'Normaler Eingang', queue:<?= ($state['contact']['contact_mode'] ?? 'queue') === 'callback' ? "'Praxiskontakt · kurze Rückrufaufnahme'" : "'Warteschlange'" ?>, priority:'Warteschlange mit hoher Priorität', red:'ROT', extension:'Nebenstelle'};

function makeElement(tag, text = '', className = '') {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = className;
    return node;
}

function bookButton(label, action) {
    const button = makeElement('button', label);
    button.type = 'button';
    button.addEventListener('click', () => safely(action));
    return button;
}

// Compare with what this form actually displayed, including dynamic editors.
// A list (one day's time ranges or the menu order) is a single editable value.
function changes(before, after) {
    const changed = {};
    for (const [key, value] of Object.entries(after)) {
        if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
            const nested = changes(before[key] ?? {}, value);
            if (Object.keys(nested).length) changed[key] = nested;
        } else if (JSON.stringify(value) !== JSON.stringify(before[key])) {
            changed[key] = value;
        }
    }
    return changed;
}

function saveChanged(delta, action = 'save', identifiers = {}) {
    if (!Object.keys(delta).length) return showFlash('Keine Änderungen');
    return queue({action, ...identifiers, ...delta});
}

function submitBook(action, data) {
    return queue({action, ...data});
}

function lineCapacity(line) {
    if (line.main) return 'Hauptnummer';
    if (!line.own_channels) return 'gemeinsame Kanäle';
    return line.own_channels === 1 ? '1 eigener Kanal' : line.own_channels + ' eigene Kanäle';
}

function editBook(key, row = {}) {
    const form = document.getElementById('edit-' + key);
    const isPhone = key === 'phones';
    const title = isPhone ? 'Nebenstelle' : 'Eingangsrufnummer';
    const creating = isPhone ? !row.extension : !row.id;
    const fields = makeElement('div', '', 'book-fields');
    form.replaceChildren(makeElement('h3', title + (creating ? ' anlegen' : ' bearbeiten')), fields);
    function field(name, label, type = 'text', initial = '') {
        const container = makeElement('label', label, 'field');
        const options = typeof type === 'object';
        const el = makeElement(options ? 'select' : 'input');
        el.name = name;
        if (options) {
            Object.entries(type).forEach(([value, name]) => el.add(new Option(name, value)));
        } else {
            el.type = type;
            if (type === 'password') el.autocomplete = 'new-password';
        }
        if (type === 'checkbox') {
            container.className = 'checkbox';
            el.checked = row[name] === true;
            container.prepend(el);
        } else {
            el.value = row[name] ?? initial;
            container.append(el);
        }
        fields.append(container);
        return el;
    }
    const input = form.elements;
    if (isPhone) {
        const ext = field('extension', 'Nebenstellennummer');
        ext.readOnly = !creating;
        ext.required = true;
        if (creating) ext.pattern = '[1-9][0-9]{2,3}';
        field('label', 'Name').required = true;
        const kind = field('kind', 'Telefon', {sip:'SIP-Telefon',external:'Externes Telefon'}, 'sip');
        const mobile = field('mobile', 'Externe Zielrufnummer');
        const numbers = {'':'Praxis-Standard'};
        directory.lines.filter(line => line.outbound).forEach(line => {
            numbers[line.id] = line.did + ' · ' + lineCapacity(line);
        });
        const main = numbers.main ? 'main' : '';
        const toMobile = field('mobile_caller_id', 'Leitung zum Handy', numbers, row.caller_id ?? main);
        const caller = field('caller_id', 'Absenderrufnummer', numbers);
        const phoneHint = makeElement('p', 'Damit der Anruf zum Handy keinen Kanal der Hauptleitung belegt, eine Zusatzleitung mit eigenen Kanälen wählen. Bei Belegung weicht die Anlage nicht auf die Hauptleitung aus.', 'hint');
        fields.after(phoneHint);
        const selected = {sip:row.caller_id ?? '', external:row.kind === 'external' ? caller.value : main};
        if (row.kind !== 'external') toMobile.value = main;
        caller.onchange = () => { selected[kind.value] = caller.value; };
        const reset = field('reset_password', 'Neues SIP-Passwort erzeugen', 'checkbox');
        let password;
        if (!creating && row.kind === 'sip') {
            password = field('password', 'SIP-Passwort', 'password');
            password.readOnly = true;
            const revision = directory.revision;
            const reveal = bookButton('Anzeigen', async () => {
                if (password.type === 'text') {
                    password.type = 'password';
                    password.value = '';
                    reveal.textContent = 'Anzeigen';
                    return;
                }
                reveal.disabled = true;
                try {
                    const response = await fetch('?api=sip-password', {
                        method:'POST', credentials:'same-origin', cache:'no-store',
                        headers:{'X-CSRF-Token':csrf}, body:new URLSearchParams({extension:row.extension, revision})
                    });
                    const result = await response.json();
                    if (!response.ok) throw new Error(result.error || 'SIP-Passwort nicht verfügbar');
                    if (!password.isConnected || form.hidden || kind.value !== 'sip') return;
                    password.value = result.password;
                    password.type = 'text';
                    reveal.textContent = 'Verbergen';
                } finally {
                    reveal.disabled = false;
                }
            });
            password.parentElement.append(reveal);
        }
        kind.onchange = () => {
            mobile.required = kind.value === 'external';
            mobile.parentElement.hidden = !mobile.required;
            toMobile.parentElement.hidden = phoneHint.hidden = !mobile.required;
            caller.parentElement.firstChild.textContent = mobile.required
                ? 'Leitung zum Gesprächspartner' : 'Absenderrufnummer';
            caller.value = selected[kind.value];
            reset.parentElement.hidden = creating || row.kind !== 'sip' || mobile.required;
            if (password) password.parentElement.hidden = mobile.required;
        };
        kind.onchange();
    } else {
        field('did', 'Eingangsrufnummer').required = true;
        const route = field('route', 'Ziel', routeLabels, 'entry');
        const select = field('extension', 'Zielnebenstelle', Object.fromEntries(
            directory.phones.map(p => [p.extension, p.extension + ' · ' + p.label])));
        route.onchange = () => {
            select.parentElement.hidden = route.value !== 'extension';
            select.required = !select.parentElement.hidden;
        };
        route.onchange();
        field('user', 'SIP-Anmeldename').required = !row.main;
        field('domain', 'SIP-Server').required = !row.main;
        field('password', creating ? 'SIP-Passwort' : 'SIP-Passwort (leer zum Beibehalten)', 'password');
        field('outbound_proxy', 'Outbound-Proxy (optional)');
        const lifetime = field('expiration', 'Registrierungsdauer in Sekunden', 'number', 300);
        lifetime.min = 1;
        lifetime.max = 86400;
        lifetime.required = true;
        field('outbound', 'Als Absenderrufnummer freigeben', 'checkbox');
        if (!row.main) {
            const channels = field('own_channels', 'Eigene Sprachkanäle', 'number', 0);
            channels.min = 0;
            channels.max = 2147483647;
            channels.required = true;
            fields.after(makeElement('p', '0 teilt die Kanäle der Hauptleitung. Nur bei einem unabhängigen SIP-Anschluss die Anzahl seiner eigenen Kanäle eintragen. Das Limit gilt für eingehende und ausgehende Gespräche zusammen.', 'hint'));
        }
        field('clear_password', 'Leeres SIP-Passwort verwenden (Telekom)', 'checkbox').onchange = e => {
            input.password.disabled = e.target.checked;
            if (e.target.checked) input.password.value = '';
        };
    }
    const save = makeElement('button', 'Speichern', 'button');
    save.type = 'submit';
    form.append(save, document.createTextNode(' '), bookButton('Abbrechen', () => {
        form.hidden = true;
        form.replaceChildren();
    }));
    const read = () => isPhone ? {
        label:input.label.value.trim(), kind:input.kind.value,
        mobile:input.kind.value === 'external' ? input.mobile.value.trim() : '',
        mobile_caller_id:input.kind.value === 'external' ? input.mobile_caller_id.value : '',
        caller_id:input.caller_id.value,
        reset_password:input.kind.value === 'sip' && input.reset_password.checked
    } : {
        did:input.did.value.trim(), user:input.user.value.trim(),
        password:input.password.value, clear_password:input.clear_password.checked,
        domain:input.domain.value.trim(), outbound_proxy:input.outbound_proxy.value.trim(),
        route:input.route.value, outbound:input.outbound.checked, expiration:Number(input.expiration.value),
        ...(row.main ? {} : {own_channels:Number(input.own_channels.value)}),
        extension:input.route.value === 'extension' ? input.extension.value : ''
    };
    const initial = read();
    form.onsubmit = event => {
        event.preventDefault();
        safely(async () => {
            const values = read();
            const delta = creating ? values : changes(initial, values);
            if (!creating && !Object.keys(delta).length) return showFlash('Keine Änderungen');
            if (isPhone) {
                if ((values.reset_password || (!creating && values.kind !== row.kind)) &&
                    !confirm('Der bisherige Telefonzugang wird ersetzt. Fortfahren?')) return;
                if (values.kind === 'external' && delta.kind) {
                    delta.caller_id = values.caller_id;
                    delta.mobile_caller_id = values.mobile_caller_id;
                }
                await submitBook('save_phone', {phone:{extension:input.extension.value.trim(), create:creating, ...delta}});
            } else {
                await submitBook('save_line', {line:{id:row.id || '', ...delta}});
            }
        });
    };
    form.hidden = false;
    form.querySelector('input:not([readonly])').focus();
    form.scrollIntoView({block:'nearest'});
}

async function showBook(key) {
    const request = ++bookRequest;
    const editor = document.getElementById('edit-' + key);
    editor.hidden = true;
    editor.replaceChildren();
    const create = document.getElementById('new-' + key);
    create.disabled = true;
    const response = await fetch('?api=telefonie', {credentials:'same-origin', cache:'no-store'});
    const result = await response.json();
    if (request !== bookRequest) return;
    if (!response.ok) throw new Error(result.error || 'Telefonie nicht verfügbar');
    directory = result;
    const list = document.getElementById('list-' + key);
    list.replaceChildren();
    create.disabled = false;
    create.onclick = () => editBook(key);
    const phone = key === 'phones';
    for (const row of directory[key]) {
        const number = phone ? row.extension : row.did;
        const label = phone ? row.extension + ' · ' + row.label : row.did + (row.main ? ' · Hauptnummer' : '');
        const info = phone ? (row.kind === 'sip' ? 'SIP-Telefon' : 'Extern · ' + row.mobile)
            : routeLabels[row.route] + (row.extension ? ' ' + row.extension : '')
                + (row.own_channels ? ' · ' + lineCapacity(row) : '');
        const item = makeElement('div', '', 'book-row');
        item.append(makeElement('strong', label), makeElement('span', info), bookButton('Bearbeiten', () => editBook(key, row)));
        if (!row.main) item.append(bookButton('Entfernen', async () => {
            if (!confirm(label + ' wirklich entfernen?')) return;
            if (phone) await submitBook('delete_phone', {extension:number});
            else await submitBook('delete_line', {line_id:row.id});
        }));
        list.append(item);
    }
}

function page(name) { if (name === "phones" || name === "lines") safely(() => showBook(name)); document.querySelectorAll('.page').forEach(el => el.classList.toggle('active', el.id === 'page-' + name)); document.querySelectorAll('nav button').forEach(el => el.classList.toggle('active', el.dataset.page === name)); location.hash = name; }
document.querySelectorAll('nav button').forEach(button => button.addEventListener('click', () => page(button.dataset.page)));
document.querySelectorAll('[data-go]').forEach(button => button.addEventListener('click', () => page(button.dataset.go)));
if (location.hash) page(location.hash.slice(1));
document.querySelectorAll('.reset-input').forEach(button => button.addEventListener('click', () => { const input = button.parentElement.querySelector('input'); input.value = input.dataset.default || ''; }));
document.querySelectorAll('.reset-prompt').forEach(button => button.addEventListener('click', () => { const input = button.closest('.field').querySelector('textarea'); input.value = input.dataset.default || ''; }));
document.querySelectorAll('.reset-check').forEach(button => button.addEventListener('click', () => { const input = button.parentElement.querySelector('input'); input.checked = input.dataset.default === '1'; }));
document.querySelectorAll('.reset-textarea').forEach(button => button.addEventListener('click', () => { const input = button.parentElement.querySelector('textarea'); input.value = input.dataset.default || ''; }));
document.querySelectorAll('.reset-select').forEach(button => button.addEventListener('click', () => { const input = button.parentElement.querySelector('select'); input.value = input.dataset.default || ''; }));
function splitRanges(value) { return value.split(',').map(item => item.trim()).filter(Boolean); }
async function queue(payload) { const response = await fetch('?api=job', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf}, body:JSON.stringify(payload)}); const value = await response.json(); if (!response.ok || !value.ok) throw new Error(value.error || 'Auftrag konnte nicht gestartet werden.'); showFlash('Auftrag angenommen', 'Der sichere Dienst verarbeitet die Änderung.'); const done = await poll(value.job_id, payload.action);
    if (value.invite && done === 'einstellungen_aktuell') {
        window.prompt('Einmalcode für den T2med-Installer. Jetzt kopieren, zehn Minuten gültig.', value.invite);
    }
}
async function poll(job, action) { for (;;) { await new Promise(resolve => setTimeout(resolve, 900)); const response = await fetch('?api=status&job=' + encodeURIComponent(job), {cache:'no-store'}); const value = await response.json(); if (!value.status) continue; const status = value.status; showFlash(status.label || status.code, status.detail || '', ['ansagenerzeugung_fehlgeschlagen','aufnahme_verworfen','nebenstelle_nicht_erreichbar','auftrag_abgelehnt'].includes(status.code)); if (action === 'record_override_preset' && ['ansagen_aktuell','aufnahme_gespeichert'].includes(status.code)) continue; if (status.code === 'hoerprobe_bereit') {
    const audio = document.getElementById('google-sample');
    audio.src = '?api=audio&kind=google&name=' + encodeURIComponent(job);
    audio.hidden = false;
    audio.play().catch(() => {});
    return;
} if (terminalCodes.has(status.code)) { if (['einstellungen_aktuell','ansagen_aktuell','aufnahme_gespeichert','vorlage_gespeichert','vorlage_geloescht'].includes(status.code)) setTimeout(() => location.reload(), 700); return status.code; } } }
async function safely(task) { try { await task(); } catch (error) { showFlash('Vorgang nicht möglich', error instanceof Error ? error.message : String(error), true); } }
function promptValues() { const prompts = {}; document.querySelectorAll('textarea[data-prompt]').forEach(input => prompts[input.dataset.prompt] = input.value); return prompts; }
function promptModeValues() { const modes = {}; document.querySelectorAll('[data-prompt-mode]').forEach(input => modes[input.dataset.promptMode] = input.value); document.querySelectorAll('[data-prompt-enabled]').forEach(input => modes[input.dataset.promptEnabled] = input.checked ? 'immer' : 'deaktiviert'); return modes; }
function sourceValues() { const sources = {}; document.querySelectorAll('[data-source]').forEach(input => sources[input.dataset.source] = input.value); return sources; }
function ttsValues() { return {engine:document.getElementById('tts-engine').value, qwen_voice:document.getElementById('qwen-voice').value}; }
function validatePromptTexts(prompts) { for (const [name, value] of Object.entries(prompts)) { if (name !== 'phone_hours' && !value.trim()) throw new Error('Ansagetexte dürfen nicht leer gespeichert werden. Deaktivieren Sie die Ansage ausdrücklich im Anrufsbaum.'); } }
const originalPrompts = {prompts:promptValues(), sources:sourceValues(), tts:ttsValues()};
async function savePrompts() {
    const tts = ttsValues();
    const delta = changes(originalPrompts, {prompts:promptValues(), sources:sourceValues(), tts});
    validatePromptTexts(delta.prompts ?? {});
    const activeTtsChanged = delta.tts?.engine !== undefined ||
        (tts.engine === 'qwen' && delta.tts?.qwen_voice !== undefined);
    if (activeTtsChanged && !confirm('Modell oder Sprecher wurden geändert. Alle automatischen TTS-Ansagen werden neu erzeugt. Manuelle Aufnahmen bleiben erhalten. Fortfahren?')) return;
    // Explicitly saving prompts also refreshes audio after a Google rate change.
    await queue({action:'save', ...delta});
}
function calltreeValues() {
    const ivr_keys = Object.fromEntries([...document.querySelectorAll('[data-ivr-key]')].map(input => [input.dataset.ivrKey, input.value.trim()]));
    const orders = Object.fromEntries([...document.querySelectorAll('[data-sort-list]')].map(list =>
        [list.dataset.sortList, [...list.children].map(row => row.dataset.sortItem)]));
    const el = key => document.getElementById('contact-' + key);
    if (el('settings')) {
        orders.contact = {contact_mode:el('mode').value, callback_limit_enabled:el('limit-on').checked,
            callback_limit:Number(el('limit').value), callback_timeout_enabled:el('timeout-on').checked,
            callback_timeout:Number(el('timeout').value), callback_without_message:el('empty').checked};
    }
    return {prompt_modes:promptModeValues(), ivr_keys, ...orders};
}
const originalTree = calltreeValues();
function saveCalltree() {
    if (document.getElementById('contact-settings') && (!document.getElementById('contact-limit').reportValidity()
            || !document.getElementById('contact-timeout').reportValidity())) return;
    return saveChanged(changes(originalTree, calltreeValues()));
}
function routingValues() {
    const members = {};
    for (const group of document.querySelectorAll('[data-routing-extension]')) {
        const {routingExtension, routingRoute} = group.dataset;
        const member = {penalty:0};
        for (const input of group.querySelectorAll('[data-routing-key]')) {
            member[input.dataset.routingKey] = input.type === 'number' ? input.valueAsNumber : input.checked;
        }
        members[routingExtension] ??= {};
        members[routingExtension][routingRoute] = member;
    }
    return {remote_enabled:document.getElementById('routing-remote')?.checked, members};
}
const originalRouting = routingValues();
function saveRoutingPolicy() {
    if ([...document.querySelectorAll('[data-routing-key]')].some(input => !input.reportValidity())) return;
    const names = {};
    for (const input of document.querySelectorAll('[data-phone-name]')) {
        if (!input.value.trim()) throw new Error('Bitte einen Gerätenamen eingeben.');
        if (input.value !== input.defaultValue) {
            const name = input.value.trim();
            if (new TextEncoder().encode(name).length > 79) {
                throw new Error('Gerätename für ' + input.dataset.phoneName + ' überschreitet die Asterisk-Grenze von 79 UTF-8-Bytes.');
            }
            names[input.dataset.phoneName] = name;
        }
    }
    const policy = changes(originalRouting, routingValues());
    return saveChanged({...(Object.keys(names).length ? {names} : {}),
        ...(Object.keys(policy).length ? {policy} : {})}, 'save_routing_policy');
}
const originalMusic = document.getElementById('hold-music-mode')?.value;
function saveAssistant() {
    const input = document.getElementById('assistant-enabled');
    return saveChanged(changes({assistant:{enabled:input.defaultChecked}}, {assistant:{enabled:input.checked}}));
}
function saveHoldMusic() {
    return saveChanged(changes({hold_music:{mode:originalMusic}},
        {hold_music:{mode:document.getElementById('hold-music-mode').value}}));
}
function overridePresetValues() { const priority = Number(document.getElementById('override-preset-priority').value); if (!Number.isInteger(priority)) throw new Error('Bitte geben Sie eine ganzzahlige Priorität ein.'); return {preset_id:editingPresetId, name:document.getElementById('override-preset-name').value, announcement:document.getElementById('override-text').value, active:document.getElementById('override-preset-active').checked, priority, valid_from:document.getElementById('override-preset-valid-from').value, expires_at:document.getElementById('override-preset-expiry').value, block_phone_hours:document.getElementById('override-preset-block').checked, position:document.getElementById('override-preset-position').value, source:document.getElementById('override-preset-source').value}; }
function overrideValues() {
    const source = document.getElementById('override-source').value;
    const override = {
        active:document.getElementById('override-active').checked,
        announcement:document.getElementById('override-text').value,
        expires_at:document.getElementById('override-expiry').value,
        block_phone_hours:document.getElementById('override-block').checked,
        position:document.getElementById('override-position').value
    };
    if (source === 'manuell' && selectedManualPreset) override.manual_preset_id = selectedManualPreset;
    return {override, sources:{override:source}};
}
const originalOverride = overrideValues();
function saveOverride() {
    const delta = changes(originalOverride, overrideValues());
    if (delta.override?.manual_preset_id) delta.sources = {override:'manuell'};
    return saveChanged(delta);
}
function findPreset(id) { return overridePresets.find(item => item.id === id); }
function loadPreset(id, source) { const preset = findPreset(id); if (!preset) throw new Error('Die gespeicherte Sonderansage wurde nicht gefunden.'); document.getElementById('override-preset-name').value = preset.name; document.getElementById('override-text').value = preset.announcement; document.getElementById('override-preset-block').checked = Boolean(preset.block_phone_hours); document.getElementById('override-preset-position').value = preset.position || 'statt_begruessung'; document.getElementById('override-preset-active').checked = Boolean(preset.active); document.getElementById('override-preset-priority').value = String(preset.priority ?? 100); document.getElementById('override-preset-valid-from').value = preset.valid_from || ''; document.getElementById('override-preset-expiry').value = preset.expires_at || ''; const presetSource = document.getElementById('override-preset-source'); if (source === 'manuell') presetSource.querySelector('option[value="manuell"]').disabled = false; presetSource.value = source; const sourceSelect = document.getElementById('override-source'); if (source === 'manuell') { const manualOption = sourceSelect.querySelector('option[value="manuell"]'); manualOption.disabled = false; sourceSelect.value = 'manuell'; selectedManualPreset = id; } else { sourceSelect.value = 'tts'; selectedManualPreset = ''; } editingPresetId = id; window.scrollTo({top:document.getElementById('page-override').offsetTop, behavior:'smooth'}); showFlash('Planung geladen', source === 'manuell' ? 'Die WAV-Fassung ist für diesen Eintrag ausgewählt.' : 'Die TTS-Fassung ist für diesen Eintrag ausgewählt.'); }
function presetChanges() {
    const {preset_id, ...values} = overridePresetValues();
    return preset_id ? changes(findPreset(preset_id), values) : values;
}
function saveOverridePreset() {
    return saveChanged(presetChanges(), 'save_override_preset', {preset_id:editingPresetId});
}
function recordOverridePreset(values = {preset_id:editingPresetId, ...presetChanges()}) {
    const extension = document.getElementById('override-record-extension').value;
    return queue({action:'record_override_preset', ...values, extension});
}
for (const list of document.querySelectorAll('[data-sort-list]')) {
    let moving = null;
    list.addEventListener('dragstart', event => {
        moving = event.target.closest('[data-sort-item]');
        if (moving) event.dataTransfer.setData('text/plain', moving.dataset.sortItem);
    });
    list.addEventListener('dragover', event => { if (moving) event.preventDefault(); });
    list.addEventListener('drop', event => {
        if (!moving) return;
        event.preventDefault();
        const target = event.target.closest('[data-sort-item]');
        if (target && target !== moving) {
            const bounds = target.getBoundingClientRect();
            list.insertBefore(moving, event.clientY < bounds.top + bounds.height / 2 ? target : target.nextElementSibling);
        }
    });
    list.addEventListener('dragend', () => { moving = null; });
    list.addEventListener('click', event => {
        const button = event.target.closest('[data-move]');
        if (!button) return;
        const row = button.closest('[data-sort-item]');
        if (button.dataset.move === '-1' && row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
        if (button.dataset.move === '1' && row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
        button.focus();
    });
}
document.getElementById('save-practice').addEventListener('click', () => safely(() => {
    const input = document.getElementById('practice-name');
    return saveChanged(changes({practice_name:input.defaultValue}, {practice_name:input.value}));
}));
document.querySelectorAll('[data-rate-action]').forEach(button => button.addEventListener('click', () => safely(() => {
    const input = document.getElementById('google-rate');
    if (!input.reportValidity() || !input.value) throw new Error('Bitte ein gültiges Sprechtempo eingeben.');
    if (button.dataset.rateAction === 'save_google_rate' && input.valueAsNumber === Number(input.defaultValue))
        return showFlash('Keine Änderungen');
    return queue({action:button.dataset.rateAction, rate:input.valueAsNumber});
})));
document.querySelectorAll('[data-local-member]').forEach(button => button.addEventListener('click', () => safely(() => {
    const group = button.closest('[data-routing-extension]');
    return queue({action:'set_local_member',
        extension:group.dataset.routingExtension, route:group.dataset.routingRoute, member:button.dataset.localMember === '1'});
})));
function scheduleValues() {
    const schedules = {};
    document.querySelectorAll('[data-schedule]').forEach(input => {
        schedules[input.dataset.schedule] ??= {};
        schedules[input.dataset.schedule][input.dataset.day] = splitRanges(input.value);
    });
    return {schedules};
}
const originalTimes = scheduleValues();
document.getElementById('save-times').addEventListener('click', () =>
    safely(() => saveChanged(changes(originalTimes, scheduleValues()))));
document.getElementById('save-calltree').addEventListener('click', () => safely(saveCalltree));
document.getElementById('save-routing-policy')?.addEventListener('click', () => safely(saveRoutingPolicy));
document.getElementById('save-prompts').addEventListener('click', () => safely(savePrompts));
const saveAssistantButton = document.getElementById('save-assistant'); if (saveAssistantButton) saveAssistantButton.addEventListener('click', () => safely(saveAssistant));
const linkPanel = document.getElementById('control-link');
const contactMode = document.getElementById('contact-mode');
if (contactMode) {
    const displayLimits = () => document.getElementById('contact-limits').hidden = contactMode.value !== 'queue';
    contactMode.addEventListener('change', displayLimits);
    displayLimits();
}
if (linkPanel) {
    const checked = box => Array.from(box.querySelectorAll('[data-right]:checked'), el => el.dataset.right);
    const submitLink = data => queue({action:'control_link', ...data});
    document.getElementById('link-refresh').addEventListener('click', () => safely(() => submitLink({operation:'refresh'})));
    const network = document.getElementById('link-network');
    const networkValues = () => {
        const {bind,source,port,tls} = network.elements;
        return {bind:bind.value, source:source.value.trim(), port:Number(port.value), tls:tls.checked};
    };
    const originalNetwork = <?= !empty($net) ? 'networkValues()' : '{}' ?>;
    network.elements.bind.addEventListener('change', () => {
        const {bind, source, tls} = network.elements;
        const local = bind.value.startsWith('127.') || bind.value === '::1';
        source.value = local ? bind.value : '';
        tls.checked = !local;
    });
    network.addEventListener('submit', event => {
        event.preventDefault();
        const delta = changes(originalNetwork, networkValues());
        if (!Object.keys(delta).length) return showFlash('Keine Änderungen');
        if (confirm('Die neue Bindung kann bestehende Verbindungen unterbrechen. Jetzt übernehmen?'))
            safely(() => submitLink({operation:'network', ...delta}));
    });
    document.getElementById('link-invite')?.addEventListener('submit', event => {
        event.preventDefault();
        safely(() => submitLink({operation:'issue', permissions:checked(event.target),
            directory_allowed:event.target.elements.directory_allowed.checked}));
    });
    linkPanel.querySelectorAll('.link-account').forEach(form => form.addEventListener('submit', event => {
        event.preventDefault();
        const operation = event.submitter?.value;
        if (!operation) return;
        const data = {operation, installation_id:form.dataset.installation};
        if (operation === 'approve') {
            const values = property => ({
                directory_allowed:form.elements.directory_allowed[property],
                permissions:Object.fromEntries(Array.from(form.querySelectorAll('[data-right]'),
                    input => [input.dataset.right, input[property]]))
            });
            data.changes = changes(values('defaultChecked'), values('checked'));
            if (!Object.keys(data.changes).length) return showFlash('Keine Änderungen');
        }
        const question = operation === 'retire' ?
            'Hat T2med die neue Verbindung erfolgreich geprüft und übernommen? Die alten Middleware-Zugänge einschließlich AMI werden abgeschaltet.' :
            event.submitter.textContent.trim() + ' für diese Installation bestätigen?';
        if (!confirm(question)) return;
        if (operation === 'retire') {
            data.confirmed = true;
            data.revision = form.dataset.revision;
        }
        safely(() => submitLink(data));
    }));
}
const commanderForm = document.getElementById('commander-settings');
if (commanderForm) {
    const ip = document.getElementById('commander-ip');
    const token = document.getElementById('commander-token');
    const remove = document.getElementById('commander-remove-token');
    ip.addEventListener('input', () => {
        if (remove) {
            remove.disabled = ip.value.trim() !== ip.defaultValue;
            if (remove.disabled) remove.checked = false;
        }
    });
    commanderForm.addEventListener('submit', event => {
        event.preventDefault();
        safely(async () => {
            const enabled = document.getElementById('commander-enabled').checked;
            if (!ip.value.trim() && (enabled || token.value)) throw new Error('Bitte die IP-Adresse des Commanders eingeben.');
            if (remove?.checked && token.value) throw new Error('Bitte den Token entweder ersetzen oder entfernen.');
            const delta = changes({ip:ip.defaultValue, enabled:document.getElementById('commander-enabled').defaultChecked},
                                  {ip:ip.value.trim(), enabled});
            if (token.value || remove?.checked) {
                delta.token_ip = ip.value.trim();
                if (token.value) delta.token = token.value;
                if (remove?.checked) delta.remove_token = true;
            }
            await saveChanged(delta, 'save_commander');
        });
    });
}
const saveHoldMusicButton = document.getElementById('save-hold-music'); if (saveHoldMusicButton) saveHoldMusicButton.addEventListener('click', () => safely(saveHoldMusic));
document.getElementById('save-override').addEventListener('click', () => safely(saveOverride));
document.getElementById('save-override-preset').addEventListener('click', () => safely(saveOverridePreset));
document.getElementById('record-new-override-preset').addEventListener('click', () => safely(recordOverridePreset));
document.getElementById('clear-override-preset').addEventListener('click', () => { editingPresetId = ''; selectedManualPreset = ''; document.getElementById('override-preset-name').value = ''; document.getElementById('override-preset-active').checked = false; document.getElementById('override-preset-priority').value = '100'; document.getElementById('override-preset-valid-from').value = ''; document.getElementById('override-preset-expiry').value = ''; document.getElementById('override-preset-position').value = 'statt_begruessung'; document.getElementById('override-preset-block').checked = false; document.getElementById('override-preset-source').value = 'tts'; showFlash('Neue Eingabe', 'Geben Sie einen neuen Namen ein. Der aktuelle TTS-Text bleibt als Ausgangspunkt erhalten.'); });
document.querySelectorAll('.use-tts').forEach(button => button.addEventListener('click', () => safely(async () => { const card = button.closest('.announcement-card'); card.querySelector('[data-source]').value = 'tts'; await savePrompts(); })));
document.querySelectorAll('.regenerate-tts').forEach(button => button.addEventListener('click', () => safely(async () => { if (!confirm('Für genau diese Ansage eine neue TTS-Variante erzeugen und nach erfolgreicher Prüfung aktivieren?')) return; await queue({action:'regenerate_prompt', prompt:button.dataset.prompt}); })));
document.getElementById('use-override-tts').addEventListener('click', () => safely(async () => { document.getElementById('override-source').value = 'tts'; selectedManualPreset = ''; await saveOverride(); }));
document.getElementById('override-source').addEventListener('change', event => { if (event.target.value !== 'manuell') selectedManualPreset = ''; });
document.querySelectorAll('.record-announcement').forEach(button => button.addEventListener('click', () => safely(async () => { const extension = document.getElementById(button.dataset.extensionSelect).value; await queue({action:'record', prompt:button.dataset.prompt, extension}); })));
document.querySelectorAll('.activate-candidate').forEach(button => button.addEventListener('click', () => safely(async () => { await queue({action:'activate_candidate', prompt:button.dataset.prompt}); })));
document.querySelectorAll('.load-preset').forEach(button => button.addEventListener('click', () => safely(async () => loadPreset(button.dataset.presetId, button.dataset.presetSource))));
document.querySelectorAll('.rerecord-preset').forEach(button => button.addEventListener('click', () => safely(async () => { const preset = findPreset(button.dataset.presetId); if (!preset) throw new Error('Die gespeicherte Sonderansage wurde nicht gefunden.'); await recordOverridePreset({preset_id:preset.id}); })));
document.querySelectorAll('.delete-preset').forEach(button => button.addEventListener('click', () => safely(async () => { const preset = findPreset(button.dataset.presetId); if (!preset) throw new Error('Die gespeicherte Sonderansage wurde nicht gefunden.'); if (!confirm('Gespeicherte Sonderansage „' + preset.name + '“ löschen?')) return; await queue({action:'delete_override_preset', preset_id:preset.id}); })));
// Beim nächsten Abspielen die aktuelle Telefonansage neu abrufen.
document.querySelectorAll('audio[src*="kind=active"]').forEach(audio => {
    audio.addEventListener('ended', () => audio.load());
});
document.querySelectorAll('[data-tree-play]').forEach(button => button.addEventListener('click', () => safely(async () => { const audio = document.getElementById(button.dataset.treePlay); if (!(audio instanceof HTMLAudioElement)) throw new Error('Für diese Ansage ist noch keine Vorschau verfügbar.'); document.querySelectorAll('#page-calltree audio').forEach(item => { if (item !== audio) { item.pause(); item.currentTime = 0; } }); await audio.play(); })));
</script>
<?php endif; ?>
</body>
</html>
