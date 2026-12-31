"""queue/<id>/item.json 중 때가 된 글 한 편만 인스타에 올리고 댓글 3개를 단다 (GitHub Actions에서 돈다).
item.json: {"due": "2026-12-24 09:00" (한국 시각), "caption": "...", "mark": "중복 확인용 캡션 일부",
            "video": "reel.mp4", "comments": ["..", ".."], "label": ".."}
- 늦어도 그날 밤 10시 전이면 올림(12/26: GitHub 예약이 하루 몇 번만 돌아 대부분 빠졌음). 날이 지났거나 밤 10시 넘으면 쉼. 한 번에 한 편만.
- 실패해도 다시 하지 않음(done.json에 실패를 적어 두면 다음 실행이 건너뜀).
"""
import json, os, sys, time, datetime, urllib.request, urllib.parse, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
Q, LOG = ROOT / "queue", ROOT / "log.tsv"
KST = datetime.timezone(datetime.timedelta(hours=9))
now = datetime.datetime.now(KST)
tok, ig = os.environ.get("IG_TOKEN", ""), os.environ.get("IG_USER_ID", "")
API = "https://graph.facebook.com/v23.0"


def say(*a): print(*a, flush=True)


def log(item, status, url=""):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{now:%Y-%m-%d %H:%M}\t{item}\t{status}\t{url}\n")


def done(d, status, url=""):
    (d / "done.json").write_text(json.dumps({"at": f"{now:%Y-%m-%d %H:%M}", "status": status, "url": url},
                                            ensure_ascii=False), encoding="utf-8")
    log(d.name, status, url)


