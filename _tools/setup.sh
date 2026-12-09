#!/bin/sh
# One-time setup after cloning: Python venv for refsearch and the local embedding model.
# Usage: ./setup.sh   (from anywhere; needs python3 >= 3.10, git-lfs and curl)
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

# 1. Vector index and database are stored with Git LFS.
git lfs install --local >/dev/null
git lfs pull

# 2. Python environment.
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q torch sentence-transformers numpy beautifulsoup4

# 3. Embedding model (bge-base-en-v1.5, about 440 MB), fetched file by file:
#    the Hugging Face hub client sometimes hangs, plain curl does not.
M=models/bge-base-en-v1.5
BASE=https://huggingface.co/BAAI/bge-base-en-v1.5/resolve/main
mkdir -p "$M/1_Pooling"
for f in model.safetensors config.json config_sentence_transformers.json modules.json \
         sentence_bert_config.json special_tokens_map.json tokenizer.json tokenizer_config.json \
         vocab.txt 1_Pooling/config.json; do
    [ -s "$M/$f" ] || curl -fL --retry 3 -o "$M/$f" "$BASE/$f"
done

./refsearch labels | head -3
echo "setup done: try  $DIR/refsearch query \"your sentence\""
