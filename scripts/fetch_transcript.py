"""ShadowTube: ดึงซับอังกฤษจาก YouTube + แปลไทย แล้วบันทึกเป็น data/<id>.json
รันโดย GitHub Actions (.github/workflows/fetch.yml)
    python scripts/fetch_transcript.py <youtube-url-or-id> [request-id]
"""
import json
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

DATA = Path("data")
LANGS = ["en", "en-US", "en-GB", "en-CA", "en-AU"]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def video_id(s: str):
    s = (s or "").strip()
    if re.fullmatch(r"[\w-]{11}", s):
        return s
    m = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/|/live/|/v/)([\w-]{11})", s)
    return m.group(1) if m else None


# ---------- transcript sources ----------
def via_transcript_api(vid):
    from youtube_transcript_api import YouTubeTranscriptApi

    tl = YouTubeTranscriptApi().list(vid)
    auto = False
    try:
        t = tl.find_manually_created_transcript(LANGS)
    except Exception:
        t = tl.find_generated_transcript(LANGS)
        auto = True
    segs = [{"start": s.start, "dur": s.duration, "text": s.text} for s in t.fetch()]
    return segs, auto


def via_ytdlp(vid):
    out = Path("/tmp/subs")
    out.mkdir(exist_ok=True)
    cmd = ["yt-dlp", "--skip-download", "--write-subs", "--write-auto-subs",
           "--sub-langs", "en.*,en", "--sub-format", "json3",
           "-o", str(out / "%(id)s.%(ext)s"), f"https://www.youtube.com/watch?v={vid}"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    files = sorted(out.glob(f"{vid}*.json3"), key=lambda p: (".en.json3" not in p.name, p.name))
    if not files:
        raise RuntimeError("yt-dlp: " + (r.stderr.strip().splitlines() or ["no subtitles"])[-1])
    ev = json.loads(files[0].read_text(encoding="utf-8")).get("events", [])
    segs = []
    for e in ev:
        txt = "".join(s.get("utf8", "") for s in e.get("segs", []) or []).replace("\n", " ").strip()
        if txt:
            segs.append({"start": e.get("tStartMs", 0) / 1000, "dur": e.get("dDurationMs", 2000) / 1000, "text": txt})
    return segs, None


# ---------- helpers ----------
def title_of(vid):
    try:
        url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}")
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20) as r:
            return json.load(r).get("title", "")
    except Exception:
        return ""


def merge(segs):
    """รวมท่อนซับสั้น ๆ ให้เป็นประโยค (ตรรกะเดียวกับในแอป)"""
    out, c = [], None
    for g in segs:
        t = re.sub(r"\s+", " ", g.get("text") or "").strip()
        if not t:
            continue
        st = float(g["start"])
        en = st + float(g.get("dur") or 2)
        if c and (len(c["en"]) + len(t) > 120 or en - c["s"] > 10):
            out.append(c)
            c = None
        if not c:
            c = {"s": st, "e": en, "en": t}
        else:
            c["en"] += " " + t
            c["e"] = max(c["e"], en)
        if re.search(r"[.?!…][\"'”’)\]]*$", c["en"]) or len(c["en"]) > 110 or c["e"] - c["s"] > 9:
            out.append(c)
            c = None
    if c:
        out.append(c)
    for i in range(len(out) - 1):
        nx = out[i + 1]["s"]
        if nx > out[i]["s"]:
            out[i]["e"] = min(out[i]["e"], nx)
    return [{"s": round(l["s"], 2), "e": round(l["e"], 2), "en": l["en"], "th": ""} for l in out]


def gtx(text):
    q = urllib.parse.urlencode({"client": "gtx", "sl": "en", "tl": "th", "dt": "t", "q": text})
    req = urllib.request.Request("https://translate.googleapis.com/translate_a/single?" + q, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        j = json.load(r)
    return "".join(seg[0] or "" for seg in j[0] or [])


def translate(lines):
    out = [""] * len(lines)
    i = 0
    while i < len(lines):
        j, n = i, 0
        while j < len(lines) and (j == i or n + len(lines[j]) + 1 < 2500):
            n += len(lines[j]) + 1
            j += 1
        chunk = lines[i:j]
        res = None
        try:
            parts = gtx("\n".join(chunk)).split("\n")
            if len(parts) == len(chunk):
                res = parts
        except Exception as e:
            print("batch translate failed:", e)
        if res is None:
            res = []
            for t in chunk:
                try:
                    res.append(gtx(t))
                except Exception:
                    res.append("")
                time.sleep(0.3)
        out[i:j] = [x.strip() for x in res]
        i = j
        time.sleep(0.5)
    return out


def main():
    raw = sys.argv[1] if len(sys.argv) > 1 else ""
    req = sys.argv[2] if len(sys.argv) > 2 else ""
    vid = video_id(raw)
    if not vid:
        sys.exit(f"ลิงก์ไม่ถูกต้อง: {raw}")
    DATA.mkdir(exist_ok=True)
    dest = DATA / f"{vid}.json"

    segs, auto, errors = None, False, []
    for fn in (via_transcript_api, via_ytdlp):
        try:
            segs, a = fn(vid)
            if segs:
                auto = a if a is not None else auto
                print(f"{fn.__name__}: {len(segs)} segments")
                break
        except Exception as e:
            msg = f"{fn.__name__}: {type(e).__name__}: {str(e).strip().splitlines()[0] if str(e).strip() else ''}"
            print(msg)
            errors.append(msg[:300])

    if not segs:
        dest.write_text(json.dumps({"ok": False, "id": vid, "req": req, "at": int(time.time()),
                                    "error": "ดึงซับไม่ได้ (คลิปไม่มีซับ หรือ YouTube บล็อก) — ใช้ 'วางซับเอง' แทน",
                                    "detail": errors}, ensure_ascii=False), encoding="utf-8")
        print("FAILED", errors)
        return

    lines = merge(segs)
    th = translate([l["en"] for l in lines])
    for l, t in zip(lines, th):
        l["th"] = t
    title = title_of(vid)
    dest.write_text(json.dumps({"ok": True, "id": vid, "req": req, "at": int(time.time()), "title": title,
                                "auto": bool(auto), "lines": lines}, ensure_ascii=False), encoding="utf-8")

    idx_path = DATA / "index.json"
    try:
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
    except Exception:
        idx = []
    idx = [x for x in idx if x.get("id") != vid]
    idx.insert(0, {"id": vid, "title": title, "n": len(lines), "at": int(time.time())})
    idx_path.write_text(json.dumps(idx[:300], ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"OK {vid}: {len(lines)} lines, title={title!r}")


if __name__ == "__main__":
    main()
