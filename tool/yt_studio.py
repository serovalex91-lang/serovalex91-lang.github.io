#!/usr/bin/env python3
"""YouTube-канал Алексея через YouTube Data API: вход кодом на телефоне (OAuth для устройств), дальше — правки канала.

  python3 -I yt_studio.py auth start     код для google.com/device; Алексей вводит его и разрешает доступ
  python3 -I yt_studio.py auth finish    когда он написал «ввёл»: забрать доступ, показать, к какому каналу подключились
  python3 -I yt_studio.py status         подключён ли и к какому каналу
  python3 -I yt_studio.py revoke         отозвать доступ у Google и стереть его с сервера

Ключи приложения — в /settings: YOUTUBE_CLIENT_ID и YOUTUBE_CLIENT_SECRET (клиент «TVs and Limited Input devices»,
приложение в режиме «In production» — в режиме Testing доступ живёт 7 дней). Доступ (refresh token) — в
~/workspace/.yt_studio/token.json (права 600, папка 700, в .gitignore; сам ~ закрыт на запись). Ключи и токены в вывод
не попадают никогда.
Права — https://www.googleapis.com/auth/youtube: вход кодом других прав YouTube не даёт (документация Google, 21.11.2026).
Можно: описание канала, страна, ключевые слова; названия, описания, теги, доступ видео; плейлисты; обложки.
Нельзя: адрес @ и имя канала, субтитры файлом, статистика YouTube Analytics, публичная загрузка видео.
"""
import argparse, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

SCOPE = "https://www.googleapis.com/auth/youtube"
DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
HOME = Path(os.environ.get("YT_STUDIO_HOME") or Path.home() / "workspace" / ".yt_studio")  # ~ закрыт на запись (22.11)
PENDING, TOKEN = HOME / "pending.json", HOME / "token.json"

WHY = {  # ошибки Google → что сделать
    "invalid_client": "Google не знает такой ключ приложения: проверь YOUTUBE_CLIENT_ID и YOUTUBE_CLIENT_SECRET в /settings "
                      "и что тип клиента — «TVs and Limited Input devices»",
    "unauthorized_client": "тип клиента не тот — нужен «TVs and Limited Input devices»",
    "invalid_scope": "Google не дал права YouTube этому клиенту — нужен тип «TVs and Limited Input devices»",
    "org_internal": "приложение ограничено организацией — в Google Auth Platform → Audience нужен тип External",
    "admin_policy_enforced": "администратор Google Workspace запрещает эти права — нужен личный аккаунт Google",
    "access_denied": "на экране Google нажали «Отмена» — доступ не выдан; нужен новый код",
    "expired_token": "код истёк (действует около 30 минут) — нужен новый",
    "invalid_grant": "код уже использован или истёк — нужен новый",
}


class StudioError(Exception):
    pass


def explain(d):
    err = (d or {}).get("error") or "ошибка"
    if isinstance(err, dict):  # ошибки API приходят объектом
        return f"YouTube API: {err.get('message', err)}"
    return WHY.get(err) or f"{err}: {(d or {}).get('error_description', '')}".rstrip(": ")


def creds():
    cid = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    sec = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    if not cid or not sec:
        raise StudioError("нет YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET в /settings — сначала ключи приложения")
    return cid, sec


def post(url, data):
    """POST формы → (код ответа, json). Ошибка HTTP — тоже (код, json Google), без исключения."""
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body or b"{}")
        except ValueError:
            return e.code, {"error": f"http_{e.code}", "error_description": body[:200].decode("utf-8", "replace")}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise StudioError(f"нет связи с Google: {e}")


