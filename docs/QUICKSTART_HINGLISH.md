# Quickstart — Hinglish (10 steps)

1. Install karo: `pip install daddykaido` ya `pip install "daddykaido[studio]"` studio ke liye.
2. Setup: `daddykaido setup` — workspace aur FFmpeg check hoga.
3. Doctor: `daddykaido doctor` — readiness 80+ hona chahiye.
4. Studio kholo: `daddykaido studio --open` — Providers Hub pe LLM key daalo.
5. Voiceover ready rakho: `voice.mp3` (15–60 sec pehle test karo).
6. Script optional: `script.txt` me transcript likho agar chaho.
7. Make chalao: `daddykaido make voice.mp3 --script script.txt --format short --quality balanced`
8. Pack dekho: `outputs/<project>/final.mp4` aur `release_report.md`.
9. Fix: `daddykaido qa inspect` ya studio pe shot swap/lock.
10. Publish: `daddykaido publish pack <project.json>` — title/description/thumbnail auto banega.

Zero telemetry — sirf aapke LLM aur asset source pe call jaata hai. Maza karo!