items = []
for d in sorted(p for p in Q.iterdir() if p.is_dir()):
    f = d / "item.json"
    if not f.exists() or (d / "done.json").exists():
        continue
    it = json.loads(f.read_text(encoding="utf-8"))
    due = datetime.datetime.strptime(it["due"], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    if due <= now:
        items.append((due, d, it))
if not items:
    say("쉼: 때가 된 글 없음"); sys.exit(0)
items.sort(key=lambda x: x[0])
# 너무 늦은 것은 모두 쉼 처리, 남은 것 중 가장 이른 한 편만 올린다
live = []
for due, d, it in items:
    if due.date() != now.date():
        done(d, "늦어서 쉼"); say("쉼: 날이 지남", d.name)
    elif now.hour >= 22:
        say("기다림: 밤 10시 넘음, 내일은 쉼 처리", d.name)
    else:
        live.append((due, d, it))
if not live:
    sys.exit(0)
if not tok or not ig:
    say("멈춤: 비밀값(IG_TOKEN, IG_USER_ID) 없음"); sys.exit(1)
due, d, it = live[0]


def call(method, path, params=None):
    p = dict(params or {}); p["access_token"] = tok
    data = urllib.parse.urlencode(p).encode()
    req = (urllib.request.Request(f"{API}/{path}?{data.decode()}") if method == "GET"
           else urllib.request.Request(f"{API}/{path}", data=data, method="POST"))
    try:
        return json.loads(urllib.request.urlopen(req, timeout=120).read())
    except urllib.error.HTTPError as e:
        msg = e.read().decode()[:300].replace(tok, "<tok>").replace(ig, "<ig>")
        say("ERR", e.code, msg); raise RuntimeError(f"API {e.code}")
    except Exception as e:
        say("ERR", type(e).__name__); raise RuntimeError(type(e).__name__)


def upload(vid, params):
    """영상 올리기. 거절되면 이유를 남기고 새로 한 번 더 해 본다. 그래도 안 되면 RuntimeError → 실패로 적혀 뒤 글을 막지 않는다."""
    for t in range(2):
        r = call("POST", f"{ig}/media", params)
        req = urllib.request.Request(r["uri"], data=vid.read_bytes(), method="POST",
                                     headers={"Authorization": f"OAuth {tok}", "offset": "0",
                                              "file_size": str(vid.stat().st_size)})
        try:
            say("upload", urllib.request.urlopen(req, timeout=300).read().decode()[:80])
            return r["id"]
        except urllib.error.HTTPError as e:
            say("upload ERR", e.code, e.read().decode(errors="replace")[:400].replace(tok, "<tok>").replace(ig, "<ig>"))
        except Exception as e:
            say("upload ERR", type(e).__name__)
        time.sleep(20)
    # 2026-12-31: 직접 보내기가 전에 성공한 영상까지 거절될 때가 있어, 이 저장소의 공개 주소로 가져가게 한다
    if os.environ.get("GITHUB_REPOSITORY") and os.environ.get("GITHUB_SHA"):
        q = {k: v for k, v in params.items() if k != "upload_type"}
        q["video_url"] = f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/{os.environ['GITHUB_SHA']}/queue/{vid.parent.name}/{vid.name}"
        say("직접 보내기 거절 → 주소로 올리기")
        return call("POST", f"{ig}/media", q)["id"]
    raise RuntimeError("영상 올리기 거절")


if it.get("kind") == "story":  # 대표님 12/25 「필사 카드는 스토리로」 — 캡션·댓글 없음, 중복 확인은 done.json으로
    try:
        vid = d / it.get("video", "reel.mp4")
        cid = upload(vid, {"media_type": "STORIES", "upload_type": "resumable"})
        for i in range(50):
            s = call("GET", cid, {"fields": "status_code,status"})
            if s.get("status_code") == "FINISHED":
                break
            if s.get("status_code") == "ERROR":
                raise RuntimeError("처리 ERROR")
            time.sleep(6)
        else:
            raise RuntimeError("처리 시간 초과")
        mid = call("POST", f"{ig}/media_publish", {"creation_id": cid})["id"]
    except RuntimeError as e:
        done(d, f"스토리 실패 {e}"); sys.exit(1)
    done(d, "스토리 게시됨", mid); say("스토리 게시", mid); sys.exit(0)

try:
    cap = it["caption"]
    mark = it.get("mark") or cap[:40]
    recent = call("GET", f"{ig}/media", {"fields": "caption,permalink", "limit": 25}).get("data", [])
    dup = [x for x in recent if mark in (x.get("caption") or "")]
    if dup:
        done(d, "건너뜀(이미 올라감)", dup[0]["permalink"]); say("중복:", dup[0]["permalink"]); sys.exit(0)
    if it.get("kind") == "carousel":  # 넘겨 보는 카드(대표님 12/28 「고전 30편은 인스타 피드로 옮겨줘」). 그림은 이 저장소의 공개 주소
        base = f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/{os.environ['GITHUB_SHA']}/queue/{d.name}"
        kids = [call("POST", f"{ig}/media", {"image_url": f"{base}/{x}", "is_carousel_item": "true"})["id"] for x in it["images"]]
        for k in kids:  # 그림마다 준비가 끝나야 묶을 수 있다
            for i in range(20):
                s = call("GET", k, {"fields": "status_code"}).get("status_code")
                if s == "FINISHED": break
                if s == "ERROR": raise RuntimeError("카드 처리 ERROR")
                time.sleep(3)
            else: raise RuntimeError("카드 처리 시간 초과")
        cid = call("POST", f"{ig}/media", {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": cap})["id"]
    else:
        vid = d / it.get("video", "reel.mp4")
        cid = upload(vid, {"media_type": "REELS", "upload_type": "resumable", "caption": cap, "share_to_feed": "true"})
    for i in range(50):
        s = call("GET", cid, {"fields": "status_code,status"})
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") == "ERROR":
            raise RuntimeError("처리 ERROR")
        time.sleep(6)
    else:
        raise RuntimeError("처리 시간 초과")
    mid = call("POST", f"{ig}/media_publish", {"creation_id": cid})["id"]
except RuntimeError as e:
    done(d, f"실패 {e}"); sys.exit(1)

info = {}
try:
    info = call("GET", mid, {"fields": "permalink,caption"})
except RuntimeError:
    pass
url = info.get("permalink", "")
ok = mark in (info.get("caption") or "")
cms = [c for c in it.get("comments", []) if c.strip()][:3]
n = 0
for msg in cms:
    time.sleep(180)
    try:
        call("POST", f"{mid}/comments", {"message": msg}); n += 1
    except RuntimeError:
        break
done(d, ("게시됨" if ok else "게시됨(확인 필요)") + f" 댓글 {n}/{len(cms)}", url)
say("인스타 게시", url, "댓글", n)
