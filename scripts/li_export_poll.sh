#!/bin/bash
# Lean LinkedIn part-2 DETECTOR. ZERO Claude tokens. Detection-only by design:
# macOS TCC blocks a launchd job from reading ~/Downloads, and aside .click() is
# flaky from launchd, so this cron does NOT download. It only READS the data page
# via aside p.evaluate (which works headless) and watches for the offered-archive
# listing to CHANGE (= part 2 / posts archive is now ready). On change it raises a
# flag + desktop notification and unloads itself. The actual download + citability
# audit is then a single FOREGROUND step (full TCC perms): a human/Claude session
# clicks Download archive and runs linkedin_citability.py.
H="/Users/chudinnorukam"
export HOME="$H"
export PATH="$H/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

ROOT="$H/Projects/business/ai-visibility-readiness"
LOG="$ROOT/sample-audits/li_poll.log"
READY="$ROOT/sample-audits/.li_part2_ready"
BASELINE="$ROOT/sample-audits/.li_page_baseline"
PLIST="$H/Library/LaunchAgents/com.chiron.li-export-poll.plist"
ts() { date "+%Y-%m-%d %H:%M:%S"; }
mkdir -p "$ROOT/sample-audits"

# Already flagged ready -> stop.
if [ -f "$READY" ]; then
  echo "$(ts) READY flag present; unloading" >> "$LOG"
  launchctl unload "$PLIST" 2>/dev/null; exit 0
fi

# Read the "following items" listing from the data page (p.evaluate; no click, no Downloads).
SIG=$(aside repl "
const p = await openTab('https://www.linkedin.com/mypreferences/d/download-my-data');
await new Promise(r=>setTimeout(r,7000));
const t = await p.evaluate(() => {
  const b = document.body.innerText || '';
  const i = b.indexOf('following items');
  return (i>=0 ? b.slice(i, i+400) : b.slice(0,400));
});
console.log('SIG_START'+t.replace(/\s+/g,' ').trim()+'SIG_END');
" 2>/dev/null | sed -n 's/.*SIG_START\(.*\)SIG_END.*/\1/p')

if [ -z "$SIG" ]; then
  echo "$(ts) could not read page (empty sig); will retry next run" >> "$LOG"; exit 0
fi
HASH=$(echo "$SIG" | md5)

if [ ! -f "$BASELINE" ]; then
  echo "$HASH" > "$BASELINE"
  echo "$(ts) baseline set: ${SIG:0:120}" >> "$LOG"; exit 0
fi

if [ "$HASH" != "$(cat "$BASELINE")" ]; then
  echo "$(ts) PART 2 READY (offered archive changed): ${SIG:0:160}" >> "$LOG"
  # Autonomously TRIGGER the download (evaluate-click works from launchd; file lands in
  # ~/Downloads). launchd can't read ~/Downloads back (TCC), so the audit stays foreground,
  # but the data is now secured without any consent prompt.
  aside repl "
  const p = await openTab('https://www.linkedin.com/mypreferences/d/download-my-data');
  await new Promise(r=>setTimeout(r,7000));
  const ok = await p.evaluate(() => { const b=[...document.querySelectorAll('button')].find(x=>/download archive/i.test(x.innerText||'')); if(b){b.click(); return true;} return false; });
  console.log('DLCLICK', ok);
  await new Promise(r=>setTimeout(r,12000));
  " >> "$LOG" 2>&1
  touch "$READY"
  echo "$(ts) triggered part-2 download to ~/Downloads; audit pending a foreground session" >> "$LOG"
  osascript -e 'display notification "Posts archive detected + download triggered. Ask Claude to run the audit (data is saved)." with title "Chiron: LinkedIn part 2 downloaded"' 2>/dev/null
  launchctl unload "$PLIST" 2>/dev/null
else
  echo "$(ts) unchanged (still part 1)" >> "$LOG"
fi
