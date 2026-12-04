import json
import re
import shutil
import subprocess
import time
import zlib
from pathlib import Path

import jiwer
import soundfile
import torch
from faster_whisper import WhisperModel
from transformers import WhisperForConditionalGeneration, WhisperProcessor

VOICE = Path("/voice")
HEARD, EXAM, MODELS, OUT = VOICE / "heard", VOICE / "exam", VOICE / "models", VOICE / "out"
SIZES, EPOCHS, BATCH, LR, HARD = ("tiny", "base"), 8, 8, 1e-5, 3
MEAN_P, MIN_P, NO_SPEECH, MIN_CLIPS = 0.95, 0.6, 0.5, 20
JUNK = {"", "you", "thank you", "thanks for watching", "bye"}
torch.set_num_threads(6)


def report(text):
    print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)


def plain(text):
    return " ".join(re.sub(r"[^a-z0-9' ]", " ", text.lower()).split())


def label():
    vocab = " ".join(p.read_text().strip() for p in [VOICE / "context.txt"] + sorted(EXAM.glob("*.txt")) if p.exists())
    teacher = None
    new = []
    for meta in sorted(HEARD.glob("*.json")):
        clip = json.loads(meta.read_text())
        if "teacher" in clip or not meta.with_suffix(".wav").exists():
            continue
        teacher = teacher or WhisperModel("large-v3", device="cpu", compute_type="int8", cpu_threads=6)
        segments, _ = teacher.transcribe(str(meta.with_suffix(".wav")), language="en", beam_size=5, word_timestamps=True, vad_filter=True, initial_prompt=vocab[-800:])
        segments = list(segments)
        words = [w for s in segments for w in s.words]
        text = " ".join(s.text.strip() for s in segments).strip()
        mean = sum(w.probability for w in words) / len(words) if words else 0
        lowest = min((w.probability for w in words), default=0)
        squashed = len(text) / max(len(zlib.compress(text.encode())), 1)
        clip.update(teacher=text, mean=round(mean, 3), lowest=round(lowest, 3),
                    ok=bool(plain(text) not in JUNK and mean >= MEAN_P and lowest >= MIN_P and squashed < 2.4 and all(s.no_speech_prob < NO_SPEECH for s in segments)))
        meta.write_text(json.dumps(clip))
        new.append(clip)
        report(f"{meta.stem}: phone {clip['phone']!r}, teacher {text!r} ({mean:.0%}, lowest {lowest:.0%}){'' if clip['ok'] else ', not sure, skipped'}")
    return new


def heard_right(clips):
    sure = [c for c in clips if c["ok"]]
    if not sure:
        return None
    return 1 - jiwer.wer([plain(c["teacher"]) for c in sure], [plain(c["phone"]) or "nothing" for c in sure])


def load(path):
    return soundfile.read(path, dtype="float32")[0]


