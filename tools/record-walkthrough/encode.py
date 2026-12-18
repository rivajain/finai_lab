import json, subprocess, sys, bisect
import imageio_ffmpeg
frames_dir, out, speed, fps = sys.argv[1], sys.argv[2], float(sys.argv[3]), 25
shots = json.load(open(f"{frames_dir}/index.json"))
ts = [s["t"] for s in shots]; t0 = ts[0]; dur = (ts[-1] - t0) / speed + 0.6
cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps), "-i", "-",
       "-vf", "scale=1200:750:flags=lanczos,format=yuv420p", "-c:v", "libx264", "-preset", "slow", "-crf", "27",
       "-tune", "animation", "-movflags", "+faststart", "-an", out]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
n = int(dur * fps); cache = {}
for k in range(n):
    t = t0 + (k / fps) * speed
    i = max(0, bisect.bisect_right(ts, t) - 1)
    f = shots[i]["f"]
    if f not in cache: cache.clear(); cache[f] = open(f, "rb").read()
    p.stdin.write(cache[f])
p.stdin.close(); p.wait()
print("frames", n, "seconds", round(n / fps, 1))
