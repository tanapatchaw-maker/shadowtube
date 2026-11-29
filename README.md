# ShadowTube

ฝึกฟัง-พูดภาษาอังกฤษจากคลิป YouTube: ซับอังกฤษ + แปลไทย, แตะคำดูความหมาย, พูดตามพร้อมให้คะแนน, เก็บคำศัพท์

- `index.html` — ตัวแอป (GitHub Pages) แปลไทยในเครื่อง ไม่ต้องมี server
- `.github/workflows/fetch.yml` + `scripts/fetch_transcript.py` — GitHub Actions ดึงซับ + แปลไทย แล้วเก็บไว้ที่ `data/<video-id>.json`

## ตั้งค่า (ทำบนมือถือได้)
1. Settings → Pages → Branch: `main` / `(root)` → Save → แอปอยู่ที่ `https://<user>.github.io/shadowtube/`
2. สร้าง Fine-grained token: Repository access = เฉพาะ `shadowtube` · Permissions: **Actions** = Read and write, **Contents** = Read-only
3. YouTube บล็อกเซิร์ฟเวอร์ของ GitHub จึงดึงซับผ่าน Supadata (ฟรี 100 คลิป/เดือน): สมัครที่ dash.supadata.ai → คัดลอก API key → repo Settings → Secrets and variables → Actions → New repository secret ชื่อ `SUPADATA_API_KEY`
4. เปิดแอป → "ตั้งค่าดึงซับอัตโนมัติ" → วาง token → บันทึก + ทดสอบ
5. บน iPhone เปิดใน **Safari** (ฟังก์ชันพูดตามต้องเปิด Siri & Dictation)

ไม่ใช้ token ก็ได้: Actions → Fetch transcript → Run workflow → วางลิงก์ แล้วเปิดคลิปในแอป
ถ้าคลิปไม่มีซับ หรือ YouTube บล็อก ให้ใช้ "วางซับเอง" ในแอป
