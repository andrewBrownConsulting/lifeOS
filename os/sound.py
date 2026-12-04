import json
import subprocess
import sys
import time
import wave
from array import array
from pathlib import Path

SAVED = Path.home() / ".config/phoneos/eq.json"
CONF = Path.home() / ".config/pipewire/pipewire.conf.d/phoneos-eq.conf"
BANDS = [("bass", "Bass", "bq_lowshelf", 100), ("lowmid", "Low mid", "bq_peaking", 400), ("mid", "Mid", "bq_peaking", 1200),
         ("presence", "Presence", "bq_peaking", 3500), ("treble", "Treble", "bq_highshelf", 9000)]
SPEAKER, MIC = "alsa_output.platform-sound.HiFi__Speaker__sink", "alsa_input.platform-sound.HiFi__Mic2__source"
OUTPUTS = [("speaker", "Speaker", f'node.name = "{SPEAKER}"'),
           ("wired", "Wired headphones", 'node.name = "alsa_output.platform-sound.HiFi__Headphones__sink"'),
           ("bluetooth", "Bluetooth headphones", 'device.api = "bluez5" media.class = "Audio/Sink"')]
TUNING = {"rumble": 200, "peaks": [[500, 3, 1.0], [6200, -11, 1.4], [9000, -6, 1.2], [1000, 0, 1.0]]}
LIMIT, RATE, CUT, BOOST, SHARE = 12, 48000, -12, 4, 0.7
CENTRES = [100 * 2 ** (i / 3) for i in range(23)]
DEAD_MIC = "The microphone hasn't worked since this boot. Restarting the phone fixes it"
SWEEP_S, GAP_S, TAIL_S, SWEEPS, LOW, HIGH, DIRECT_S = 2.0, 0.7, 2.0, 3, 50, 20000, 0.01


def load():
    saved = json.loads(SAVED.read_text()) if SAVED.exists() else {}
    gains = {key: {band: saved.get(key, {}).get(band, 0) for band, *_ in BANDS} for key, *_ in OUTPUTS}
    gains["tuning"] = saved.get("tuning", TUNING)
    return gains


