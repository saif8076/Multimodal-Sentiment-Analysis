import streamlit as st
import pandas as pd
import numpy as np
import cv2
import os
import re
import json
import requests
import time
import base64
from PIL import Image
from io import BytesIO
from tempfile import NamedTemporaryFile
from collections import Counter

# --- Advanced Multimodal Dependencies ---
try:
    import nltk
    from nltk.sentiment.vader import SentimentIntensityAnalyzer
    nltk.download('vader_lexicon', quiet=True)
    sia = SentimentIntensityAnalyzer()
except Exception:
    sia = None

try:
    from deepface import DeepFace
except Exception:
    DeepFace = None

try:
    from ultralytics import YOLO
except Exception:
    YOLO = None

try:
    import whisper
except Exception:
    whisper = None

VideoFileClip = None

# Load moviepy at runtime to avoid static import resolution errors
def _load_moviepy():
    global VideoFileClip
    if VideoFileClip is not None:
        return
    try:
        import importlib
        import importlib.util
        if importlib.util.find_spec("moviepy.editor") is not None:
            _mod = importlib.import_module("moviepy.editor")
            VideoFileClip = getattr(_mod, "VideoFileClip", None)
    except Exception:
        VideoFileClip = None

# --- Configuration ---
# API Key is handled by the environment; keep empty for runtime injection
geminikey = st.text_input("Enter gemini key ",
                          type= "password",
                           placeholder="Enter your API KEY here" )
apiKey = geminikey

def get_gemini_url():
    model_id = "gemini-2.5-flash"
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={apiKey}"

# --- Custom Styling ---
def apply_custom_styles():
    st.markdown("""
    <style>
    .main { background-color: #0f1116; color: #e0e0e0; }
    .metric-card {
        background: rgba(255, 255, 255, 0.03);
        border: 1px solid rgba(255, 255, 255, 0.1);
        border-radius: 15px;
        padding: 20px;
        margin-block-end: 20px;
    }
    .main-header {
        background: linear-gradient(90deg, #6a11cb 0%, #2575fc 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        font-weight: 800;
        font-size: 2.5rem;
        margin-block-end: 0;
    }
    .stButton>button {
        background: linear-gradient(45deg, #FF4B2B, #FF416C);
        color: white; border: none; padding: 10px 24px;
        border-radius: 12px; font-weight: 600; inline-size: 100%;
    }
    .preview-box {
        border: 2px dashed rgba(255,255,255,0.1);
        border-radius: 10px;
        padding: 10px;
        text-align: center;
        background: rgba(0,0,0,0.2);
    }
    </style>
    """, unsafe_allow_html=True)

@st.cache_resource
def load_heavy_models():
    models = {"yolo": None, "whisper": None}
    if YOLO: models["yolo"] = YOLO('yolov8n.pt')
    if whisper: models["whisper"] = whisper.load_model("base")
    return models

models = load_heavy_models()

# --- Analysis Functions ---

def analyze_text_sentiment(text):
    if not sia or not text: return {'compound': 0.0}
    return sia.polarity_scores(str(text))

def interpret_score(score):
    if score > 6.0: return "Highly Positive 😊"
    elif score > 2.0: return "Positive 😄"
    elif score > -2.0: return "Neutral 😐"
    elif score > -6.0: return "Negative 😞"
    else: return "Highly Negative 😡"

def get_sentiment_from_emotion(dominant_emotion):
    emotion_map = {
        'happy': 4.0, 'surprise': 1.0, 'neutral': 0.0,
        'sad': -3.0, 'fear': -5.0, 'angry': -8.0, 'disgust': -7.0
    }
    return emotion_map.get(dominant_emotion, 0.0)