def learn(size, train, checks):
    stock = f"openai/whisper-{size}.en"
    processor = WhisperProcessor.from_pretrained(stock)
    model = WhisperForConditionalGeneration.from_pretrained(stock)

    def features(audio):
        return processor.feature_extractor(audio, sampling_rate=16000, return_tensors="pt").input_features

    def errors(weights):
        model.load_state_dict(weights) if weights else None
        model.eval()
        scores = {}
        with torch.no_grad():
            for name, pairs in checks.items():
                heard = [h for i in range(0, len(pairs), BATCH) for h in processor.batch_decode(model.generate(features([a for a, _ in pairs[i:i + BATCH]])), skip_special_tokens=True)]
                scores[name] = jiwer.wer([plain(t) for _, t in pairs], [plain(h) or "nothing" for h in heard]) if pairs else 0
        return scores

    start = {k: v.clone() for k, v in model.state_dict().items()}
    installed = MODELS / f"hf-{size}"
    bar = errors(WhisperForConditionalGeneration.from_pretrained(installed).state_dict() if installed.exists() else None)
    report(f"{size}: installed model gets exam {bar['exam']:.1%}, held-back clips {bar['held']:.1%} wrong")
    if len(train) < MIN_CLIPS or not checks["held"]:
        report(f"{size}: waiting for {MIN_CLIPS} sure clips before training")
        return None
    model.load_state_dict(start)
    optimiser = torch.optim.AdamW(model.parameters(), lr=LR)
    best = None
    for epoch in range(EPOCHS):
        model.train()
        order = torch.randperm(len(train)).tolist()
        for i in range(0, len(order), BATCH):
            batch = [train[j] for j in order[i:i + BATCH]]
            tokens = processor.tokenizer([t for _, t in batch], return_tensors="pt", padding=True)
            labels = tokens.input_ids.masked_fill(tokens.attention_mask == 0, -100)
            if (labels[:, 0] == model.config.decoder_start_token_id).all():
                labels = labels[:, 1:]
            model(input_features=features([a for a, _ in batch]), labels=labels).loss.backward()
            optimiser.step()
            optimiser.zero_grad()
        weights = {k: v.clone() for k, v in model.state_dict().items()}
        score = errors(None)
        report(f"{size}: round {epoch + 1}, exam {score['exam']:.1%}, held-back clips {score['held']:.1%} wrong")
        if score["exam"] <= bar["exam"] and score["held"] < bar["held"] and (best is None or score["exam"] + score["held"] < best[0]["exam"] + best[0]["held"]):
            best = (score, weights)
        model.load_state_dict(weights)
    if best is None:
        report(f"{size}: nothing beat the installed model, keeping it")
        return None
    model.load_state_dict(best[1])
    shutil.rmtree(installed, ignore_errors=True)
    model.save_pretrained(installed)
    processor.save_pretrained(installed)
    added = processor.tokenizer.get_added_vocab()
    (installed / "added_tokens.json").write_text(json.dumps(added))
    (installed / "vocab.json").write_text(json.dumps({k: v for k, v in processor.tokenizer.get_vocab().items() if k not in added}))
    subprocess.run(["python", "/whisper.cpp/models/convert-h5-to-ggml.py", str(installed), "/whisper", str(OUT)], check=True)
    (OUT / "ggml-model.bin").replace(OUT / f"ggml-{size}.en-andy.bin")
    report(f"{size}: new model gets exam {best[0]['exam']:.1%}, held-back clips {best[0]['held']:.1%} wrong; sending it to the phone")
    return best[0]


HEARD.mkdir(parents=True, exist_ok=True)
MODELS.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)
new = label()
right = heard_right(new)
clips = [(m, json.loads(m.read_text())) for m in sorted(HEARD.glob("*.json"))]
sure = [(m.with_suffix(".wav"), c) for m, c in clips if c.get("ok")]
held = [(load(w), c["teacher"]) for w, c in sure if zlib.crc32(w.stem.encode()) % 10 == 0]
train = [(load(w), c["teacher"]) for w, c in sure if zlib.crc32(w.stem.encode()) % 10]
train += [(load(w), c["teacher"]) for w, c in sure if zlib.crc32(w.stem.encode()) % 10 and plain(c["phone"]) != plain(c["teacher"])] * (HARD - 1)
exam = [(load(w), w.with_suffix(".txt").read_text().strip()) for w in sorted(EXAM.glob("*.wav")) if w.with_suffix(".txt").exists()]
report(f"{len(new)} new clips, {len(sure)} sure clips in all, {len(held)} held back, {len(exam)} exam lines, phone heard {'-' if right is None else f'{right:.0%}'} right")
scores = {}
if exam:
    for size in SIZES:
        scores[size] = learn(size, train, {"exam": exam, "held": held})
history = VOICE / "history.jsonl"
past = [json.loads(line) for line in history.read_text().splitlines()] if history.exists() else []
entry = {"when": time.strftime("%-d %b"), "new": len(new), "right": right, "clips": len(sure), "improved": [s for s, v in scores.items() if v]}
with history.open("a") as f:
    f.write(json.dumps(entry) + "\n")
lately = [e["right"] for e in past + [entry] if e["right"] is not None]
(VOICE / "learned.json").write_text(json.dumps({"right": sum(lately[-7:]) / len(lately[-7:]) if lately else None, "clips": len(sure), "when": entry["when"]}))
report("done")
