"""Validate SRT timing against audio energy - no player involved."""
import sys, re, numpy as np
from faster_whisper.audio import decode_audio

SR = 16000
srt_path, audio_path = sys.argv[1], sys.argv[2]

def parse(p):
    txt = open(p, encoding="utf-8").read()
    out = []
    for m in re.finditer(r"(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})", txt):
        g = [int(x) for x in m.groups()]
        out.append((g[0]*3600+g[1]*60+g[2]+g[3]/1000, g[4]*3600+g[5]*60+g[6]+g[7]/1000))
    return out

segs = parse(srt_path)
audio = decode_audio(audio_path, sampling_rate=SR)
dur = len(audio) / SR

# 20ms RMS frames
hop = int(SR * 0.02)
n = len(audio) // hop
rms = np.array([np.sqrt(np.mean(audio[i*hop:(i+1)*hop]**2) + 1e-12) for i in range(n)])
db = 20 * np.log10(rms + 1e-12)

inside = np.zeros(n, dtype=bool)
for s, e in segs:
    inside[int(s/0.02):min(int(e/0.02), n)] = True

# frames clearly containing sound, relative to the file's own noise floor
floor = np.percentile(db, 20)
speechy = db > (floor + 8)

print(f"audio {dur:.1f}s | srt segments {len(segs)} | last cue ends {segs[-1][1]:.1f}s")
print(f"  SRT covers                 {100*inside.mean():.1f}% of timeline")
print(f"  mean dB inside cues        {db[inside].mean():.1f}")
print(f"  mean dB outside cues       {db[~inside].mean():.1f}")
print(f"  -> contrast                {db[inside].mean()-db[~inside].mean():+.1f} dB  (want strongly positive)")
print(f"  loud frames captured       {100*speechy[inside].sum()/max(speechy.sum(),1):.1f}%  (recall)")
print(f"  cue frames that are loud   {100*speechy[inside].mean():.1f}%  (precision)")

# leading-edge offset: does energy rise at the cue start, or before/after it?
offs = []
for s, e in segs:
    i = int(s/0.02)
    if i < 25 or i+25 >= n: continue
    w = db[i-25:i+25]                      # +/-500ms around cue start
    offs.append((np.argmax(np.diff(w)) - 24) * 0.02)   # where the sharpest rise sits
if offs:
    offs = np.array(offs)
    print(f"  median onset offset        {np.median(offs)*1000:+.0f} ms  (cue start vs energy rise)")
    print(f"  IQR of offset              {np.percentile(offs,25)*1000:+.0f} .. {np.percentile(offs,75)*1000:+.0f} ms")
