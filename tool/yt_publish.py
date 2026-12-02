#!/usr/bin/env python3
"""Выкладка выпуска на YouTube от имени Алексея (доступ — тот же вход, что у yt_studio.py).
  python3 -I yt_publish.py show <id|latest>                    что за видео: название, доступ, дата
  python3 -I yt_publish.py meta <id|latest> <publish.json>     название, описание, теги, категория, обложка, плейлист
  python3 -I yt_publish.py publish <id>                        сделать публичным (только по его слову «публикуй»)
  python3 -I yt_publish.py upload <файл> <publish.json>        загрузить файл целиком (резюмируемо, кусками по 8 МБ)
publish.json: {"title", "description", "tags": [...], "category": "22", "thumbnail": "путь к jpg", "playlist": "id"?,
"language": "ru"}. Пути — от папки файла publish.json.

Почему так: пока проект Google не прошёл проверку YouTube (аудит API), видео, залитое через API, YouTube навсегда
запирает приватным — поэтому сейчас файл кладёт он в Studio, а всё остальное делает meta. После аудита — upload.
meta трогает только приватные и «доступ по ссылке» видео: публичное старое видео случайно не перепишется (--force).
"""
import argparse, json, os, sys, time, urllib.error, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yt_studio import API, StudioError, access_token, api  # noqa: E402

UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
CHUNK = 8 * 1024 * 1024


def resolve(vid):
    """id видео или «latest» — самое свежее из загрузок канала."""
    if vid != "latest":
        return vid
    ch = api("GET", "channels", {"part": "contentDetails", "mine": "true"})
    up = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    items = api("GET", "playlistItems", {"part": "contentDetails", "playlistId": up, "maxResults": 1}).get("items", [])
    if not items:
        raise StudioError("на канале нет видео")
    return items[0]["contentDetails"]["videoId"]


def video(vid):
    items = api("GET", "videos", {"part": "snippet,status,processingDetails,contentDetails", "id": vid}).get("items", [])
    if not items:
        raise StudioError(f"видео {vid} не найдено на канале (или нет доступа)")
    return items[0]


def describe(v):
    sn, st = v["snippet"], v["status"]
    pr, cd = v.get("processingDetails") or {}, v.get("contentDetails") or {}
    # обработка YouTube (26.11, его «посмотреть, как ютуб обработает»): статус, длина, есть ли HD
    proc = (f" · обработка: {pr.get('processingStatus', '?')}"
            + (f" ({pr['processingProgress'].get('partsProcessed')}/{pr['processingProgress'].get('partsTotal')})"
               if pr.get("processingProgress") else "")
            + f", загрузка: {st.get('uploadStatus', '?')}, {cd.get('definition', '?').upper()}, {cd.get('duration', '?')}")
    return (f"{v['id']} · «{sn.get('title')}» · доступ: {st.get('privacyStatus')} · загружено "
            f"{sn.get('publishedAt', '?')[:16].replace('T', ' ')} UTC{proc} · https://youtu.be/{v['id']}")


def load_pub(path):
    p = Path(path)
    d = json.loads(p.read_text(encoding="utf-8"))
    for k in ("title", "description"):
        if not d.get(k):
            raise StudioError(f"{path}: нет поля {k}")
    if len(d["title"]) > 100:
        raise StudioError(f"название длиннее 100 знаков ({len(d['title'])}) — YouTube не примет")
    if len(d["description"].encode()) > 5000:
        raise StudioError("описание длиннее 5000 байт — YouTube не примет")
    if d.get("thumbnail"):
        d["thumbnail"] = str((p.parent / d["thumbnail"]).resolve())
        if not Path(d["thumbnail"]).exists():
            raise StudioError(f"нет файла обложки {d['thumbnail']}")
    return d


def snippet(d, old=None):
    sn = {"title": d["title"], "description": d["description"], "categoryId": str(d.get("category", "22")),
          "tags": d.get("tags", []), "defaultLanguage": d.get("language", "ru"),
          "defaultAudioLanguage": d.get("language", "ru")}
    if old:  # поля, которые update иначе сотрёт
        for k in ("defaultLanguage", "defaultAudioLanguage"):
            sn.setdefault(k, old.get(k))
    return sn


