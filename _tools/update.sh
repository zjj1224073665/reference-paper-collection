#!/bin/sh
# Bring the corpus index up to date after adding papers.
#   1. download LaTeX sources for arXiv ids in all_ids.txt and articles in nature_dois.txt
#   2. rebuild corpus.db (labels of unchanged units are kept)
#   3. embed new units (vectors of unchanged units are reused)
#   4. label new units with the local Qwen4 on sydney-5090 (label_local.py)
# Usage: _tools/update.sh [--no-label] [--claude claude-haiku-5-5]
#   --claude MODEL  label with Claude Message Batches instead (needs API credentials);
#                   afterwards run: .venv/bin/python label_corpus.py collect
set -e
T="$(cd "$(dirname "$0")" && pwd)"; C="$(dirname "$T")"
LABEL=local; CLAUDE_MODEL=
while [ $# -gt 0 ]; do case "$1" in
  --no-label) LABEL=none;;
  --claude) LABEL=claude; CLAUDE_MODEL="$2"; shift;;
esac; shift; done
python3 -I "$T/fetch_src.py" "$T/all_ids.txt" "$C/_src"
python3 -I "$T/fetch_nature.py" "$T/nature_dois.txt" "$C"
python3 -I "$T/build_corpus.py" "$C"
"$T/.venv/bin/python" "$T/refsearch.py" index
case "$LABEL" in
  local)
    if curl -sf -m3 http://sydney-5090.tail6258e5.ts.net:30000/health >/dev/null; then
      python3 -I "$T/label_local.py" run
    else
      echo "Qwen4 server on sydney-5090 is not reachable; start ~/qwen4/serve-llama.sh there, then run: python3 -I $T/label_local.py run"
    fi;;
  claude)
    "$T/.venv/bin/python" "$T/label_corpus.py" estimate
    "$T/.venv/bin/python" "$T/label_corpus.py" submit --model "$CLAUDE_MODEL";;
esac
