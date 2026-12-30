"use strict";
// Language and look are set before the page is drawn, so nothing flashes.
// The first visit follows the browser: Chinese if it is one of its languages, English otherwise.
const LANGUAGE = localStorage.getItem("bao.language")
  || (navigator.languages.some(tag => /^zh/i.test(tag)) ? "zh" : "en");
const tr = (zh, en) => LANGUAGE === "en" ? en : zh;
document.documentElement.lang = LANGUAGE === "en" ? "en" : "zh-CN";
document.documentElement.dataset.theme = localStorage.getItem("bao.theme") || "system";

// The program writes its own status lines and errors in Chinese. This list gives the English for each;
// tests/test_web.py fails when one is missing. Words written by an AI or by you are never translated.
const OWN_WORDS = [
  ["正在独立回答", "Answering independently"],
  ["正在互评", "Reviewing each other"],
  ["正在汇总结论", "Writing the conclusion"],
  ["本轮已形成结论", "This round has a conclusion"],
  ["本轮未能形成结论", "This round ended without a conclusion"],
  ["正在继续本轮讨论", "Going on with this round"],
  ["已停止讨论", "Stopped"],
  ["已停止本轮并开始追问", "This round was stopped for a new question"],
  ["已按用户要求跳过", "Skipped at your request"],
  ["复核人或对应 AI 没有可用回答", "There was no answer to review"],
  ["没有收到有效答复", "No usable answer arrived"],
  ["运行进程已中断", "The run was interrupted"],
  ["应用重启，运行已中断", "The app restarted and the run was interrupted"],
  ["讨论不存在", "This discussion does not exist"],
  ["讨论还没有结论", "This discussion has no conclusion yet"],
  ["请输入问题", "Please type a question"],
  ["请选择一到六位不同的 AI", "Choose one to six different AIs"],
  ["所选 AI 必须已启用并支持对话", "Every AI you choose must be in use and able to chat"],
  ["本轮讨论仍在进行", "This round is still going on"],
  ["该 AI 不在讨论中", "This AI is not in the discussion"],
  ["当前没有这位 AI 的额度等待项", "This AI is not waiting for quota"],
  ["记忆内容不能为空", "A memory cannot be empty"],
  ["接入尚未启用", "This AI is not in use yet"],
  ["改文件需要编辑命令和明确的工作目录", "Changing files needs an edit command and a working folder"],
  ["请先确认当前完整命令", "Please confirm the full command first"],
  ["请先试问并确认答案", "Try it and get an answer first"],
  ["请先试问并确认当前答案", "Try it and get an answer first"],
  ["Claude 配置来源只能是 isolated 或 user", "Claude settings must be isolated or user"],
  ["只有 Claude Code 可以选择配置来源", "Only Claude Code can choose a settings source"],
  ["这款工具由 .cmd 脚本启动，Windows 会改坏问题里的符号。请改用它的 .exe 版本。", "This tool starts through a .cmd script, and Windows would garble the question. Please use its .exe version."],
  ["问题太长，超过了 Windows 一条命令的长度上限。请缩短问题或减少共用记忆。", "The question is too long for one Windows command. Shorten it or keep fewer shared memories."],
  ["接入 ID 已存在", "This connection ID is already taken"],
  ["不能删除自带接入", "Built-in connections cannot be removed"],
  ["AI 没有返回有效的分工卡。", "The AI did not return a usable plan."],
  ["AI 未能完成分工，请检查接入状态后重试。", "The AI could not make the plan. Check the connection and try again."],
  ["需要至少一张分工卡", "At least one card is needed"],
  ["分工卡必须是对象", "Each card must be an object"],
  ["分工卡含未知能力", "A card asks for an unknown ability"],
  ["分工卡只能依赖排在前面的卡片", "A card can only wait for cards above it"],
  ["没有可拆分计划的 AI", "No AI is available to make the plan"],
  ["请选择讨论结论或直接输入请求", "Choose a conclusion or type a request"],
  ["discussion_id 必须是正整数", "discussion_id must be a positive whole number"],
  ["讨论模块尚未接入", "The discussion part is not connected"],
  ["有卡片在等待未通过的前置任务", "Some cards wait for a card that did not pass"],
  ["有分工卡未通过", "Some cards did not pass"],
  ["没有能力和额度符合要求的 AI", "No AI has both the ability and the quota for this"],
  ["复核未开始", "The review did not start"],
  ["复核结论须为 accepted 或 rejected", "The review must say accepted or rejected"],
  ["没有第二家检查", "No second AI was there to check it"],
  ["只能开工待确认或已停止的计划", "Only a draft or stopped plan can be started"],
  ["只能重试失败的卡片", "Only failed cards can be tried again"],
  ["只能修改待确认的计划", "Only a draft plan can be changed"],
  ["未知 AI", "Unknown AI"],
  ["只能停止已开工的计划", "Only a running plan can be stopped"],
  ["已停止派发", "No further cards are handed out"],
  ["这个 AI", "This AI"], ["请求", "The request"], ["复核说明", "The review's reason"],
  ["你好，离线演示已就绪。", "Hello, the offline demo is ready."],
  ["该命令关闭 Google AI 额外积分。", "This command turns off extra Google AI credits."],
  ["API 或订阅额外用量可能收费，请用订阅登录并在 Claude 用量设置关闭额外用量。", "API use or extra usage may cost money. Sign in with your subscription and turn off extra usage in Claude's usage settings."],
  ["API 密钥和额外积分可能收费。请用 ChatGPT 登录并在用量设置里关闭自动充值。", "API keys and extra credits may cost money. Sign in with ChatGPT and turn off auto top-up in the usage settings."],
  ["免费个人版及 Google AI Pro、Ultra 自 2026-06-18 起停用，请改用 Antigravity。API 密钥可能按量收费。", "Free personal use and Google AI Pro and Ultra stopped working here on 2026-06-18; use Antigravity instead. API keys may be billed by use."],
  ["API 密钥可能按量收费，请在 Kimi CLI 认证设置核对计费方式。", "API keys may be billed by use. Check the billing method in Kimi CLI's sign-in settings."],
  ["所选提供商可能按量收费，请在 OpenCode 中核对当前模型。", "The provider you chose may bill by use. Check the current model in OpenCode."],
  ["API 提供商可能按量收费，请在 Qwen Code 的认证设置核对提供商。", "The API provider may bill by use. Check the provider in Qwen Code's sign-in settings."],
];
const OWN_PATTERNS = [
  [/^(.+) 不能为空$/, name => `${said(name)} cannot be empty`],
  [/^(.+) 当前未启用或不可用$/, name => `${name} is not in use or not available`],
  [/^(.+) 额度不足，可稍后继续或跳过$/, name => `${said(name)} is out of quota. Go on later, or skip it`],
  [/^(.+) 额度不足，预计恢复时间 (.+)$/, (name, time) => `${name} is out of quota until about ${time}`],
  [/^(.+) 额度不足$/, name => `${name} is out of quota`],
  [/^已跳过 (.+)，继续本轮讨论$/, name => `Skipped ${name}, going on with this round`],
];
const ownWords = new Map(OWN_WORDS);
function said(text) {
  const plain = String(text ?? "").replace(/^'(.*)'$/s, "$1");
  if (LANGUAGE !== "en") return plain;
  if (ownWords.has(plain)) return ownWords.get(plain);
  for (const [pattern, english] of OWN_PATTERNS) {
    const found = plain.match(pattern);
    if (found) return english(...found.slice(1));
  }
  return plain;
}
