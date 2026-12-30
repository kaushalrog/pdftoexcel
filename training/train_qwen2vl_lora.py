"""QLoRA fine-tuning script for Qwen2.5-VL-3B-Instruct on voter card crops.

Recommended environment: Google Colab / Kaggle T4 (16 GB VRAM) or L4/A100 GPU.
Install deps:
  pip install torch transformers peft accelerate bitsandbytes qwen-vl-utils pillow
"""

import argparse
import json
from pathlib import Path

from PIL import Image


def load_jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main():
    parser = argparse.ArgumentParser(description="Fine-tune Qwen2.5-VL-3B with 4-bit QLoRA")
    parser.add_argument("--model", type=str, default="Qwen/Qwen2.5-VL-3B-Instruct")
    parser.add_argument("--train", type=Path, required=True, help="qwen_train.jsonl or qwen_train_aug.jsonl")
    parser.add_argument("--val", type=Path, required=True, help="qwen_val.jsonl")
    parser.add_argument("--out", type=Path, default=Path("checkpoints/qwen2vl_eng_lora"))
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--grad-accum", type=int, default=8)
    args = parser.parse_args()

    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from torch.utils.data import Dataset
    from transformers import (
        AutoProcessor,
        BitsAndBytesConfig,
        Qwen2_5_VLForConditionalGeneration,
        Trainer,
        TrainingArguments,
    )

    train_items = load_jsonl(args.train)
    val_items = load_jsonl(args.val)
    print(f"Loaded {len(train_items)} train / {len(val_items)} val samples")

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_use_double_quant=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    processor = AutoProcessor.from_pretrained(args.model)
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        args.model,
        quantization_config=bnb_config,
        device_map="auto",
    )
    model = prepare_model_for_kbit_training(model)
    lora_cfg = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    class VoterCardDataset(Dataset):
        def __init__(self, items):
            self.items = items

        def __len__(self):
            return len(self.items)

        def __getitem__(self, idx):
            ex = self.items[idx]
            img = Image.open(ex["image"]).convert("RGB")
            user_prompt = ex["messages"][0]["content"]
            assistant_json = ex["messages"][1]["content"]
            chat = [
                {"role": "user", "content": [{"type": "image"}, {"type": "text", "text": user_prompt}]},
                {"role": "assistant", "content": [{"type": "text", "text": assistant_json}]},
            ]
            text = processor.apply_chat_template(chat, tokenize=False, add_generation_prompt=False)
            enc = processor(text=[text], images=[img], return_tensors="pt", padding=True)
            out = {k: v.squeeze(0) for k, v in enc.items()}
            out["labels"] = out["input_ids"].clone()
            return out

    training_args = TrainingArguments(
        output_dir=str(args.out),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        bf16=torch.cuda.is_bf16_supported(),
        fp16=not torch.cuda.is_bf16_supported(),
        logging_steps=10,
        eval_strategy="epoch" if val_items else "no",
        save_strategy="epoch",
        remove_unused_columns=False,
        report_to="none",
    )

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=VoterCardDataset(train_items),
        eval_dataset=VoterCardDataset(val_items) if val_items else None,
    )
    trainer.train()
    args.out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(args.out))
    processor.save_pretrained(str(args.out))
    print(f"Saved QLoRA adapter + processor to {args.out}")


if __name__ == "__main__":
    main()