def raw(method, url, data, ctype, extra=None):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {access_token()}", "Content-Type": ctype,
                                          **(extra or {})})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def set_thumbnail(vid, path):
    code, _, body = raw("POST", f"{UPLOAD}/thumbnails/set?videoId={vid}", Path(path).read_bytes(), "image/jpeg")
    if code != 200:
        raise StudioError(f"обложка не встала ({code}): {body[:300].decode('utf-8', 'replace')} — для своих обложек "
                          "канал должен быть подтверждён по телефону (Studio → Настройки → Канал → Доступность функций)")


def cmd_show(a):
    print(describe(video(resolve(a.video))))


def cmd_meta(a):
    d = load_pub(a.pub)
    v = video(resolve(a.video))
    if v["status"].get("privacyStatus") == "public" and not a.force:
        raise StudioError(f"это публичное видео — не трогаю без --force: {describe(v)}")
    api("PUT", "videos", {"part": "snippet"}, {"id": v["id"], "snippet": snippet(d, v["snippet"])})
    print("название, описание, теги, категория — готово")
    if d.get("thumbnail"):
        set_thumbnail(v["id"], d["thumbnail"])
        print("обложка — готово")
    if d.get("playlist"):
        api("POST", "playlistItems", {"part": "snippet"},
            {"snippet": {"playlistId": d["playlist"], "resourceId": {"kind": "youtube#video", "videoId": v["id"]}}})
        print("плейлист — готово")
    print(describe(video(v["id"])))


def cmd_publish(a):
    v = video(a.video)
    st = {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
          "embeddable": v["status"].get("embeddable", True), "license": v["status"].get("license", "youtube"),
          "publicStatsViewable": v["status"].get("publicStatsViewable", True)}
    api("PUT", "videos", {"part": "status"}, {"id": v["id"], "status": st})
    print("опубликовано: " + describe(video(v["id"])))


def cmd_upload(a):
    d = load_pub(a.pub)
    f = Path(a.file)
    size = f.stat().st_size
    body = json.dumps({"snippet": snippet(d), "status": {"privacyStatus": a.privacy, "selfDeclaredMadeForKids": False}},
                      ensure_ascii=False).encode()
    code, h, resp = raw("POST", f"{UPLOAD}/videos?uploadType=resumable&part=snippet,status", body,
                        "application/json; charset=utf-8",
                        {"X-Upload-Content-Type": "video/*", "X-Upload-Content-Length": str(size)})
    loc = h.get("Location") or h.get("location")
    if code != 200 or not loc:
        raise StudioError(f"YouTube не начал загрузку ({code}): {resp[:300].decode('utf-8', 'replace')}")
    sent, tries = 0, 0
    with f.open("rb") as fh:
        while True:
            fh.seek(sent)
            chunk = fh.read(CHUNK)
            end = sent + len(chunk) - 1
            code, h, resp = raw("PUT", loc, chunk, "video/*", {"Content-Range": f"bytes {sent}-{end}/{size}"})
            if code in (200, 201):
                vid = json.loads(resp)["id"]
                print(f"загружено: https://youtu.be/{vid} (доступ {a.privacy})")
                break
            if code == 308:  # кусок принят — где продолжать, YouTube говорит в Range
                rng = h.get("Range") or h.get("range")
                sent = int(rng.split("-")[1]) + 1 if rng else 0
                tries = 0
                print(f"  {sent * 100 // size}%", flush=True)
                continue
            if code in (500, 502, 503, 504) and tries < 5:
                tries += 1
                time.sleep(2 ** tries)
                st_code, st_h, _ = raw("PUT", loc, b"", "video/*", {"Content-Range": f"bytes */{size}"})
                rng = st_h.get("Range") or st_h.get("range")
                sent = int(rng.split("-")[1]) + 1 if st_code == 308 and rng else sent
                continue
            raise StudioError(f"загрузка оборвалась ({code}): {resp[:300].decode('utf-8', 'replace')}")
    if d.get("thumbnail"):
        set_thumbnail(vid, d["thumbnail"])
        print("обложка — готово")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("show"); p.add_argument("video")
    p = sp.add_parser("meta"); p.add_argument("video"); p.add_argument("pub"); p.add_argument("--force", action="store_true")
    p = sp.add_parser("publish"); p.add_argument("video")
    p = sp.add_parser("upload"); p.add_argument("file"); p.add_argument("pub")
    p.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])
    a = ap.parse_args(argv)
    try:
        {"show": cmd_show, "meta": cmd_meta, "publish": cmd_publish, "upload": cmd_upload}[a.cmd](a)
    except StudioError as e:
        sys.exit(f"не вышло: {e}")


if __name__ == "__main__":
    main()
