"""Batch inference for a fine-tuned Qwen2.5-VL-3B QLoRA adapter.

Reads a JSONL file (e.g. dataset/qwen_test.jsonl) and writes predictions.jsonl
directly compatible with training/eval_accuracy.py.
"""

import argparse
import json
import re
from pathlib import Path

from PIL import Image

FIELDS = ["serial_no", "voter_id", "name", "father_name", "house_no", "age", "gender"]


def parse_json_payload(text: str) -> dict:
    cleaned = text.strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not m:
        return {k: "" for k in FIELDS}
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {k: "" for k in FIELDS}
    return {k: str(obj.get(k, "") or "").strip() for k in FIELDS}


def main():
    parser = argparse.ArgumentParser(description="Run Qwen2.5-VL QLoRA inference on test JSONL")
    parser.add_argument("--base-model", type=str, default="Qwen/Qwen2.5-VL-3B-Instruct")
    parser.add_argument("--adapter", type=Path, required=True, help="Path to saved LoRA adapter dir")
    parser.add_argument("--input", type=Path, required=True, help="Input qwen_test.jsonl")
    parser.add_argument("--output", type=Path, required=True, help="Output predictions.jsonl")
    parser.add_argument("--max-new-tokens", type=int, default=160)
    args = parser.parse_args()

    import torch
    from peft import PeftModel
    from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

    processor = AutoProcessor.from_pretrained(str(args.adapter))
    base = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        args.base_model,
        torch_dtype=torch.bfloat16 if torch.cuda.is_available() else torch.float32,
        device_map="auto",
    )
    model = PeftModel.from_pretrained(base, str(args.adapter))
    model.eval()

    items = [json.loads(line) for line in args.input.read_text(encoding="utf-8").splitlines() if line.strip()]
    args.output.parent.mkdir(parents=True, exist_ok=True)

    with open(args.output, "w", encoding="utf-8") as out_f:
        for i, ex in enumerate(items, start=1):
            img = Image.open(ex["image"]).convert("RGB")
            prompt = ex["messages"][0]["content"]
            chat = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": prompt}]}]
            text = processor.apply_chat_template(chat, tokenize=False, add_generation_prompt=True)
            inputs = processor(text=[text], images=[img], return_tensors="pt").to(model.device)
            with torch.no_grad():
                gen = model.generate(**inputs, max_new_tokens=args.max_new_tokens, do_sample=False)
            trimmed = gen[:, inputs["input_ids"].shape[1]:]
            raw_out = processor.batch_decode(trimmed, skip_special_tokens=True)[0]
            pred = parse_json_payload(raw_out)
            out_f.write(
                json.dumps(
                    {"id": ex.get("id", f"{i:04d}"), "raw": raw_out, "prediction": pred},
                    ensure_ascii=False,
                )
                + "\n"
            )
            if i % 25 == 0 or i == len(items):
                print(f"[{i}/{len(items)}] processed")

    print(f"Saved predictions to {args.output}")


if __name__ == "__main__":
    main()
