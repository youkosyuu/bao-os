import json
import re
import sys
from pathlib import Path


CHINESE = re.compile("[\u4e00-\u9fff]")


def in_english(prompt):
    """The user's own words decide the language; the text around them is always Chinese."""
    if "本轮问题\n" in prompt:
        asked = re.split(r"\n\n[^\n]+ 的(?:回答|互评)\n", prompt.rsplit("本轮问题\n", 1)[1])[0]
    elif prompt.startswith("把以下请求"):
        asked = prompt.rsplit("\n\n", 1)[-1]
    else:
        asked = prompt.partition("「")[2].partition("」")[0]
    return bool(asked.strip()) and not CHINESE.search(asked)


def reply(mode, prompt, edit):
    if prompt == "请只回复一句问候，不调用工具，不访问文件。":
        return "你好，离线演示已就绪。"
    words = ENGLISH if in_english(prompt) else ZH
    if prompt.startswith("请独立回答"):
        return words["answer"][mode]
    if prompt.startswith("请指出以下回答"):
        return words["critique"]
    if prompt.startswith("根据以下回答和互评"):
        return words["conclusion"]
    if prompt.startswith("把以下请求拆成分工卡"):
        make, explain = (dict(zip(("title", "instructions", "criteria"), card)) for card in words["cards"])
        cards = [dict(make, needs=["edit_files"]), dict(explain, needs=["chat"], depends=[1])]
        return words["plan"] + "\n```json\n" + json.dumps({"cards": cards}, ensure_ascii=False) + "\n```"
    name = words["file"]
    if prompt.startswith("执行分工卡"):
        if not edit:
            return words["explained"]
        try:
            with Path(name).open("x", encoding="utf-8") as stream:
                stream.write("".join(line + "\n" for line in words["lines"]))
        except FileExistsError:
            return words["kept"]
        return words["written"]
    if prompt.startswith("复核分工卡"):
        if name in prompt.rsplit("\n", 1)[-1]:
            file = Path(name)
            content = file.read_text(encoding="utf-8") if not file.is_symlink() and file.is_file() else ""
            if not all(line.split(words["colon"])[0] + words["colon"] in content for line in words["lines"]):
                return json.dumps(dict(verdict="rejected", reason=words["rejected"]), ensure_ascii=False)
        return json.dumps(dict(verdict="accepted", reason=words["accepted"]), ensure_ascii=False)
    return None


ZH = dict(
    answer=dict(
        echo="（示范回答，和你的问题无关）先写交付清单，列出范围、步骤和验收标准。期限待确认。",
        organize="（示范回答，和你的问题无关）先做最小样稿，再请另一位成员逐项核对。交付范围待确认。"),
    critique="（示范互评）还缺少具体的验收动作。建议先打开文件，再核对清单是否齐全。",
    conclusion="（示范结论）先交付一份含范围、步骤和验收标准的清单，再补一段领取说明。期限待确认。\n\n"
               "这是离线演示，用来看流程。到「接入」页接上自己的 AI，这里就是它们真正讨论出来的结论。",
    plan="分工如下：",
    cards=[("制作交付清单", "把范围、步骤和验收标准写入文件。", "可以打开一份包含三项内容的清单。"),
           ("编写领取说明", "简述如何下载并检查清单。", "给出下载和检查步骤。")],
    file="交付清单.txt", colon="：",
    lines=["范围：交付示范清单。", "步骤：整理、复核、下载。", "验收：文件可读，三项齐全。"],
    kept="已保留原有文件，请复核交付清单.txt。", written="已写入交付清单.txt。",
    explained="打开成品页下载清单，确认文件可读并含范围、步骤和验收三项。",
    rejected="清单缺失或项目不齐。", accepted="示范交付符合本卡验收要求。",
)
ENGLISH = dict(
    answer=dict(
        echo="(Demo answer, not about your question) Start with a delivery list: scope, steps and how to check it. The deadline is still open.",
        organize="(Demo answer, not about your question) Make the smallest sample first, then let another member check it point by point. The scope is still open."),
    critique="(Demo review) The answer does not say how to check the result. Open the file first, then see whether the list is complete.",
    conclusion="(Demo conclusion) Deliver one list with scope, steps and checks, then add a short note on how to get it. The deadline is still open.\n\n"
               "This is an offline demo that shows how things work. Connect your own AIs on the Connect page, and this becomes the conclusion they really reach.",
    plan="Here is the plan:",
    cards=[("Make the delivery list", "Write scope, steps and checks into a file.", "There is a list that opens and holds all three parts."),
           ("Explain how to get it", "Say briefly how to download and check the list.", "The steps to download and check are given.")],
    file="delivery-list.txt", colon=":",
    lines=["Scope: a demo delivery list.", "Steps: write, review, download.", "Check: the file opens and has all three parts."],
    kept="Kept the existing file. Please review delivery-list.txt.", written="Wrote delivery-list.txt.",
    explained="Download the list from the Results page, open it, and see that it has scope, steps and checks.",
    rejected="The list is missing or incomplete.", accepted="The demo delivery meets this card's criteria.",
)


def main():
    mode = sys.argv[1]
    if mode not in {"echo", "organize", "echo_edit", "organize_edit"}:
        return
    mode, _, operation = mode.partition("_")
    prompt = sys.stdin.read() if mode == "echo" else sys.argv[2]
    answer = reply(mode, prompt, edit=operation == "edit")
    if mode == "echo":
        sys.stdout.write(prompt if answer is None else answer)
    elif answer is not None:
        print(json.dumps({"answer": answer}, ensure_ascii=False))
    else:
        parts = [part.strip() for part in prompt.splitlines() if part.strip()]
        for index, part in enumerate(parts, 1):
            print(json.dumps({"answer": f"{index}. {part}\n"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
