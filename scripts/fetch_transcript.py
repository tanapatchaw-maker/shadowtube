"""ShadowTube: ดึงซับอังกฤษจาก YouTube + แปลไทย แล้วบันทึกเป็น data/<id>.json
รันโดย GitHub Actions (.github/workflows/fetch.yml)
    python scripts/fetch_transcript.py <youtube-url-or-id> [request-id]
"""
import base64
import gzip
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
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
def via_supadata(vid):
    """Supadata API (ฟรี 100 ครั้ง/เดือน) — ใช้แทนการดึงตรง เพราะ YouTube บล็อกเซิร์ฟเวอร์ของ GitHub"""
    key = os.environ.get("SUPADATA_API_KEY", "").strip()
    if not key:
        raise RuntimeError("ยังไม่ได้ตั้ง secret SUPADATA_API_KEY")
    hdr = {"x-api-key": key, "User-Agent": UA}
    q = urllib.parse.urlencode({"url": f"https://www.youtube.com/watch?v={vid}", "lang": "en", "mode": "native"})
    try:
        with urllib.request.urlopen(urllib.request.Request("https://api.supadata.ai/v1/transcript?" + q, headers=hdr), timeout=180) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} {e.read()[:200].decode('utf-8', 'ignore')}")
    if status == 206:
        raise RuntimeError("NOSUB คลิปนี้ไม่มีซับ")
    body = json.loads(raw or b"{}")
    if status == 202 and body.get("jobId"):
        t0 = time.time()
        while time.time() - t0 < 300:
            time.sleep(2)
            req = urllib.request.Request(f"https://api.supadata.ai/v1/transcript/{body['jobId']}", headers=hdr)
            with urllib.request.urlopen(req, timeout=60) as r:
                j = json.load(r)
            if j.get("status") == "completed":
                body = j
                break
            if j.get("status") == "failed":
                raise RuntimeError(f"job failed: {j.get('error')}")
    content = body.get("content") or []
    if not isinstance(content, list) or not content:
        raise RuntimeError("NOSUB ไม่ได้ข้อความซับกลับมา")
    if body.get("lang") and not str(body["lang"]).startswith("en"):
        raise RuntimeError(f"NOSUB ไม่มีซับอังกฤษ (มี: {body.get('availableLangs')})")
    segs = [{"start": c.get("offset", 0) / 1000, "dur": (c.get("duration") or 2000) / 1000,
             "text": html.unescape(c.get("text", ""))} for c in content]
    return segs, None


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


def translate(lines, maxlen=2500):
    """แปลทีละก้อน (คั่นบรรทัดด้วย \n) — ถ้าจำนวนบรรทัดไม่ตรง แปลทีละบรรทัดเฉพาะก้อนนั้น"""
    out = [""] * len(lines)
    i = 0
    while i < len(lines):
        j, n = i, 0
        while j < len(lines) and (j == i or n + len(lines[j]) + 1 < maxlen):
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
                time.sleep(0.2)
        out[i:j] = [x.strip() for x in res]
        i = j
        time.sleep(0.3)
    return out


OUT = Path("/tmp/out")


