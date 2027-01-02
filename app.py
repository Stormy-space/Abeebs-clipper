import os
import re
import subprocess
import tempfile
import textwrap
import threading
from collections import Counter

import imageio_ffmpeg
import streamlit as st
from faster_whisper import WhisperModel

st.set_page_config(page_title="Mongaclip", page_icon="🎬", layout="wide")

st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600&family=Manrope:wght@300;400;600&display=swap');
.stApp { background: #08070A; }
.block-container { max-width: 1040px; padding-top: 5rem; }
.stApp p, .stApp label, .stApp li, .stApp button { font-family: 'Manrope', sans-serif; }
.stApp h1, .stApp h2, .stApp h3 { font-family: 'Cormorant Garamond', serif; font-weight: 500; color: #F3EEE3; }
.hero { display: flex; flex-wrap: wrap; gap: 56px; align-items: center; padding: 30px 0 46px; }
.words { flex: 1 1 380px; }
.stApp .words h1 { font-size: clamp(3rem, 7vw, 5.4rem); line-height: 1; margin: 0 0 22px; }
.words p { color: #9A948A; font-size: 1.1rem; font-weight: 300; line-height: 1.8; max-width: 430px; }
.frames { flex: 1 1 320px; display: flex; gap: 14px; justify-content: center; }
.frame { width: 29%; max-width: 130px; aspect-ratio: 9/16; border: 1px solid #C9A96A55; border-radius: 4px; background: linear-gradient(170deg, #1D1922, #0C0B0F); }
.frame.main { transform: translateY(-22px); border-color: #C9A96A; box-shadow: 0 30px 70px #C9A96A22; }
.row { display: grid; grid-template-columns: 1fr 2fr; gap: 24px; padding: 26px 0; border-top: 1px solid #C9A96A33; }
.row b { font-family: 'Cormorant Garamond', serif; font-size: 1.8rem; font-weight: 500; color: #C9A96A; }
.row span { color: #9A948A; line-height: 1.8; }
.stButton button, .stDownloadButton button { border-radius: 2px; padding: .75rem 2.2rem; border: 1px solid #C9A96A; }
button[kind="primary"] p { color: #08070A; font-weight: 600; }
[data-testid="stFileUploaderDropzone"] { border: 1px solid #C9A96A55; border-radius: 4px; padding: 2.2rem; }
@media (max-width: 600px) { .row { grid-template-columns: 1fr; gap: 6px; } }
</style>""", unsafe_allow_html=True)

POWER = {"never", "always", "stop", "secret", "mistake", "truth", "why", "how",
         "best", "worst", "money", "fear", "life", "love", "change", "start",
         "now", "today", "win", "fail", "success", "time"}

NICHES = {
    "Motivation": ["#motivation", "#mindset", "#success"],
    "Business": ["#business", "#entrepreneur", "#money"],
    "Education": ["#education", "#learnontiktok", "#studytips"],
    "Fitness": ["#fitness", "#gym", "#health"],
    "Faith": ["#faith", "#inspiration", "#hope"],
    "Other": ["#shorts", "#reels", "#viral"],
}

STOP = set("about after again because before being could doing every going gonna "
           "right really should something their there these thing things think "
           "those through wanna where which while would yourself people".split())


@st.cache_resource
def load_tools():
    return WhisperModel("base", device="cpu", compute_type="int8"), threading.Lock()


def make_post(words, niche):
    sentences = [s for s in re.split(r"(?<=[.?!])\s+", words.strip()) if s]
    if not sentences:
        return " ".join(NICHES[niche])
    hook = next((s for s in sentences if s.endswith("?") and len(s) <= 90), sentences[0])
    rest = " ".join([s for s in sentences if s != hook][:2])
    found = Counter(w for w in re.findall(r"[a-z]+", words.lower())
                    if len(w) > 4 and w not in STOP)
    tags = NICHES[niche] + ["#" + w for w, _ in found.most_common(5)]
    tags = list(dict.fromkeys(tags))[:5]
    return (f"{textwrap.shorten(hook, 90, placeholder='...')}\n\n{rest}\n\n"
            f"What do you think? Tell me in the comments.\n\n{' '.join(tags)}")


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


def clock(seconds):
    ms = int(max(seconds, 0) * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def write_captions(spoken, start, end, path):
    inside = [w for w in spoken if w.start >= start - 0.1 and w.end <= end + 0.3]
    with open(path, "w", encoding="utf-8") as file:
        for number, i in enumerate(range(0, len(inside), 3), 1):
            group = inside[i:i + 3]
            text = "".join(w.word for w in group).strip().upper()
            file.write(f"{number}\n{clock(group[0].start - start)} --> "
                       f"{clock(group[-1].end - start)}\n{text}\n\n")


def cut(source, start, end, target, subtitles=None):
    look = ("split[a][b];"
            "[a]scale=720:1280:force_original_aspect_ratio=increase,"
            "crop=720:1280,boxblur=20:3[bg];"
            "[b]scale=720:1280:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    if subtitles:
        look += (f",subtitles=filename={subtitles}"
                 ":fontsdir=/usr/share/fonts/truetype/dejavu"
                 ":force_style='FontName=DejaVu Sans,FontSize=14,Bold=1,Outline=2,MarginV=60'")
    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
        "-ss", str(start), "-i", source, "-t", str(end - start + 0.3),
        "-vf", look, "-preset", "veryfast", "-threads", "2",
        "-pix_fmt", "yuv420p", "-c:a", "aac", target
    ], check=True)


def home():
    st.markdown("""<div class="hero">
<div class="words"><h1>Your best moments, beautifully cut.</h1>
<p>Mongaclip turns one long talking video into vertical clips ready for your audience.</p></div>
<div class="frames"><div class="frame"></div><div class="frame main"></div><div class="frame"></div></div>
</div>""", unsafe_allow_html=True)
    if st.button("Open the studio", type="primary"):
        st.switch_page(studio_page)
    st.markdown("""<div class="row"><b>Upload</b><span>Add a talking video in MP4, up to 100MB.</span></div>
<div class="row"><b>Select</b><span>Mongaclip reads what is said and picks strong moments.</span></div>
<div class="row"><b>Post</b><span>Download each clip with a ready description and hashtags.</span></div>""", unsafe_allow_html=True)


def studio():
    st.title("The studio")
    video = st.file_uploader("Your video", type=["mp4"])
    niche = st.selectbox("Niche of this video", list(NICHES))
    how_many = st.slider("Number of clips", 1, 3, 3)
    captions = st.toggle("Add captions to the video", value=False)
    allowed = st.checkbox("I own this video or have permission to clip it")
    if st.button("Make my clips", type="primary", disabled=not (video and allowed)):
        if video.size > 100 * 1024 * 1024:
            st.error("Choose a video under 100MB.")
            st.stop()
        st.session_state["results"] = []
        model, lock = load_tools()
        try:
            with st.spinner("Cutting your clips. This can take several minutes."):
                with lock, tempfile.TemporaryDirectory() as folder:
                    source = os.path.join(folder, "long.mp4")
                    with open(source, "wb") as file:
                        file.write(video.getbuffer())
                    segments, _ = model.transcribe(source, word_timestamps=captions)
                    segments = list(segments)
                    parts = [(p.start, p.end, p.text.strip()) for p in segments]
                    spoken = [w for p in segments for w in (p.words or [])]
                    chosen = choose(parts, how_many)
                    for n, (start, end) in enumerate(chosen, 1):
                        target = os.path.join(folder, f"clip{n}.mp4")
                        subtitles = None
                        if captions:
                            subtitles = os.path.join(folder, f"clip{n}.srt")
                            write_captions(spoken, start, end, subtitles)
                        cut(source, start, end, target, subtitles)
                        words = " ".join(t for s, e, t in parts if s >= start and e <= end)
                        with open(target, "rb") as file:
                            st.session_state["results"].append((file.read(), words))
            if not chosen:
                st.warning("No clip found. Try a longer video with more talking.")
        except Exception:
            st.error("The clips could not be made. Try a shorter video.")
    results = st.session_state.get("results", [])
    if results:
        st.subheader("Your clips")
        for n, (column, (data, words)) in enumerate(zip(st.columns(3), results), 1):
            with column:
                st.video(data)
                st.download_button(f"Download clip {n}", data,
                                   file_name=f"clip{n}.mp4", key=f"download{n}")
                st.code(make_post(words, niche), language=None, wrap_lines=True)


def about():
    st.title("About Mongaclip")
    st.markdown("""<div class="row"><b>What works best</b><span>One clear speaker, at least a minute of talking.</span></div>
<div class="row"><b>How long it takes</b><span>Several minutes, depending on the length of your video.</span></div>
<div class="row"><b>Your rights</b><span>Only upload videos you own or have permission to use.</span></div>""", unsafe_allow_html=True)


studio_page = st.Page(studio, title="Studio", url_path="studio")
st.navigation([st.Page(home, title="Home", default=True), studio_page,
               st.Page(about, title="About", url_path="about")], position="top").run()
