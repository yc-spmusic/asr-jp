"""Find audible stretches with no subtitle cue, around a given time."""
import sys, re, numpy as np
from faster_whisper.audio import decode_audio
SR=16000
srt_p, audio_p = sys.argv[1], sys.argv[2]
center = float(sys.argv[3]) if len(sys.argv)>3 else None
span   = float(sys.argv[4]) if len(sys.argv)>4 else 90.0

def parse(p):
    t=open(p,encoding="utf-8-sig").read(); o=[]
    for m in re.finditer(r"(\d\d):(\d\d):(\d\d),(\d\d\d) --> (\d\d):(\d\d):(\d\d),(\d\d\d)",t):
        g=[int(x) for x in m.groups()]
        o.append((g[0]*3600+g[1]*60+g[2]+g[3]/1000, g[4]*3600+g[5]*60+g[6]+g[7]/1000))
    return o

segs=parse(srt_p); audio=decode_audio(audio_p,sampling_rate=SR); dur=len(audio)/SR
hop=int(SR*0.02); n=len(audio)//hop
rms=np.sqrt(np.maximum(np.mean(audio[:n*hop].reshape(n,hop).astype(np.float64)**2,axis=1),1e-24))
db=20*np.log10(rms); floor=np.percentile(db,20); loud=db>(floor+6)
covered=np.zeros(n,bool)
for s,e in segs: covered[int(s/0.02):min(int(e/0.02),n)]=True
missed = loud & ~covered

# contiguous missed runs
d=np.diff(missed.astype(np.int8)); st=list(np.flatnonzero(d==1)+1); en=list(np.flatnonzero(d==-1)+1)
if missed[0]: st.insert(0,0)
if missed[-1]: en.append(n)
runs=[(a*0.02,b*0.02) for a,b in zip(st,en) if (b-a)*0.02>=0.5]
print(f"audio {dur:.0f}s | cues {len(segs)} | audible-but-uncovered runs >=0.5s: {len(runs)}")
print(f"total missed audible time: {sum(b-a for a,b in runs):.1f}s ({100*sum(b-a for a,b in runs)/dur:.1f}%)")
if center is not None:
    print(f"\n--- around {center:.0f}s (+/-{span:.0f}s) ---")
    near=[(a,b) for a,b in runs if abs((a+b)/2-center)<=span]
    if not near: print("  no uncovered audible run here")
    for a,b in near: print(f"  MISSING {int(a//60):02d}:{a%60:05.2f} -> {int(b//60):02d}:{b%60:05.2f}   ({b-a:.1f}s)")
    print("  cues in window:")
    for s,e in segs:
        if abs((s+e)/2-center)<=span: print(f"    {int(s//60):02d}:{s%60:05.2f} -> {int(e//60):02d}:{e%60:05.2f}")
print("\ntop 8 longest missed runs overall:")
for a,b in sorted(runs,key=lambda r:-(r[1]-r[0]))[:8]:
    print(f"  {int(a//60):02d}:{a%60:05.2f} -> {int(b//60):02d}:{b%60:05.2f}   ({b-a:.1f}s)")