def write_out(obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def from_payload(p):
    """payload จากแอป: 'gz:<base64 gzip JSON>' หรือ 'js:<base64 JSON>' = {title, lines:[{s,e,en}], words:[...]}"""
    kind, b = p.split(":", 1)
    raw = base64.b64decode(b)
    if kind == "gz":
        raw = gzip.decompress(raw)
    d = json.loads(raw.decode("utf-8"))
    lines = [{"s": l.get("s"), "e": l.get("e"), "en": str(l.get("en", "")), "th": ""} for l in d.get("lines", [])]
    words = [str(w) for w in d.get("words", []) if isinstance(w, str) and w.strip()][:3000]
    return str(d.get("title") or ""), lines, words


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--apply":
        return apply()
    raw = sys.argv[1] if len(sys.argv) > 1 else ""
    req = sys.argv[2] if len(sys.argv) > 2 else ""
    vid = video_id(raw)
    if not vid:
        sys.exit(f"ลิงก์ไม่ถูกต้อง: {raw}")
    base = {"id": vid, "req": req, "at": int(time.time())}

    payload = os.environ.get("PAYLOAD", "").strip()
    if payload:                                   # แอปส่งซับมาให้แล้ว → แค่แปลไทย (+ คำศัพท์)
        title, lines, words = from_payload(payload)
        if not lines and words:                   # ขอแค่คำแปลคำศัพท์ (คลิปที่แปลประโยคไว้แล้ว)
            wt = translate(words, maxlen=600)
            write_out({**base, "ok": True, "words_only": True, "words": {w: t for w, t in zip(words, wt) if t}})
            print(f"OK {vid}: words only")
            return
        th = translate([l["en"] for l in lines])
        if not any(th):
            write_out({**base, "ok": False, "error": "แปลไทยไม่สำเร็จ ลองใหม่อีกครั้ง"})
            print("TRANSLATE FAILED")
            return
        for l, t in zip(lines, th):
            l["th"] = t
        wd = {}
        if words:
            wt = translate(words, maxlen=600)
            wd = {w: t for w, t in zip(words, wt) if t}
        write_out({**base, "ok": True, "title": title or title_of(vid), "auto": False, "lines": lines, "words": wd})
        print(f"OK {vid}: {len(lines)} lines, {len(wd)} words")
        return

    segs, auto, errors = None, False, []
    for fn in (via_supadata, via_transcript_api, via_ytdlp):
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
        if any("NOSUB" in e for e in errors):
            why = "คลิปนี้ไม่มีซับภาษาอังกฤษ — ใช้ 'วางซับเอง' แทน"
        elif not os.environ.get("SUPADATA_API_KEY", "").strip():
            why = "YouTube บล็อกเซิร์ฟเวอร์ของ GitHub — ใส่ Supadata key ในแอป หรือใช้ 'วางซับเอง'"
        else:
            why = "ดึงซับไม่ได้: " + errors[0][:160]
        write_out({**base, "ok": False, "error": why, "detail": errors})
        print("FAILED", errors)
        return

    lines = merge(segs)
    th = translate([l["en"] for l in lines])
    for l, t in zip(lines, th):
        l["th"] = t
    write_out({**base, "ok": True, "title": title_of(vid), "auto": bool(auto), "lines": lines})
    print(f"OK {vid}: {len(lines)} lines")


def apply():
    """คัดลอกผลจาก /tmp/out ลง data/ (รันซ้ำได้หลังดึงโค้ดล่าสุด — ไม่ชนกับงานอื่น)"""
    new = json.loads((OUT / "result.json").read_text(encoding="utf-8"))
    vid = new["id"]
    DATA.mkdir(exist_ok=True)
    dest = DATA / f"{vid}.json"
    try:
        old = json.loads(dest.read_text(encoding="utf-8"))
    except Exception:
        old = None
    if new.get("words_only"):
        if not old:
            return
        new = {**old, "words": {**(old.get("words") or {}), **new.get("words", {})}, "req": new.get("req"), "at": new.get("at")}
    elif not new.get("ok") and old and old.get("ok"):
        # อย่าเอาความล้มเหลวไปทับข้อมูลดีที่มีอยู่ — แค่อัปเดต req ให้แอปรู้ว่างานนี้จบแล้ว
        new = {**old, "req": new.get("req"), "at": new.get("at")}
    dest.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
    if not new.get("ok"):
        return
    idx_path = DATA / "index.json"
    try:
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
    except Exception:
        idx = []
    idx = [x for x in idx if x.get("id") != vid]
    idx.insert(0, {"id": vid, "title": new.get("title", ""), "n": len(new.get("lines", [])), "at": new.get("at")})
    idx_path.write_text(json.dumps(idx[:300], ensure_ascii=False, indent=0), encoding="utf-8")


if __name__ == "__main__":
    main()