def silent(pcm):
    samples = array("h", bytes(pcm[:len(pcm) // 2 * 2]))
    return samples.count(0) + samples.count(1) + samples.count(-1) >= 0.99 * len(samples)


def save(gains):
    SAVED.parent.mkdir(parents=True, exist_ok=True)
    SAVED.write_text(json.dumps(gains))
    write_conf(gains)


def tuning_nodes(tuning):
    return [("rumble", "bq_highpass", tuning["rumble"], 0, 0.707)] + [(f"tune{i}", "bq_peaking", f, g, q) for i, (f, g, q) in enumerate(tuning["peaks"])]


def conf(gains):
    chains = []
    for key, name, target in OUTPUTS:
        nodes = (tuning_nodes(gains["tuning"]) if key == "speaker" else []) + [(band, label, freq, gains[key][band], 0.9) for band, _, label, freq in BANDS]
        graph = "\n".join(f'{{ type = builtin name = {n} label = {label} control = {{ "Freq" = {float(freq)} "Q" = {float(q)} "Gain" = {float(gain)} }} }}' for n, label, freq, gain, q in nodes)
        links = "\n".join(f'{{ output = "{a[0]}:Out" input = "{b[0]}:In" }}' for a, b in zip(nodes, nodes[1:]))
        chains.append(f"""{{ name = libpipewire-module-filter-chain args = {{
node.description = "{name} EQ" media.name = "{name} EQ"
filter.graph = {{ nodes = [ {graph} ] links = [ {links} ] }}
audio.channels = 2 audio.position = [ FL FR ]
capture.props = {{ node.name = "effect_input.eq_{key}" media.class = Audio/Sink filter.smart = true filter.smart.name = "eq-{key}" filter.smart.target = {{ {target} }} }}
playback.props = {{ node.name = "effect_output.eq_{key}" node.passive = true }}
}} }}""")
    return "context.modules = [\n" + "\n".join(chains) + "\n]\n"


def write_conf(gains):
    text = conf(gains)
    if CONF.exists() and CONF.read_text() == text:
        return False
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text(text)
    return True


def set_params(key, params, wait=False):
    body = " ".join(f'"{name}" {float(value)}' for name, value in params.items())
    run = subprocess.run if wait else subprocess.Popen
    run(["pw-cli", "set-param", f"effect_input.eq_{key}", "Props", f"{{ params = [ {body} ] }}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def apply(key, band, gain):
    set_params(key, {f"{band}:Gain": gain})


def apply_tuning(gains, bypass=False):
    params = {}
    for n, _, freq, gain, q in tuning_nodes(gains["tuning"]):
        params.update({f"{n}:Freq": 20 if bypass and n == "rumble" else freq, f"{n}:Q": q})
        if n != "rumble":
            params[f"{n}:Gain"] = 0 if bypass else gain
    params.update({f"{band}:Gain": 0 if bypass else gains["speaker"][band] for band, *_ in BANDS})
    set_params("speaker", params, wait=True)


def current():
    sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True).stdout
    return "bluetooth" if sink.startswith("bluez") else "wired" if "Headphones" in sink else "speaker"


def peak_db(np, f, f0, gain, q):
    a, w0 = 10 ** (gain / 40), 2 * np.pi * f0 / RATE
    alpha = np.sin(w0) / (2 * q)
    b = [1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a]
    c = [1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a]
    z = np.exp(-1j * 2 * np.pi * np.asarray(f) / RATE)
    return 20 * np.log10(np.abs((b[0] + b[1] * z + b[2] * z * z) / (c[0] + c[1] * z + c[2] * z * z)))


def sweep(np):
    t = np.arange(int(SWEEP_S * RATE)) / RATE
    rate = SWEEP_S / np.log(HIGH / LOW)
    tone = np.sin(2 * np.pi * LOW * rate * (np.exp(t / rate) - 1))
    fade = int(0.01 * RATE)
    tone[:fade] *= np.linspace(0, 1, fade)
    tone[-fade:] *= np.linspace(1, 0, fade)
    return tone, tone[::-1] * np.exp(-t / rate)


def measure(np):
    tone, inverse = sweep(np)
    gap = np.zeros(int(GAP_S * RATE))
    signal = np.concatenate([gap] + [np.concatenate([tone, gap]) for _ in range(SWEEPS)] + [np.zeros(int(TAIL_S * RATE))]) * 0.5
    with wave.open("/tmp/phoneos-sweep.wav", "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((signal * 32767).astype("<i2").tobytes())
    volume = subprocess.run(["pactl", "get-sink-volume", SPEAKER], capture_output=True, text=True).stdout.split("/")
    subprocess.run(["pactl", "set-sink-volume", SPEAKER, "100%"])
    recorder = subprocess.Popen(["parecord", "-d", MIC, f"--rate={RATE}", "--channels=1", "--format=s16le", "--file-format=wav", "/tmp/phoneos-heard.wav"])
    time.sleep(0.5)
    subprocess.run(["paplay", "--volume=65536", "-d", SPEAKER, "/tmp/phoneos-sweep.wav"])
    time.sleep(0.3)
    recorder.terminate()
    recorder.wait()
    if len(volume) > 1:
        subprocess.run(["pactl", "set-sink-volume", SPEAKER, volume[1].strip()])
    with wave.open("/tmp/phoneos-heard.wav") as w:
        heard = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32768
    if np.abs(heard).max() < 0.03:
        raise OSError("the microphone barely heard the speaker")
    return analyse(np, heard, tone, inverse, len(gap))


def analyse(np, heard, tone, inverse, gap):
    size = 1 << int(np.ceil(np.log2(len(heard) + len(inverse))))
    signed = np.fft.irfft(np.fft.rfft(heard, size) * np.fft.rfft(inverse, size), size)
    period, search = len(tone) + gap, int(0.1 * RATE)
    impulse = np.abs(signed[: len(heard)])
    anchor = int(np.argmax(impulse))
    before, after = int(0.001 * RATE), int(DIRECT_S * RATE)
    window = np.concatenate([np.hanning(2 * before)[:before], np.ones(after - after // 4), np.hanning(2 * (after // 4))[after // 4:]])
    power = []
    for k in range(-SWEEPS, SWEEPS):
        near = anchor + k * period
        if near - search - before < 0 or near + search + after > len(heard):
            continue
        peak = near - search + int(np.argmax(impulse[near - search: near + search]))
        if impulse[peak] < impulse[anchor] / 2:
            continue
        piece = signed[peak - before: peak - before + len(window)] * window
        power.append(np.abs(np.fft.rfft(piece, 8192)) ** 2)
    if len(power) < 2:
        raise OSError("the sweeps didn't come through cleanly")
    power, f = np.mean(power, axis=0), np.fft.rfftfreq(8192, 1 / RATE)
    response = np.array([10 * np.log10(power[(f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))].mean() + 1e-20) for c in CENTRES])
    centres = np.array(CENTRES)
    return response - np.median(response[(centres > 800) & (centres < 4000)])


def fit(np, response):
    centres = np.array(CENTRES)
    rumble = float(min(max(next((c for c in CENTRES if response[CENTRES.index(c)] > -15), 200) * 0.6, 120), 400))
    error = np.where((centres >= rumble * 1.5) & (centres <= 12000), response, 0.0)
    peaks, used = [], np.zeros(len(CENTRES), bool)
    for _ in range(4):
        at = int(np.argmax(np.where(used, 0, np.abs(error))))
        gain = float(np.clip(-error[at] * SHARE, CUT, BOOST))
        if abs(gain) < 1.5:
            break
        wide = all(0 <= i < len(error) and error[i] * error[at] > 0 and abs(error[i]) > abs(error[at]) / 2 for i in (at - 1, at + 1))
        peak = [round(CENTRES[at]), round(gain, 1), 0.9 if wide else 1.4]
        peaks.append(peak)
        used[max(at - 1, 0): at + 2] = True
        error = error + np.where(error != 0, peak_db(np, centres, *peak), 0)
    boost = sum(peak_db(np, centres, *p) for p in peaks) if peaks else np.zeros(len(CENTRES))
    if boost.max() > BOOST:
        peaks = [[f, round(g * BOOST / boost.max(), 1) if g > 0 else g, q] for f, g, q in peaks]
    peaks += [[1000, 0, 1.0]] * (4 - len(peaks))
    return {"rumble": round(rumble), "peaks": peaks}


def auto_tune(gains):
    import numpy as np
    apply_tuning(gains, bypass=True)
    try:
        gains["tuning"] = fit(np, measure(np))
    finally:
        apply_tuning(gains)
    save(gains)
    return gains["tuning"]


if __name__ == "__main__" and write_conf(load()) and "--restart" in sys.argv:
    for service in ("pipewire", "wireplumber", "pipewire-pulse"):
        subprocess.run(["rc-service", "--user", "-q", service, "restart"])