def save_private(path, obj):
    """JSON с правами 600 в папке 700, через временный файл: половины файла не бывает, чужие не читают."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def auth_start(now=time.time):
    """Новый код входа → (код, адрес, до какой секунды действует). Прежний начатый вход заменяется."""
    cid, _ = creds()
    code, d = post(DEVICE_URL, {"client_id": cid, "scope": SCOPE})
    if code != 200 or not d.get("device_code") or not d.get("user_code"):
        raise StudioError(explain(d))
    url = d.get("verification_url") or d.get("verification_uri") or "https://www.google.com/device"
    until = now() + int(d.get("expires_in", 1800))
    save_private(PENDING, {"device_code": d["device_code"], "user_code": d["user_code"], "url": url,
                           "expires_at": until, "interval": max(1, int(d.get("interval", 5)))})
    return d["user_code"], url, until


def auth_finish(wait=60, now=time.time, sleep=time.sleep):
    """Забрать доступ по начатому входу. Ждёт до wait с, пока Алексей подтверждает. Готово — токен в файле."""
    p = load(PENDING)
    if not p:
        raise StudioError("нет начатого входа — сначала auth start")
    cid, sec = creds()
    interval = max(1, int(p.get("interval", 5)))
    deadline = min(now() + wait, p["expires_at"])
    while True:
        if now() >= p["expires_at"]:
            PENDING.unlink(missing_ok=True)
            raise StudioError(WHY["expired_token"])
        code, d = post(TOKEN_URL, {"client_id": cid, "client_secret": sec, "device_code": p["device_code"],
                                   "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        if code == 200 and d.get("access_token"):
            if not d.get("refresh_token"):
                raise StudioError("Google выдал доступ без постоянного ключа (refresh token) — отзови доступ в аккаунте "
                                  "Google и подключи заново")
            t = now()
            tok = {"refresh_token": d["refresh_token"], "access_token": d["access_token"],
                   "expires_at": t + int(d.get("expires_in", 3600)) - 60, "scope": d.get("scope", ""), "issued_at": t}
            # ключ со сроком (приложение в Testing — 7 дней, или доступ на время) — срок; бессрочный — None
            ttl = d.get("refresh_token_expires_in")
            tok["refresh_expires_at"] = t + int(ttl) if ttl else None
            save_private(TOKEN, tok)
            PENDING.unlink(missing_ok=True)
            return d.get("scope", "")
        err = d.get("error")
        if err in ("authorization_pending", "slow_down"):
            if err == "slow_down":
                interval += 5
            if now() + interval > deadline:
                raise StudioError("код ещё не подтверждён: на google.com/device нужно ввести код, выбрать канал и нажать "
                                  "«Разрешить»; начатый вход сохранён — повтори auth finish")
            sleep(interval)
            continue
        if err in ("access_denied", "expired_token", "invalid_grant"):
            PENDING.unlink(missing_ok=True)
        raise StudioError(explain(d))


def access_token(now=time.time):
    """Действующий ключ доступа: из файла или новый по refresh token (обновляется сам, раз в час)."""
    t = load(TOKEN)
    if not t or not t.get("refresh_token"):
        raise StudioError("YouTube не подключён — сначала auth start")
    if t.get("access_token") and t.get("expires_at", 0) > now():
        return t["access_token"]
    cid, sec = creds()
    code, d = post(TOKEN_URL, {"client_id": cid, "client_secret": sec, "refresh_token": t["refresh_token"],
                               "grant_type": "refresh_token"})
    if code != 200 or not d.get("access_token"):
        if d.get("error") == "invalid_grant":
            raise StudioError("доступ отозван или истёк (если приложение в режиме Testing — живёт 7 дней: нужен «Publish "
                              "app» и новый вход) — подключить заново: auth start")
        raise StudioError(explain(d))
    t.update(access_token=d["access_token"], expires_at=now() + int(d.get("expires_in", 3600)) - 60)
    if d.get("refresh_token"):
        t["refresh_token"] = d["refresh_token"]
    save_private(TOKEN, t)
    return t["access_token"]


def api(method, path, params=None, body=None):
    """Запрос к YouTube Data API от имени Алексея → json. Ошибка — StudioError с текстом Google."""
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {access_token()}"}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read() or b"{}")
        except ValueError:
            d = {}
        raise StudioError(f"YouTube API {e.code}: " + explain(d).removeprefix("YouTube API: "))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise StudioError(f"нет связи с YouTube: {e}")


def channels_line():
    """Каналы, к которым есть доступ: название, адрес, id, подписчики, видео."""
    d = api("GET", "channels", {"part": "snippet,statistics", "mine": "true"})
    out = []
    for c in d.get("items", []):
        sn, st = c.get("snippet", {}), c.get("statistics", {})
        out.append(f"«{sn.get('title')}» {sn.get('customUrl', '')} · id {c.get('id')} · подписчиков "
                   f"{st.get('subscriberCount', '?')} · видео {st.get('videoCount', '?')}")
    return out or ["каналов у этого входа нет — выбран не тот аккаунт Google?"]


def cmd_auth(a):
    if a.step == "start":
        code, url, until = auth_start()
        print(f"Код: {code}\nГде ввести: {url}\nДействует до {time.strftime('%H:%M UTC', time.gmtime(until))}")
    else:
        scope = auth_finish(wait=a.wait)
        print("подключено, права: " + (scope or "?"))
        print(life_line(load(TOKEN)))
        print("\n".join(channels_line()))


def cmd_status(_):
    t = load(TOKEN)
    if not t:
        p = load(PENDING)
        print("не подключён" + (f"; начатый вход, код {p['user_code']} до "
                                f"{time.strftime('%H:%M UTC', time.gmtime(p['expires_at']))}" if p else ""))
        return
    print(f"подключён с {time.strftime('%d.%m %H:%M UTC', time.gmtime(t.get('issued_at', 0)))}, права: {t.get('scope', '?')}")
    print(life_line(t))
    print("\n".join(channels_line()))


def life_line(t):
    """Срок доступа: Google присылает refresh_token_expires_in, только если ключ временный (29.11: в Testing он умер
    ровно через 7 дней). Входы до 29.11 срок не записывали."""
    if t.get("refresh_expires_at"):
        return (f"доступ ВРЕМЕННЫЙ — до {time.strftime('%d.%m %H:%M UTC', time.gmtime(t['refresh_expires_at']))}: "
                "приложение в режиме Testing? Google Auth Platform → Audience → «Publish app», потом войти заново")
    if "refresh_expires_at" not in t:
        return "срок доступа не записан (вход до 29.11)"
    return "доступ бессрочный (пока не отозван и пользуется хотя бы раз в 6 месяцев)"


def cmd_revoke(_):
    t = load(TOKEN)
    if t and t.get("refresh_token"):
        code, d = post(REVOKE_URL, {"token": t["refresh_token"]})
        print("Google: доступ отозван" if code == 200 else f"Google не подтвердил отзыв ({explain(d)}) — "
              "можно убрать вручную: аккаунт Google → Безопасность → Сторонние приложения")
    for f in (TOKEN, PENDING):
        f.unlink(missing_ok=True)
    print("на сервере доступа больше нет")


def main(argv=None):
    ap = argparse.ArgumentParser(description="YouTube-канал Алексея через API")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("auth")
    p.add_argument("step", choices=["start", "finish"])
    p.add_argument("--wait", type=int, default=60, help="сколько секунд ждать подтверждения (finish)")
    sp.add_parser("status")
    sp.add_parser("revoke")
    a = ap.parse_args(argv)
    try:
        {"auth": cmd_auth, "status": cmd_status, "revoke": cmd_revoke}[a.cmd](a)
    except StudioError as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
