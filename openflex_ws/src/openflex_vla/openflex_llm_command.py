#!/usr/bin/env python3
"""Qwen2.5-7B-Instruct (4-bit) 人话 → 指令动作标签 解析器。

把用户的中文自然语言映射成一个「动作标签 JSON」，供下游执行层（ROS2 话题/动作、
openflex_driver.Robot）调用。当前只开放「不动底盘/整机」的动作（头部、夹爪、双臂回零、
升降台小幅升降、语音回复）；涉及底盘移动的一律判 unknown，交给后续更谨慎的处理。

用法：
  # 一次性：把命令行里的句子转成标签
  python3 openflex_llm_command.py "点点头"
  # 服务模式：模型常驻，从 stdin 逐行读句子，逐行输出 JSON（给语音流水线用）
  python3 openflex_llm_command.py --server
"""
import argparse
import json
import os
import sys
import time

import torch

MODEL_DIR = os.environ.get(
    "OPENFLEX_LLM_MODEL",
    "/home/1024201092WYH/openflex_all/openflex_models/Qwen2.5-7B-Instruct",
)

# 动作标签白名单：下游执行层只认这些英文枚举值。
# 注意「不动整机」：不含底盘移动(chassis)，升降台只做小幅升降。
ACTION_LABELS = """动作标签（label 只能是下列之一，输出单个 JSON 对象）：
- head_nod: 点头（上下摆头）。参数 {"times": 整数, 默认1}
- head_shake: 摇头（左右摆头）。参数 {"times": 整数, 默认1}
- head_home: 头部回正。参数 {}
- gripper_open: 张开夹爪。参数 {"side": "left"|"right"|"both", 默认"both"}
- gripper_close: 闭合夹爪。参数 {"side": "left"|"right"|"both", 默认"both"}
- arm_home: 双臂回零。参数 {}
- lift_up: 升降台小幅上升。参数 {"dist_m": 数字, 默认0.05}
- lift_down: 升降台小幅下降。参数 {"dist_m": 数字, 默认0.05}
- lift_home: 升降台回零。参数 {}
- speak: 只用语音回复、身体不动。参数 {"text": 字符串}
- unknown: 无法映射，或需要底盘移动。参数 {"reason": 字符串}

规则：
1. 涉及底盘移动（前进/后退/走/跑/横移/转弯/转圈/导航/去某地）→ unknown，reason 写"涉及底盘移动"。
2. 打招呼/问好/自我介绍/聊天 → speak，text 写简短友好回复。
3. 点头示意、同意 → head_nod；否定、不要 → head_shake。
4. 张开/打开手、松开 → gripper_open；握紧/抓取/闭合 → gripper_close。
5. 上升/升高/升起来 → lift_up；下降/降低/降下来 → lift_down。
6. 只输出合法 JSON，不要输出 JSON 以外的任何文字。"""

SYSTEM_PROMPT = (
    "你是机器人指令解析器。把用户的中文自然语言转成一个动作标签 JSON。\n"
    "输出必须是单个 JSON 对象，必须包含 \"label\" 字段（unknown 也必须带 label）。"
    "所有参数直接平铺在 JSON 顶层，不要嵌套 \"params\" 对象。\n"
    + ACTION_LABELS
    + "\n输出示例：\n"
    "用户：「点点头」→ {\"label\": \"head_nod\", \"times\": 1}\n"
    "用户：「升高一点」→ {\"label\": \"lift_up\", \"dist_m\": 0.05}\n"
    "用户：「往前走」→ {\"label\": \"unknown\", \"reason\": \"涉及底盘移动\"}\n"
    "用户：「你好」→ {\"label\": \"speak\", \"text\": \"你好，欢迎光临！\"}"
)

VALID_LABELS = {
    "head_nod", "head_shake", "head_home",
    "gripper_open", "gripper_close", "arm_home",
    "lift_up", "lift_down", "lift_home",
    "speak", "unknown",
}


def normalize(raw):
    """把模型的 JSON 输出规整成下游能直接消费的形状，兜底常见格式偏差。"""
    if not isinstance(raw, dict):
        return {"label": "unknown", "reason": "解析失败"}
    d = dict(raw)
    # 1) 展平 params 嵌套：{"label":"lift_up","params":{"dist_m":0.1}} → 平铺
    if isinstance(d.get("params"), dict):
        for k, v in d.pop("params").items():
            d.setdefault(k, v)
    # 2) 补/校验 label
    label = d.get("label")
    if label not in VALID_LABELS:
        d["label"] = "unknown"
        d.setdefault("reason", "无法映射")
    # 3) unknown 必须有 reason
    if d.get("label") == "unknown":
        d.setdefault("reason", "无法映射")
    # 4) 只保留 label + 已知参数字段，去掉多余噪声键
    keep = {"label", "times", "side", "dist_m", "text", "reason"}
    return {k: d[k] for k in keep if k in d}


def build_messages(text):
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"用户说：「{text}」"},
    ]


def extract_json(text):
    """从模型输出里抠出第一个 JSON 对象（容忍 markdown 代码块、前后杂字）。"""
    s = text.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:]
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(s[start:end + 1])
    except Exception:
        return None


def load_model():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    t0 = time.time()
    bnb = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
    )
    tok = AutoTokenizer.from_pretrained(MODEL_DIR, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(
        MODEL_DIR,
        quantization_config=bnb,
        device_map="auto",
        torch_dtype=torch.bfloat16,
        trust_remote_code=True,
    )
    model.eval()
    print(f"[LLM] 模型加载完成 {time.time() - t0:.1f}s", file=sys.stderr, flush=True)
    return model, tok


def infer(model, tok, text):
    msgs = build_messages(text)
    prompt = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    inputs = tok(prompt, return_tensors="pt").to(model.device)
    with torch.no_grad():
        out = model.generate(
            **inputs,
            max_new_tokens=96,
            do_sample=False,
            temperature=None,
            pad_token_id=tok.eos_token_id,
        )
    reply = tok.decode(out[0][inputs.input_ids.shape[1]:], skip_special_tokens=True)
    return normalize(extract_json(reply))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("text", nargs="*", help="要解析的句子（可多句）；与 --server 互斥")
    ap.add_argument("--server", action="store_true", help="模型常驻，从 stdin 逐行解析")
    args = ap.parse_args()

    model, tok = load_model()

    if args.server:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            label = infer(model, tok, line)
            print(json.dumps(label, ensure_ascii=False), flush=True)
        return

    texts = args.text or ["点点头"]
    for text in texts:
        label = infer(model, tok, text)
        print(json.dumps(label, ensure_ascii=False))


if __name__ == "__main__":
    main()