def extract_video_features(video_path):
    stt_text = ""
    frames = []
    _load_moviepy()
    if VideoFileClip:
        try:
            clip = VideoFileClip(video_path)
            duration = clip.duration
            sample_count = 8 
            sample_times = np.linspace(0.1, duration - 0.1, sample_count)
            
            for t in sample_times:
                frame_arr = clip.get_frame(t)
                frames.append(Image.fromarray(frame_arr))

            if clip.audio and models["whisper"]:
                audio_temp = f"audio_{int(time.time())}.wav"
                clip.audio.write_audiofile(audio_temp, logger=None)
                result = models["whisper"].transcribe(audio_temp)
                stt_text = result['text']
                clip.audio.close()
                if os.path.exists(audio_temp): os.remove(audio_temp)
            
            clip.close()
        except Exception as e: 
            st.error(f"Video Extraction Error: {e}")
    else:
        try:
            cap = cv2.VideoCapture(video_path)
            if cap.isOpened():
                fps = cap.get(cv2.CAP_PROP_FPS) or 30
                frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                duration = frame_count / fps if fps and frame_count else 0
                sample_count = 8
                if duration > 0:
                    sample_times = np.linspace(0.1, max(0.1, duration - 0.1), sample_count)
                    for t in sample_times:
                        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                        ret, frame_arr = cap.read()
                        if ret:
                            frames.append(Image.fromarray(cv2.cvtColor(frame_arr, cv2.COLOR_BGR2RGB)))
            cap.release()
        except Exception as e:
            st.error(f"Video Extraction Error (cv2 fallback): {e}")
    return stt_text, frames

def run_gemini_vision_fallback(frames):
    """General Vision analysis: Identifies any product and rates its condition."""
    if not frames: return 0.0, ["Unknown Context"]
    
    target_frame = frames[len(frames)//2]
    buffered = BytesIO()
    target_frame.save(buffered, format="JPEG")
    img_b64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
    
    prompt = (
        "Analyze this product review image. "
        "1. Identify the main product being shown. "
        "2. Assess the visual condition from -10 (damaged/defective) to +10 (excellent/working). "
        "Return ONLY a JSON object: {\"product\": \"name\", \"score\": 0.0, \"insight\": \"brief condition detail\"}"
    )
    
    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inlineData": {"mimeType": "image/jpeg", "data": img_b64}}
            ]
        }],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "product": {"type": "STRING"},
                    "score": {"type": "NUMBER"},
                    "insight": {"type": "STRING"}
                }
            }
        }
    }
    
    for delay in [1, 2, 4]:
        try:
            response = requests.post(get_gemini_url(), json=payload, timeout=20)
            if response.status_code == 200:
                data = json.loads(response.json()['candidates'][0]['content']['parts'][0]['text'])
                return float(data.get('score', 0.0)), [f"Product: {data.get('product')}", f"Status: {data.get('insight')}"]
        except:
            time.sleep(delay)
    return 0.0, ["Visual analysis unavailable"]

def run_visual_analysis(frames):
    """Successive Pipeline: Human Emotion -> YOLO Objects -> Gemini Vision Product Detection."""
    visual_score = 0.0
    detections = []
    if not frames: return 0.0, []
    
    emotion_scores = []
    if DeepFace:
        for frame in frames:
            try:
                img_array = np.array(frame)
                analysis = DeepFace.analyze(img_array, actions=['emotion'], enforce_detection=False, silent=True)
                if analysis:
                    emotion_scores.append(get_sentiment_from_emotion(analysis[0]['dominant_emotion']))
            except: continue

    yolo_found = []
    if models["yolo"]:
        for frame in frames:
            results = models["yolo"](frame, verbose=False)
            for r in results:
                for c in r.boxes.cls: yolo_found.append(models["yolo"].names[int(c)])
    
    gemini_score, gemini_insights = run_gemini_vision_fallback(frames)
    
    if emotion_scores:
        visual_score = np.mean(emotion_scores)
        detections = list(set(yolo_found + gemini_insights))
    else:
        visual_score = gemini_score
        detections = gemini_insights if gemini_insights else list(set(yolo_found))
            
    return visual_score, detections

def generate_llm_defense(comment, stt_text, visual_score, objects):
    context = f"Review Text: {comment}\nSpoken: {stt_text}\nVisual Score: {visual_score}\nDetected: {', '.join(objects)}"
    payload = {
        "contents": [{
            "parts": [{"text": f"Generate a strategic PR response for this customer feedback context. Be empathetic and professional. Max 3 sentences. Context: {context}"}]
        }],
        "systemInstruction": {"parts": [{"text": "You are a Reputation Manager. Your goal is to provide a response that acknowledges the customer's sentiment and the visual evidence they provided."}]}
    }
    
    for delay in [1, 2, 4]:
        try:
            response = requests.post(get_gemini_url(), json=payload, timeout=15)
            if response.status_code == 200:
                return response.json()['candidates'][0]['content']['parts'][0]['text']
        except:
            time.sleep(delay)
    return "We have received your feedback. Our quality team is reviewing the media evidence provided to ensure a prompt resolution."

# --- UI Tabs ---

