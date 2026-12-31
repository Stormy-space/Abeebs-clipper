import os
import re
import subprocess
import tempfile
import threading

import imageio_ffmpeg
import streamlit as st
from faster_whisper import WhisperModel

st.set_page_config(page_title="Mongaclip", page_icon="🎬", layout="centered")

st.markdown("""
<style>
#MainMenu, footer, header { visibility: hidden; }
.stApp {
    background:
        radial-gradient(circle at 15% 0%, rgba(255,106,136,0.22), transparent 40%),
        radial-gradient(circle at 85% 10%, rgba(120,90,255,0.28), transparent 45%),
        linear-gradient(180deg, #0b0b1a 0%, #12122b 100%);
}
.block-container { max-width: 820px; padding-top: 2.5rem; }
h1, h2, h3, p, label, span, div { color: #f4f4fb; }
.hero { text-align: center; padding: 28px 0 8px 0; }
.badge {
    display: inline-block; padding: 6px 14px; border-radius: 999px;
    background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.15);
    font-size: 0.85rem; letter-spacing: 0.04em; margin-bottom: 18px;
}
.hero h1 {
    font-size: 3.6rem; font-weight: 800; margin: 0; line-height: 1.05;
    background: linear-gradient(90deg, #ff6a88, #ffb199, #a18cd1);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
}
.hero p { font-size: 1.2rem; opacity: 0.75; max-width: 560px; margin: 14px auto 0 auto; }
.cards { display: flex; gap: 14px; margin: 26px 0 30px 0; flex-wrap: wrap; }
.card {
    flex: 1; min-width: 190px; padding: 18px; border-radius: 16px;
    background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12);
}
.card b { font-size: 1.05rem; }
.card span { display: block; opacity: 0.7; font-size: 0.92rem; margin-top: 6px; }
[data-testid="stFileUploader"] section {
    border-radius: 16px; background: rgba(255,255,255,0.05);
    border: 1px dashed rgba(255,255,255,0.3);
}
.stButton > button, .stDownloadButton > button {
    border-radius: 12px; font-weight: 700; border: 0; padding: 0.7rem 1.4rem;
    background: linear-gradient(90deg, #ff6a88, #a18cd1); color: white;
    box-shadow: 0 8px 24px rgba(161,140,209,0.35);
}
.stButton > button:hover, .stDownloadButton > button:hover { filter: brightness(1.1); }
.footer { text-align: center; opacity: 0.5; font-size: 0.85rem; margin: 50px 0 10px 0; }
@media (max-width: 600px) { .hero h1 { font-size: 2.6rem; } }
</style>

<div class="hero">
    <div class="badge">✨ AI VIDEO CLIPPING</div>
    <h1>Mongaclip</h1>
    <p>Turn one long talking video into scroll-stopping vertical clips.</p>
</div>

<div class="cards">
    <div class="card"><b>1. Upload</b><span>Drop in a talking video, MP4 up to 100MB.</span></div>
    <div class="card"><b>2. We find the hooks</b><span>The best moments are picked from what is said.</span></div>
    <div class="card"><b>3. Download</b><span>Get tall clips with a clean blurred background.</span></div>
</div>
""", unsafe_allow_html=True)

POWER = {"never", "always", "stop", "secret", "mistake", "truth", "why", "how",
         "best", "worst", "money", "fear", "life", "love", "change", "start",
         "now", "today", "win", "fail", "success", "time"}


@st.cache_resource
def load_tools():
    return WhisperModel("base", device="cpu", compute_type="int8"), threading.Lock()


def score(first, words, length):
    first = first.lower()
    tokens = re.findall(r"[a-z']+", words.lower())
    points = min(sum(t in POWER for t in tokens), 10) * 0.8
    points += min(words.count("?"), 3) * 1.5
    if first.endswith("?"):
        points += 4
    if first.startswith(("and ", "but ", "so ", "because ", "or ", "then ")):
        points -= 4
    if re.search(r"\b(you|your|you're)\b", first):
        points += 2
    return points - abs(length - 32) * 0.08


def choose(parts, how_many):
    ideas = []
    for i in range(len(parts)):
        if i > 0 and not parts[i - 1][2].endswith((".", "?", "!")):
            continue
        words = ""
        for start, end, text in parts[i:]:
            words += " " + text
            length = end - parts[i][0]
            if length > 50:
                break
            if length >= 20 and text.endswith((".", "?", "!")):
                ideas.append((score(parts[i][2], words, length), parts[i][0], end))
    chosen = []
    for _, start, end in sorted(ideas, reverse=True):
        if all(end <= s or start >= e for s, e in chosen):
            chosen.append((start, end))
        if len(chosen) == how_many:
            break
    return chosen


def cut(source, start, end, target):
    look = ("split[a][b];"
            "[a]scale=720:1280:force_original_aspect_ratio=increase,"
            "crop=720:1280,boxblur=20:3[bg];"
            "[b]scale=720:1280:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
        "-ss", str(start), "-i", source, "-t", str(end - start + 0.3),
        "-vf", look, "-preset", "veryfast", "-threads", "2",
        "-pix_fmt", "yuv420p", "-c:a", "aac", target
    ], check=True)


video = st.file_uploader("Your video (MP4, under 100MB)", type=["mp4"])
how_many = st.slider("How many clips?", 1, 3, 3)
allowed = st.checkbox("I own this video or have permission to clip it")

if video and allowed and st.button("Make my clips", type="primary"):
    if video.size > 100 * 1024 * 1024:
        st.error("That video is too big. Please use one under 100MB.")
        st.stop()
    st.session_state["clips"] = []
    model, lock = load_tools()
    try:
        with st.spinner("Working... this can take several minutes"):
            with lock, tempfile.TemporaryDirectory() as folder:
                source = os.path.join(folder, "long.mp4")
                with open(source, "wb") as file:
                    file.write(video.getbuffer())
                segments, _ = model.transcribe(source)
                parts = [(p.start, p.end, p.text.strip()) for p in segments]
                chosen = choose(parts, how_many)
                for n, (start, end) in enumerate(chosen, 1):
                    target = os.path.join(folder, f"clip{n}.mp4")
                    cut(source, start, end, target)
                    with open(target, "rb") as file:
                        st.session_state["clips"].append(file.read())
        if not chosen:
            st.warning("I couldn't find a clip. Try a longer talking video.")
    except Exception:
        st.error("Something went wrong. Try a shorter video.")

clips = st.session_state.get("clips", [])
if clips:
    st.markdown("### Your clips")
    for column, (n, data) in zip(st.columns(len(clips)), enumerate(clips, 1)):
        with column:
            st.video(data)
            st.download_button(f"Download clip {n}", data,
                               file_name=f"clip{n}.mp4", key=f"download{n}")

st.markdown(
    '<div class="footer">Mongaclip · Only clip videos you own or have permission to use.</div>',
    unsafe_allow_html=True,
)
