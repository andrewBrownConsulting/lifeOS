# Alfred brain

The bigger model for PhoneOS's Alfred, on ubuntu-server (192.168.1.158), port 8092. The phone asks it first
and falls back to the model on the phone (Qwen 3 1.7B) when it can't be reached.

llama.cpp's server image with Qwen3-4B Q4_K_M (about 2.5 GB, in `models/`, not in git), 6 threads (i5-9500T),
two slots (the phone keeps its summon prompt with the tools cached in slot 1).

    mkdir -p ~/alfred-brain/models && cd ~/alfred-brain
    curl -L -o models/Qwen3-4B-Q4_K_M.gguf https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf
    docker compose up -d