def tab_fusion_analysis():
    col_input, col_preview = st.columns([2, 1])

    with col_input:
        review_text = st.text_area("Review Text", "The product seems defective. Please check the video.", height=100)
        media_file = st.file_uploader("Upload Image/Video Evidence", type=['jpg', 'png', 'mp4', 'mov'])
        
        c_w1, c_w2 = st.columns(2)
        text_w = c_w1.slider("Text Importance", 0.0, 1.0, 0.45)
        media_w = c_w2.slider("Visual Importance", 0.0, 1.0, 0.55)

    with col_preview:
        st.markdown("<div class='preview-box'>", unsafe_allow_html=True)
        if media_file:
            if media_file.type.startswith('image'):
                st.image(media_file, caption="Input Preview", use_container_width=True)
            else:
                st.video(media_file)
                st.caption("Video File Ready")
        else:
            st.info("No media uploaded")
        st.markdown("</div>", unsafe_allow_html=True)

    if st.button("Analyze Multimodal Sentiment"):
        if not review_text and not media_file:
            st.warning("Please provide either text or media for analysis.")
            return

        with st.spinner("Processing Multimodal Context..."):
            t_score = analyze_text_sentiment(review_text)['compound'] * 10
            stt_text, frames, v_score, objects = "", [], 0.0, []
            
            if media_file:
                suffix = f".{media_file.name.split('.')[-1]}"
                with NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    tmp.write(media_file.read())
                    tmp_path = tmp.name
                    tmp.close()
                try:
                    if media_file.type.startswith('video'):
                        stt_text, frames = extract_video_features(tmp_path)
                    else:
                        frames = [Image.open(tmp_path)]
                    v_score, objects = run_visual_analysis(frames)
                finally:
                    if os.path.exists(tmp_path): os.remove(tmp_path)
            
            text_final = (analyze_text_sentiment(stt_text)['compound'] * 10 + t_score) / 2 if stt_text else t_score
            final_score = (text_final * text_w) + (v_score * media_w)
            
            st.markdown("---")
            res_c1, res_c2, res_c3 = st.columns(3)
            res_c1.metric("Combined Score", f"{final_score:+.2f}", interpret_score(final_score))
            res_c2.metric("Visual/Product State", f"{v_score:+.2f}")
            res_c3.metric("Text Sentiment", f"{t_score:+.2f}")
            
            if objects: 
                st.write("**🔍 Vision Insights:**")
                st.info(", ".join(objects))
                
            if stt_text: st.write(f"🎤 **Spoken Audio:** {stt_text}")
            
            st.subheader("Automated PR Strategy")
            st.success(generate_llm_defense(review_text, stt_text, v_score, objects))

def tab_batch_analysis():
    st.markdown("## 📊 Batch Sentiment Insights")
    uploaded_csv = st.file_uploader("Upload CSV", type=['csv'])
    if uploaded_csv:
        df = pd.read_csv(uploaded_csv)
        text_cols = [c for c in df.columns if df[c].dtype == 'object']
        if text_cols:
            col = st.selectbox("Select Text Column", text_cols)
            if st.button("Run Batch Analysis"):
                with st.spinner("Analyzing dataset..."):
                    df['Sentiment_Score'] = df[col].astype(str).apply(lambda x: analyze_text_sentiment(x)['compound'] * 10)
                    df['Verdict'] = df['Sentiment_Score'].apply(interpret_score)
                
                st.markdown("---")
                m1, m2 = st.columns(2)
                m1.metric("Average Score", f"{df['Sentiment_Score'].mean():+.2f}")
                m2.bar_chart(df['Verdict'].value_counts())
                
                st.dataframe(
                    df[[col, 'Verdict', 'Sentiment_Score']],
                    column_config={'Sentiment_Score': st.column_config.ProgressColumn("Score", min_value=-10, max_value=10)},
                    use_container_width=True
                )

def main():
    apply_custom_styles()
    st.markdown("<h1 class='main-header'>Product Sentinel AI</h1>", unsafe_allow_html=True)
    st.markdown("<p style='margin-block-end: 2rem; opacity: 0.7;'>Reputation Management with Multimodal AI</p>", unsafe_allow_html=True)
    
    t1, t2 = st.tabs(["💎 Live Analysis", "📂 Batch Processor"])
    with t1: tab_fusion_analysis()
    with t2: tab_batch_analysis()

if __name__ == "__main__":
    main()
