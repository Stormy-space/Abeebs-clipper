import os
import re
import subprocess
import tempfile
import threading

import imageio_ffmpeg
import streamlit as st
from faster_whisper import WhisperModel

st.set_page_config(page_title="Abeeb's Clipper", page_icon="🎬", layout="centered")
st.title("🎬 Abeeb's Clipper")
st.write("Upload a talking video. Get up to 3 vertical clips.")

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

for n, data in enumerate(st.session_state.get("clips", []), 1):
    st.video(data)
    st.download_button(f"Download clip {n}", data, file_name=f"clip{n}.mp4",
                       key=f"download{n}")