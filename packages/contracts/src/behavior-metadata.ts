// Lightweight browser metadata; deliberately no schema construction or application imports.
export {BEHAVIOR_CONTROLS,BEHAVIOR_CHOICES,BEHAVIOR_CHOICE_LABELS} from './behavior-catalog.js';
export const BEHAVIOR_PAGES = {
  home: "任务工作台",
  projects: "项目列表",
  new_project: "创建项目",
  update: "更新募集书",
  review: "复核募集书",
  generation: "文件生成",
  consistency: "文件一致性检查",
  workpapers: "尽职调查底稿",
  qa: "项目问答",
  integrity: "诚信核查",
  files: "项目文件",
  artifact: "成果查看",
  ocr: "OCR校对",
  pdf_word: "PDF转Word",
  account: "我的账号",
  billing: "积分与支付",
  prices: "价格管理",
  refunds: "退款管理",
  admin: "运营后台",
  behavior: "用户行为统计",
  login: "登录",
  register: "注册",
  recovery: "找回密码",
  terms: "用户协议",
  privacy: "隐私政策",
  external: "外部链接",
  unknown: "其他页面",
} as const;
export type BehaviorPage = keyof typeof BEHAVIOR_PAGES;
export const BEHAVIOR_KINDS = [
  "page_view",
  "click",
  "submit",
  "change",
  "disabled_click",
] as const;
export const BEHAVIOR_AVAILABILITY = [
  "available",
  "coming_soon",
  "disabled",
] as const;
export const BEHAVIOR_LIMITS = {
  batchSize: 40,
  bodyBytes: 32768,
  pending: 400,
  perMinute: 1200,
  anonymousPerMinute: 300,
  retentionDays: 180,
} as const;
